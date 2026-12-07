"""Deepgram speech for the validated voice negotiation (server side only).

* Live speech to text, streamed: the browser sends 16 kHz PCM16 to the backend over a WebSocket and the backend relays it
  to Deepgram (the key never leaves the server, and every transcript the negotiation uses comes from Deepgram, not from
  the browser).
    - English: Flux (`/v2/listen`, flux-general-en). Native turn detection: StartOfTurn, EagerEndOfTurn, TurnResumed,
      EndOfTurn. EagerEndOfTurn starts a speculative agent draft; TurnResumed discards it.
    - Hindi and Hinglish: Nova-3 (`/v1/listen`, streaming, interim results, endpointing and UtteranceEnd), normalized to
      the same turn events.
* Pre-recorded speech to text (fallback upload path and benchmarks): Nova-3 `/v1/listen`.
* Text to speech, streamed: Aura-2 (`/v1/speak`) for English; Deepgram Flux TTS Hindi voices (`/v2/speak`) for Hindi and
  Hinglish, because Aura-2 has no Hindi voice. Raw PCM16 at 24 kHz, relayed chunk by chunk to the browser. Only text that
  passed every pre-speech check and SIE Qwen3Guard is ever sent (the route looks it up by response ID and hash).

The API key is read from the environment (backend/.env) and is never logged, traced, returned or sent to the browser.
Provider errors are reported with a sanitized kind and status only.
"""
import json
import os
import re
import threading
from time import perf_counter
from urllib.parse import urlencode

import requests
import requests.adapters

HTTP = "https://api.deepgram.com"
WS = "wss://api.deepgram.com"
DEFAULT_STT_MODEL = "flux-general-en"
DEFAULT_MULTI_STT_MODEL = "nova-3"
DEFAULT_TTS_MODEL = "aura-2-thalia-en"
DEFAULT_TTS_MODEL_HI = "flux-anjali-hi"
PCM_RATE = 24000
CAPTURE_RATE = 16000
MAX_TTS_CHARS = 600
# Flux turn detection. eot 0.7 is Deepgram's default; the eager threshold enables EagerEndOfTurn for speculative drafts.
# eot_timeout_ms forces an end of turn after this much silence even when the model is unsure (long pauses in prices).
FLUX_EOT_THRESHOLD = 0.7
FLUX_EAGER_THRESHOLD = 0.4
FLUX_EOT_TIMEOUT_MS = 3000
NOVA_ENDPOINTING_MS = 700
NOVA_UTTERANCE_END_MS = 1200
# Session language -> Nova-3 language. On the 36 labelled Hindi and Hinglish clips (evaluation/deepgram-voice/
# stt-benchmark.json), language=hi scored 83/100 critical fields (Hindi 42/45, Hinglish 41/55) against 49/100 for the
# code-switching mode language=multi, which returned Telugu and Urdu script for Hindi speech. Nova-3 "hi" still
# transcribes the English words of Hinglish in Latin script ("Rate ... per meter GST"). DEEPGRAM_STT_LANGUAGE_HI /
# DEEPGRAM_STT_LANGUAGE_HINGLISH = multi switches back.
NOVA_LANGUAGE = {"en": "en", "hi": "hi", "hinglish": "hi"}


class DeepgramError(RuntimeError):
    def __init__(self, kind, message, status=None):
        super().__init__(message)
        self.kind, self.status = kind, status

    def to_dict(self):
        return {"provider": "Deepgram", "kind": self.kind, "status_code": self.status, "message": str(self)}


ProviderError = DeepgramError
PROVIDER = "Deepgram"


def _key():
    return (os.getenv("DEEPGRAM_API_KEY") or "").strip()


def configured():
    return bool(_key())


def _under_tests():
    import sys
    return any(word in " ".join(sys.argv).lower() for word in ("unittest", "pytest"))


