"""ElevenLabs speech for the validated voice negotiation (server side only).

Opt-in only since the Deepgram migration: used when NEGOTIATION_TTS=elevenlabs or NEGOTIATION_STT=scribe is set
explicitly. Deepgram (deepgram_voice.py) is the default speech provider.

* Text to speech: `POST /v1/text-to-speech/{voice_id}/stream` with raw 16-bit PCM output, relayed chunk by chunk to the
  browser, which plays it with the Web Audio API. Only text that already passed every pre-speech check and SIE
  Qwen3Guard is ever sent (the route looks the text up by response ID and hash; the browser never sends text).
* Speech to text: `POST /v1/speech-to-text` (Scribe) for supplier turns, with language hints.

The API key is read from the environment (backend/.env) and is never logged, traced, returned or sent to the browser.
Provider errors are reported with a sanitized kind and status only.
"""
import json
import os
import re
from time import perf_counter

import requests

BASE = "https://api.elevenlabs.io"
DEFAULT_TTS_MODEL = "eleven_flash_v2_5"
DEFAULT_STT_MODEL = "scribe_v3"
PCM_RATE = 24000
OUTPUT_FORMAT = f"pcm_{PCM_RATE}"
MAX_TTS_CHARS = 600
# Calm, professional delivery: moderately high stability, no exaggerated style.
VOICE_SETTINGS = {"stability": 0.55, "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": True, "speed": 1.0}
TTS_LANGUAGE = {"en": "en", "hi": "hi", "hinglish": "hi"}
STT_LANGUAGE = {"en": ("en", ["hi"]), "hi": ("hi", ["en"]), "hinglish": ("hi", ["en"])}
# A few commercial terms bias Scribe towards the words that matter (keyterm prompting). No product codes: those caused
# Whisper prompt-continuation loops, and aliases are resolved after transcription anyway.
KEYTERMS = ["GST", "per metre", "rupees", "inclusive", "exclusive"]


class ElevenLabsError(RuntimeError):
    def __init__(self, kind, message, status=None):
        super().__init__(message)
        self.kind, self.status = kind, status

    def to_dict(self):
        return {"provider": "ElevenLabs", "kind": self.kind, "status_code": self.status, "message": str(self)}


ProviderError = ElevenLabsError
PROVIDER = "ElevenLabs"


def _key():
    return (os.getenv("ELEVENLABS_API_KEY") or "").strip()


def configured():
    return bool(_key())


def tts_model(language=None):
    return (os.getenv("ELEVENLABS_MODEL_ID") or DEFAULT_TTS_MODEL).strip()


# Free plans cannot use Voice Library voices via the API (HTTP 402). The app never substitutes another voice: a refused
# voice is reported as an error on screen (configured_voice_status) and the reply is not spoken by ElevenLabs.
_VOICE_STATUS = {"configured_unusable": None}


def configured_voice():
    return (os.getenv("ELEVENLABS_VOICE_ID") or "").strip()


def voice_id(language=None):
    """The voice configured in ELEVENLABS_VOICE_ID, and only that voice."""
    return configured_voice()


def stt_model():
    return (os.getenv("ELEVENLABS_STT_MODEL") or DEFAULT_STT_MODEL).strip()


def _under_tests():
    import sys
    return any(word in " ".join(sys.argv).lower() for word in ("unittest", "pytest"))


def tts_enabled():
    """ElevenLabs speaks only when NEGOTIATION_TTS=elevenlabs is set explicitly. Deepgram is the default speaker
    (deepgram_voice.py)."""
    return configured() and bool(voice_id()) and os.getenv("NEGOTIATION_TTS", "").strip().lower() == "elevenlabs"