def _flag(name, default):
    return (os.getenv(name) or default).strip().lower() in ("1", "true", "on", "yes")


def stt_model(language="en"):
    """Live STT model for a session language."""
    if language == "en":
        return (os.getenv("DEEPGRAM_STT_MODEL") or DEFAULT_STT_MODEL).strip()
    return (os.getenv("DEEPGRAM_STT_MULTI_MODEL") or DEFAULT_MULTI_STT_MODEL).strip()


def stt_language(language):
    """Language parameter sent with the live model (None for Flux English, which takes no language)."""
    model = stt_model(language)
    if model.startswith("flux-general-multi"):
        return ",".join(language_hints(language))
    if model.startswith("flux-"):
        return None
    return (os.getenv(f"DEEPGRAM_STT_LANGUAGE_{language.upper()}") or NOVA_LANGUAGE.get(language, "multi")).strip()


def language_hints(language):
    return {"en": ["en"], "hi": ["hi", "en"], "hinglish": ["hi", "en"]}.get(language, ["en"])


def tts_model(language="en"):
    if language in ("hi", "hinglish"):
        return (os.getenv("DEEPGRAM_TTS_MODEL_HI") or DEFAULT_TTS_MODEL_HI).strip()
    return (os.getenv("DEEPGRAM_TTS_MODEL") or DEFAULT_TTS_MODEL).strip()


def voice_id(language="en"):
    """Deepgram voices are model names; the voice is part of the model ID."""
    return tts_model(language)


def tts_enabled():
    """Deepgram is the default speaker when a key is configured. NEGOTIATION_TTS=elevenlabs or browser selects another
    speaker explicitly; unit tests default to the browser (they never call paid providers unless a test enables them)."""
    default = "browser" if _under_tests() else "deepgram"
    return configured() and os.getenv("NEGOTIATION_TTS", default).strip().lower() == "deepgram"


def streaming_enabled():
    """Live streaming STT (browser -> backend WebSocket -> Deepgram). Off = per-utterance upload path."""
    return configured() and not _under_tests() and _flag("NEGOTIATION_STT_STREAMING", "on")


def public_config(language="en"):
    """What the browser may know: provider, models, output format. Never the key."""
    enabled = tts_enabled()
    return {"provider": "Deepgram" if enabled else "Browser speechSynthesis (degraded fallback)", "configured": configured(),
            "model": tts_model(language) if enabled else None, "voice_id": voice_id(language) if enabled else None,
            "models": {"en": tts_model("en"), "hi": tts_model("hi"), "hinglish": tts_model("hinglish")} if enabled else None,
            "configured_voice_id": tts_model(language), "configured_voice_status": "in use" if enabled else "not configured",
            "format": "pcm_s16le", "sample_rate": PCM_RATE, "transport": "HTTP chunked stream (Aura-2 /v1/speak, Flux TTS /v2/speak)"}


def _headers(content_type=None):
    headers = {"Authorization": f"Token {_key()}"}
    if content_type:
        headers["Content-Type"] = content_type
    return headers


_SESSION = {"value": None}
_SESSION_LOCK = threading.Lock()


def _session():
    """One shared pooled HTTPS session: Deepgram TTS time to first byte is ~280 ms on a reused connection and ~870 ms on
    a new one (TLS handshake), measured in evaluation/deepgram-voice/probe-output.json. Synthesis runs on short-lived
    threads, so the pool must be shared across threads (urllib3's pool is thread-safe)."""
    with _SESSION_LOCK:
        if _SESSION["value"] is None:
            session = requests.Session()
            adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=8)
            session.mount("https://", adapter)
            _SESSION["value"] = session
        return _SESSION["value"]


def prerecorded_model():
    return (os.getenv("DEEPGRAM_PRERECORDED_MODEL") or DEFAULT_MULTI_STT_MODEL).strip()


def _failure(response):
    """Sanitized provider error: status and Deepgram's error code, never headers or the request."""
    status = response.status_code
    code, message = "", ""
    try:
        body = response.json()
        code = str(body.get("err_code") or body.get("error") or body.get("category") or "")[:60]
        message = str(body.get("err_msg") or body.get("message") or body.get("reason") or "")[:200]
    except ValueError:
        pass
    message = re.sub(r"[A-Za-z0-9_\-]{32,}", "[redacted]", message)
    kind = ("auth" if status in (401, 403) else "quota_exhausted" if status == 402 or "credit" in message.lower()
            else "rate_limited" if status == 429 else "unavailable" if status >= 500 else "invalid_request")
    return DeepgramError(kind, f"Deepgram returned HTTP {status}{f' ({code})' if code else ''}{f': {message}' if message else ''}",
                         status)


_WARM = {"at": 0.0}


def warm_up():
    """Open (or refresh) the pooled TLS connection before a reply is synthesized, with a non-billable request.
    Deepgram closes idle keep-alive connections after ~5 s; a reply synthesized on a fresh connection waits ~900 ms for
    its first byte instead of ~300 ms (evaluation/deepgram-voice/probe-output.json and the browser runs)."""
    if not configured() or perf_counter() - _WARM["at"] < 1.0:
        return
    _WARM["at"] = perf_counter()
    try:
        _session().get(f"{HTTP}/v1/projects", headers=_headers(), timeout=5).close()
    except requests.RequestException:
        pass


def warm_up_async():
    if configured():
        threading.Thread(target=warm_up, daemon=True).start()


def models():
    """Model IDs available to this key (STT and TTS), for the availability report."""
    if not configured():
        raise DeepgramError("auth", "DEEPGRAM_API_KEY is not configured.")
    try:
        response = _session().get(f"{HTTP}/v1/models", headers=_headers(), timeout=15)
    except requests.RequestException as error:
        raise DeepgramError("unavailable", f"Deepgram could not be reached ({type(error).__name__}).") from error
    if not response.ok:
        raise _failure(response)
    body = response.json()
    return {"stt": sorted({row.get("canonical_name") or row.get("name") for row in body.get("stt") or []} - {None}),
            "tts": sorted({row.get("canonical_name") or row.get("name") for row in body.get("tts") or []} - {None})}


# --------------------------------------------------------------------------------------------------------------------
# Text to speech


def _speak_url(model):
    path = "/v2/speak" if model.startswith("flux-") else "/v1/speak"
    query = {"model": model, "encoding": "linear16", "sample_rate": PCM_RATE, "container": "none"}
    return f"{HTTP}{path}?{urlencode(query)}"


def stream_speech(text, language="en", model=None, voice=None, settings=None, timeout=(5, 30)):
    """Start a streaming synthesis. Returns (chunk iterator, info) once Deepgram answered with audio headers.

    The iterator yields raw PCM16LE mono chunks at PCM_RATE. `info` carries the request ID, the character count and the
    time to first byte (server side: Deepgram inference + network, not browser playback)."""
    if not configured():
        raise DeepgramError("auth", "DEEPGRAM_API_KEY is not configured.")
    if not text or len(text) > MAX_TTS_CHARS:
        raise DeepgramError("invalid_request", "Speech text is empty or too long.")
    model = model or voice or tts_model(language)
    started = perf_counter()
    try:
        response = _session().post(_speak_url(model), headers=_headers("application/json"), data=json.dumps({"text": text}),
                                   stream=True, timeout=timeout)
    except requests.RequestException as error:
        raise DeepgramError("unavailable", f"Deepgram could not be reached ({type(error).__name__}).") from error
    if not response.ok:
        error = _failure(response)
        response.close()
        raise error
    info = {"request_id": response.headers.get("dg-request-id"), "character_cost": response.headers.get("dg-char-count"),
            "headers_ms": round((perf_counter() - started) * 1000, 1), "model": model, "voice_id": model,
            "format": f"linear16_{PCM_RATE}"}

    def chunks():
        first = True
        carry = b""
        try:
            for chunk in response.iter_content(chunk_size=4800):
                if not chunk:
                    continue
                if first:
                    info["first_byte_ms"] = round((perf_counter() - started) * 1000, 1)
                    first = False
                data = carry + chunk
                cut = len(data) - (len(data) % 2)  # PCM16 sample alignment
                carry = data[cut:]
                if cut:
                    yield data[:cut]
            info["total_ms"] = round((perf_counter() - started) * 1000, 1)
        finally:
            response.close()
    return chunks(), info