def public_config(language=None):
    """What the browser may know: provider, model, voice ID (not a secret) and output format. Never the key."""
    return {"provider": "ElevenLabs" if tts_enabled() else "Browser speechSynthesis (degraded fallback)",
            "configured": configured(), "model": tts_model() if tts_enabled() else None,
            "voice_id": voice_id() if tts_enabled() else None, "configured_voice_id": configured_voice() or None,
            "configured_voice_status": _VOICE_STATUS["configured_unusable"] or ("in use" if configured_voice() else "not configured"),
            "format": "pcm_s16le", "sample_rate": PCM_RATE, "settings": VOICE_SETTINGS if tts_enabled() else None}


def _headers(accept="application/json"):
    return {"xi-api-key": _key(), "Accept": accept}


def _failure(response):
    """Sanitized provider error: status, ElevenLabs' own status code word, never headers or the request."""
    status = response.status_code
    detail = ""
    try:
        body = response.json().get("detail")
        if isinstance(body, dict):
            detail = str(body.get("status") or body.get("code") or "")[:60]
            message = str(body.get("message") or "")[:200]
        else:
            message = str(body or "")[:200]
    except ValueError:
        message = ""
    message = re.sub(r"[A-Za-z0-9_\-]{32,}", "[redacted]", message)
    # ElevenLabs reports an exhausted character quota as HTTP 401 with status "quota_exceeded": check it first.
    voice_refused = "library voice" in message.lower() or "voice_not_found" in detail.lower() or "voice" in detail.lower()
    kind = ("voice_not_allowed" if voice_refused
            else "quota_exhausted" if status == 402 or "quota" in detail.lower() or "quota" in message.lower()
            else "auth" if status == 401 else "rate_limited" if status == 429 else "unavailable" if status >= 500
            else "invalid_request")
    return ElevenLabsError(kind, f"ElevenLabs returned HTTP {status}{f' ({detail})' if detail else ''}"
                                 f"{f': {message}' if message else ''}", status)


def _get(path, timeout=15):
    if not configured():
        raise ElevenLabsError("auth", "ELEVENLABS_API_KEY is not configured.")
    try:
        response = requests.get(f"{BASE}{path}", headers=_headers(), timeout=timeout)
    except requests.RequestException as error:
        raise ElevenLabsError("unavailable", f"ElevenLabs could not be reached ({type(error).__name__}).") from error
    if not response.ok:
        raise _failure(response)
    return response.json()


def account():
    """Plan and character quota (no personal data, no key)."""
    value = _get("/v1/user/subscription")
    return {key: value.get(key) for key in ("tier", "status", "character_count", "character_limit",
                                            "next_character_count_reset_unix", "can_extend_character_limit")}


def models():
    return [{"model_id": row.get("model_id"), "name": row.get("name"), "can_do_text_to_speech": row.get("can_do_text_to_speech"),
             "languages": [lang.get("language_id") for lang in row.get("languages") or []][:40],
             "character_cost_multiplier": (row.get("model_rates") or {}).get("character_cost_multiplier")}
            for row in _get("/v1/models")]


def voices():
    value = _get("/v2/voices?page_size=100")
    return [{"voice_id": row.get("voice_id"), "name": row.get("name"), "category": row.get("category"),
             "labels": row.get("labels"), "verified_languages": [
                 {key: lang.get(key) for key in ("language", "accent", "locale", "model_id")}
                 for lang in row.get("verified_languages") or []]}
            for row in value.get("voices") or []]


def stream_speech(text, language="en", model=None, voice=None, settings=None, timeout=(5, 30)):
    """Start a streaming synthesis. Returns (chunk iterator, info) once ElevenLabs answered with audio headers.

    The iterator yields raw PCM16LE mono chunks at PCM_RATE. `info` carries the request ID, the character cost header
    and time to first byte (server side, measured here: ElevenLabs inference + network, not browser playback)."""
    if not configured():
        raise ElevenLabsError("auth", "ELEVENLABS_API_KEY is not configured.")
    if not text or len(text) > MAX_TTS_CHARS:
        raise ElevenLabsError("invalid_request", "Speech text is empty or too long.")
    model, voice = model or tts_model(), voice or voice_id()
    try:
        chunks, info = _stream(text, language, model, voice, settings, timeout)
    except ElevenLabsError as error:
        if error.kind == "voice_not_allowed" and voice == configured_voice():
            _VOICE_STATUS["configured_unusable"] = str(error)[:200]
            raise ElevenLabsError("voice_not_allowed", f"The configured voice {voice} was refused: {error}", error.status) from error
        raise
    _VOICE_STATUS["configured_unusable"] = None
    return chunks, info