# --------------------------------------------------------------------------------------------------------------------
# Pre-recorded speech to text (upload fallback path, benchmarks)


def transcribe(audio, filename="turn.wav", language="en", model=None, timeout=(5, 40)):
    """Nova-3 transcription of one recorded utterance. Returns {"text", "model", "provider", "latency_ms", ...}."""
    if not configured():
        raise DeepgramError("auth", "DEEPGRAM_API_KEY is not configured.")
    model = model or prerecorded_model()
    query = {"model": model, "language": stt_language(language) if language != "en" else "en",
             "smart_format": "true", "numerals": "true", "punctuate": "true"}
    started = perf_counter()
    try:
        response = _session().post(f"{HTTP}/v1/listen?{urlencode(query)}", headers=_headers("audio/wav"), data=audio,
                                   timeout=timeout)
    except requests.RequestException as error:
        raise DeepgramError("unavailable", f"Deepgram could not be reached ({type(error).__name__}).") from error
    if not response.ok:
        raise _failure(response)
    body = response.json()
    channel = ((body.get("results") or {}).get("channels") or [{}])[0]
    best = (channel.get("alternatives") or [{}])[0]
    return {"text": normalize_transcript((best.get("transcript") or "").strip()), "confidence": best.get("confidence"),
            "language_code": channel.get("detected_language") or (best.get("languages") or [None])[0], "model": model,
            "provider": "Deepgram", "latency_ms": round((perf_counter() - started) * 1000, 1),
            "request_id": (body.get("metadata") or {}).get("request_id")}


_SPLIT_DIGITS = re.compile(r"(?<![\d.,])\d(?: \d){1,6}(?![\d.,])")


def normalize_transcript(text):
    """Re-join numbers that Nova-3 multilingual returns as separate digits in Hindi speech ("1 5 0 रुपए" for "एक सौ
    पचास रुपए", observed in the Hindi browser run). Only runs of single digits separated by single spaces are joined;
    anything else is left exactly as Deepgram returned it."""
    return _SPLIT_DIGITS.sub(lambda match: match.group(0).replace(" ", ""), text or "")


# --------------------------------------------------------------------------------------------------------------------
# Streaming speech to text


def listen_url(language="en", keyterms=None, overrides=None):
    """(url, model) of the live streaming STT connection for a session language. `overrides` replaces query parameters
    (a value of None removes one); used by the STT benchmark to compare configurations."""
    overrides = dict(overrides or {})
    model = overrides.pop("model", None) or stt_model(language)
    query = [("model", model), ("encoding", "linear16"), ("sample_rate", str(CAPTURE_RATE))]
    if model.startswith("flux-"):
        query += [("eot_threshold", os.getenv("DEEPGRAM_EOT_THRESHOLD") or str(FLUX_EOT_THRESHOLD)),
                  ("eot_timeout_ms", os.getenv("DEEPGRAM_EOT_TIMEOUT_MS") or str(FLUX_EOT_TIMEOUT_MS))]
        eager = os.getenv("DEEPGRAM_EAGER_EOT_THRESHOLD", str(FLUX_EAGER_THRESHOLD)).strip()
        if eager and eager.lower() != "off":
            query.append(("eager_eot_threshold", eager))
        if model.startswith("flux-general-multi"):
            query += [("language_hint", hint) for hint in language_hints(language)]
        path = "/v2/listen"
    else:
        query += [("language", stt_language(language)), ("interim_results", "true"), ("smart_format", "true"),
                  ("numerals", "true"), ("punctuate", "true"), ("vad_events", "true"),
                  ("endpointing", os.getenv("DEEPGRAM_ENDPOINTING_MS") or str(NOVA_ENDPOINTING_MS)),
                  ("utterance_end_ms", os.getenv("DEEPGRAM_UTTERANCE_END_MS") or str(NOVA_UTTERANCE_END_MS))]
        path = "/v1/listen"
    query += [("keyterm", term) for term in keyterms or []]
    if _flag("DEEPGRAM_MIP_OPT_OUT", "off"):
        query.append(("mip_opt_out", "true"))
    for name, value in overrides.items():
        query = [row for row in query if row[0] != name]
        if value is not None:
            query += [(name, item) for item in (value if isinstance(value, (list, tuple)) else [value])]
    return f"{WS}{path}?{urlencode(query)}", model