def _stream(text, language, model, voice, settings, timeout):
    if not voice:
        raise ElevenLabsError("invalid_request", "ELEVENLABS_VOICE_ID is not configured.")
    body = {"text": text, "model_id": model, "voice_settings": {**VOICE_SETTINGS, **(settings or {})}}
    language_code = TTS_LANGUAGE.get(language)
    if language_code and model in ("eleven_flash_v2_5", "eleven_turbo_v2_5", "eleven_v4", "eleven_v4_turbo"):
        body["language_code"] = language_code
    started = perf_counter()
    try:
        response = requests.post(f"{BASE}/v1/text-to-speech/{voice}/stream", params={"output_format": OUTPUT_FORMAT},
                                 headers={**_headers("audio/*"), "Content-Type": "application/json"},
                                 data=json.dumps(body), stream=True, timeout=timeout)
    except requests.RequestException as error:
        raise ElevenLabsError("unavailable", f"ElevenLabs could not be reached ({type(error).__name__}).") from error
    if not response.ok:
        error = _failure(response)
        response.close()
        raise error
    info = {"request_id": response.headers.get("request-id") or response.headers.get("x-request-id"),
            "character_cost": response.headers.get("character-cost") or response.headers.get("x-character-count"),
            "headers_ms": round((perf_counter() - started) * 1000, 1), "model": model, "voice_id": voice,
            "format": OUTPUT_FORMAT}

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
                # Keep sample alignment: PCM16 chunks must have an even byte count.
                cut = len(data) - (len(data) % 2)
                carry = data[cut:]
                if cut:
                    yield data[:cut]
            info["total_ms"] = round((perf_counter() - started) * 1000, 1)
        finally:
            response.close()
    return chunks(), info


def transcribe(audio, filename="turn.wav", language="en", model=None, keyterms=True, timeout=(5, 40)):
    """Scribe transcription of one supplier utterance. Returns {"text", "language_code", "language_probability", ...}."""
    if not configured():
        raise ElevenLabsError("auth", "ELEVENLABS_API_KEY is not configured.")
    model = model or stt_model()
    primary, secondary = STT_LANGUAGE.get(language, ("en", []))
    data = [("model_id", model), ("language_code", primary), ("tag_audio_events", "false"),
            ("timestamps_granularity", "none"), ("diarize", "false")]
    if model == "scribe_v3":
        data += [("numbers_format", "digits")] + [("secondary_language_codes", code) for code in secondary]
    if keyterms:
        data += [("keyterms", term) for term in KEYTERMS]
    started = perf_counter()
    try:
        response = requests.post(f"{BASE}/v1/speech-to-text", headers=_headers(), data=data,
                                 files={"file": (filename, audio, "audio/wav")}, timeout=timeout)
    except requests.RequestException as error:
        raise ElevenLabsError("unavailable", f"ElevenLabs could not be reached ({type(error).__name__}).") from error
    if not response.ok:
        raise _failure(response)
    value = response.json()
    return {"text": (value.get("text") or "").strip(), "language_code": value.get("language_code"),
            "language_probability": value.get("language_probability"), "model": model, "provider": "ElevenLabs",
            "latency_ms": round((perf_counter() - started) * 1000, 1),
            "request_id": response.headers.get("request-id") or response.headers.get("x-request-id")}