class ListenStream:
    """One live Deepgram STT connection for one negotiation (Flux or Nova-3), with events normalized to turns.

    send(pcm) may be called from any thread. on_event(event) is called from the reader thread with one of
      {"type": "connected", "request_id"}
      {"type": "start" | "update" | "eager" | "resumed" | "end", "turn": n, "transcript", "words": [...],
       "first_word_s", "last_word_s", "confidence", "trigger", "languages"}
      {"type": "error", "message"} / {"type": "closed", "code"}
    Word times are seconds from the start of the audio sent on this connection."""

    def __init__(self, language, on_event, keyterms=None, open_timeout=8, overrides=None):
        from websockets.sync.client import connect
        self.language = language
        self.url, self.model = listen_url(language, keyterms, overrides)
        self.flux = self.model.startswith("flux-")
        self.on_event = on_event
        self.request_id = None
        self.sent_bytes = 0
        self.closed = False
        self._lock = threading.Lock()
        self._turn = 0
        self._in_turn = False
        self._finals, self._words = [], []
        self._last_end = None
        started = perf_counter()
        try:
            self.ws = connect(self.url, additional_headers=_headers(), open_timeout=open_timeout, max_size=2 ** 22,
                              close_timeout=2)
        except Exception as error:  # noqa: BLE001 - websockets raises several types; all mean "not connected"
            status = getattr(getattr(error, "response", None), "status_code", None)
            raise DeepgramError("auth" if status in (401, 403) else "unavailable",
                                f"Deepgram streaming STT could not connect ({type(error).__name__}{f', HTTP {status}' if status else ''}).",
                                status) from error
        self.connect_ms = round((perf_counter() - started) * 1000, 1)
        self.request_id = self.ws.response.headers.get("dg-request-id") if getattr(self.ws, "response", None) else None
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    @property
    def audio_s(self):
        return self.sent_bytes / 2 / CAPTURE_RATE

    def send(self, pcm):
        if self.closed:
            return False
        try:
            with self._lock:
                self.ws.send(pcm)
            self.sent_bytes += len(pcm)
            return True
        except Exception:  # noqa: BLE001
            self.closed = True
            return False

    def control(self, message):
        if self.closed:
            return
        try:
            with self._lock:
                self.ws.send(json.dumps(message))
        except Exception:  # noqa: BLE001
            self.closed = True

    def finish(self):
        """Ask Deepgram to flush the last turn, then close."""
        self.control({"type": "CloseStream"})
        self._reader.join(timeout=3)
        self.close()

    def close(self):
        self.closed = True
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass

    def _emit(self, event):
        if event.get("transcript"):
            event["transcript"] = normalize_transcript(event["transcript"])
        try:
            self.on_event(event)
        except Exception:  # noqa: BLE001 - a consumer error must not kill the reader
            pass

    def _read(self):
        code = None
        try:
            for message in self.ws:
                if isinstance(message, bytes):
                    continue
                try:
                    body = json.loads(message)
                except ValueError:
                    continue
                if self.flux:
                    self._flux(body)
                else:
                    self._nova(body)
        except Exception as error:  # noqa: BLE001
            if not self.closed:
                self._emit({"type": "error", "message": f"Deepgram stream ended ({type(error).__name__})."})
        finally:
            code = getattr(self.ws, "close_code", None)
            was_closed = self.closed
            self.closed = True
            self._emit({"type": "closed", "code": code, "expected": was_closed})

    @staticmethod
    def _word_times(words):
        starts = [row.get("start") for row in words if row.get("start") is not None]
        ends = [row.get("end") for row in words if row.get("end") is not None]
        return (min(starts) if starts else None), (max(ends) if ends else None)

    def _flux(self, body):
        kind = body.get("type")
        if kind == "Connected":
            self.request_id = body.get("request_id") or self.request_id
            self._emit({"type": "connected", "request_id": self.request_id})
            return
        if kind == "Error" or kind == "FatalError":
            self._emit({"type": "error", "message": f"Deepgram: {str(body.get('description') or body.get('code') or kind)[:200]}"})
            return
        if kind != "TurnInfo":
            return
        mapping = {"StartOfTurn": "start", "Update": "update", "EagerEndOfTurn": "eager", "TurnResumed": "resumed",
                   "EndOfTurn": "end"}
        event = mapping.get(body.get("event"))
        if event is None:
            return
        words = body.get("words") or []
        first, last = self._word_times(words)
        self._emit({"type": event, "turn": body.get("turn_index"), "transcript": (body.get("transcript") or "").strip(),
                    "words": [{"word": row.get("word"), "start": row.get("start"), "end": row.get("end"),
                               "confidence": row.get("confidence")} for row in words],
                    "first_word_s": first, "last_word_s": last, "confidence": body.get("end_of_turn_confidence"),
                    "trigger": body.get("trigger"), "languages": body.get("languages"),
                    "window_end_s": body.get("audio_window_end")})

    def _nova(self, body):
        """Nova-3 results -> the same turn events as Flux (no eager end of turn)."""
        kind = body.get("type")
        if kind == "Metadata":
            self.request_id = body.get("request_id") or self.request_id
            return
        if kind == "UtteranceEnd":
            if self._in_turn and self._finals:
                self._end("utterance_end")
            return
        if kind != "Results":
            return
        alternative = ((body.get("channel") or {}).get("alternatives") or [{}])[0]
        text = (alternative.get("transcript") or "").strip()
        words = alternative.get("words") or []
        if text and not self._in_turn:
            self._in_turn = True
            self._finals, self._words = [], []
            self._emit_turn("start", text, words)
        if not self._in_turn:
            return
        if body.get("is_final"):
            if text:
                self._finals.append(text)
                self._words += words
            if body.get("speech_final") and self._finals:
                self._end("endpointing")
            else:
                self._emit_turn("update", " ".join(self._finals), self._words)
        elif text:
            self._emit_turn("update", " ".join(self._finals + [text]), self._words + words)

    def _emit_turn(self, event, text, words, trigger=None):
        first, last = self._word_times(words)
        self._emit({"type": event, "turn": self._turn, "transcript": text,
                    "words": [{"word": row.get("punctuated_word") or row.get("word"), "start": row.get("start"),
                               "end": row.get("end"), "confidence": row.get("confidence")} for row in words],
                    "first_word_s": first, "last_word_s": last, "confidence": None, "trigger": trigger,
                    "languages": sorted({row.get("language") for row in words if row.get("language")}) or None})

    def _end(self, trigger):
        self._emit_turn("end", " ".join(self._finals), self._words, trigger)
        self._turn += 1
        self._in_turn = False
        self._finals, self._words = [], []
