"""Live streaming speech recognition for the validated negotiation (WebSocket `/voice-api/negotiations/<id>/stream`).

Browser -> backend: binary frames of 16 kHz mono PCM16 (about 80 ms each) from the microphone, plus JSON control messages
    {"type": "playback", "state": "started" | "ended", "response_id"}   the buyer's reply started / stopped playing
    {"type": "close"}                                                    end of the call
Backend -> browser (JSON):
    {"type": "ready", "provider", "model", "language", "turn_detection"}
    {"type": "start", "turn", "transcript", "supplier": bool}           Deepgram detected the start of a turn
    {"type": "speech", "turn", "transcript", "novel"}                    confirmed supplier speech (barge-in signal)
    {"type": "update", "turn", "transcript"}                             live partial transcript
    {"type": "eager" | "resumed", "turn"}                                Flux EagerEndOfTurn / TurnResumed
    {"type": "end", "turn", "stream_turn", "transcript", "eot_ms", "last_word_s", "supplier", "trigger"}
    {"type": "reconnecting" | "reconnected" | "error", "message"}

The backend relays audio to Deepgram (deepgram_voice.ListenStream) and keeps a short rolling buffer of it. At each end of
turn it cuts that turn's audio (for the independent post-call verification), stores the transcript and audio under an
opaque single-use token and sends the token to the browser, which submits it to `/turns`. The browser therefore never
supplies supplier words: every transcript used by the negotiation comes from Deepgram through the backend.

Barge-in while the buyer is audible requires words the buyer is not saying (voice_audio.supplier_speech), so buyer audio
leaking into the microphone does not interrupt the buyer. Flux EagerEndOfTurn starts a speculative reply draft
(compute_turn on a copy of the state, never saved); EndOfTurn with the same transcript lets `/turns` reuse it, and
TurnResumed or any state change discards it. At most MAX_DRAFTS_PER_TURN drafts run per supplier turn.
"""
import hashlib
import io
import json
import os
import threading
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from time import monotonic, perf_counter
from uuid import uuid4

from flask import request
from flask_sock import Sock

import deepgram_voice as dg
import voice_audio
from database import get_db
from demo_models import DemoModels
from routes import negotiation_voice as nv
from spend_guard import check as spend_check

sock = Sock()
BYTES_PER_S = dg.CAPTURE_RATE * 2
TURN_TTL_S = 120
MAX_BUFFER_S = 90
MAX_DRAFTS_PER_TURN = 2
MAX_RECONNECTS = 3
PAD_S = 0.45                 # audio kept around the first and last word of a turn
ECHO_TAIL_S = 0.8            # after the buyer stops, its reverberation can still reach the microphone
STREAM_TURNS = {}
_LOCK = threading.Lock()
DRAFTS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="negotiation-draft")


def drafts_enabled():
    return os.getenv("NEGOTIATION_SPECULATIVE_DRAFTS", "on").strip().lower() == "on"


class StreamTurn:
    def __init__(self, session_id, transcript, wav_bytes, stats, stt, eot_ms, draft):
        self.token = uuid4().hex
        self.session_id, self.transcript, self.wav, self.stats = session_id, transcript, wav_bytes, stats
        self.stt, self.eot_ms, self.draft = stt, eot_ms, draft
        self.created = monotonic()


def put_stream_turn(item):
    with _LOCK:
        for key, row in list(STREAM_TURNS.items()):
            if monotonic() - row.created > TURN_TTL_S:
                STREAM_TURNS.pop(key, None)
        STREAM_TURNS[item.token] = item
    return item.token


def take_stream_turn(token, session_id):
    """The held turn for this token (single use), or None."""
    with _LOCK:
        item = STREAM_TURNS.get(token)
        if item is None or item.session_id != session_id or monotonic() - item.created > TURN_TTL_S:
            return None
        del STREAM_TURNS[token]
    return item


def fingerprint(session):
    """Everything outside the transcript that compute_turn reads and that can change while a draft runs."""
    events = tuple((row.get("response_id"), row.get("phase"), bool(row.get("interrupted")))
                   for row in session.get("speech_events") or [] if row.get("phase") in ("ended", "cancelled"))
    return (session.get("version"), session.get("status"), events,
            json.dumps(session.get("undelivered") or [], sort_keys=True, default=str))


class Draft:
    """A speculative reply computed from Deepgram's EagerEndOfTurn transcript."""

    def __init__(self, session, raw, text, valid):
        self.raw, self.text, self.valid = raw, text, valid
        self.print = fingerprint(session)
        self.started = perf_counter()
        self.future = None
        self.discarded = None
        self.used = False
        self.head_start_ms = self.wait_ms = None

    def discard(self, reason):
        self.discarded = self.discarded or reason

    def result_for(self, session, text, valid):
        if self.discarded:
            return None
        if text != self.text or valid != self.valid or fingerprint(session) != self.print:
            self.discard("the transcript or the negotiation state changed after the draft started")
            return None
        self.head_start_ms = round((perf_counter() - self.started) * 1000, 1)
        waited = perf_counter()
        try:
            result = self.future.result(timeout=40)
        except Exception as error:  # noqa: BLE001 - any draft failure means "compute normally"
            self.discard(f"draft failed ({type(error).__name__})")
            return None
        self.wait_ms = round((perf_counter() - waited) * 1000, 1)
        self.used = True
        return result

    def report(self):
        return {"used": self.used, "discarded": self.discarded, "head_start_ms": self.head_start_ms,
                "wait_ms": self.wait_ms}


def run_draft(session, number, text, wav_bytes, stats, stt, echo_removed, check):
    collection = get_db().negotiation_sessions
    models = DemoModels(nv.trace_into(collection, session["_id"]))
    digest = hashlib.sha256(wav_bytes).hexdigest() if wav_bytes else None
    return nv.compute_turn(models, session, number, text, "stream", len(wav_bytes or b""), digest, stats, {}, stt,
                           echo_removed, check, f"Turn {number} (speculative draft)")


def speech_stats(wav_bytes, event):
    """Audio statistics of a stream turn. The voiced duration is at least the span of Deepgram's word timestamps: the
    energy estimate undercounted steady synthetic speech, so the "implausibly long transcript" check (built against
    Whisper hallucinations) rejected a real 46-character turn spoken in 2.4 s as "1.4 s of speech"."""
    stats = voice_audio.audio_stats(wav_bytes)
    first, last = event.get("first_word_s"), event.get("last_word_s")
    if stats.get("format") == "wav" and first is not None and last is not None and last > first:
        stats["voiced_ms"] = max(stats.get("voiced_ms") or 0, round((last - first) * 1000))
        stats["voiced_source"] = "deepgram word timestamps"
    return stats


def to_wav(pcm):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(dg.CAPTURE_RATE)
        writer.writeframes(pcm)
    return buffer.getvalue()


class StreamContext:
    def __init__(self, session, emit):
        self.session_id = session["_id"]
        self.language = session["language"]
        self.emit = emit
        self.collection = get_db().negotiation_sessions
        self.listen = None
        self.lock = threading.Lock()
        self.buffer = bytearray()
        self.buffer_start_s = 0.0        # connection audio time of buffer[0]
        self.reconnects = 0
        self.needs_reconnect = False
        self.closing = False
        self.playing = False
        self.playback_ended = 0.0
        self.playback_end_s = None       # Deepgram audio time at which the buyer's last reply stopped playing
        self.buyer_texts = []
        self.turn = None                 # state of the current Deepgram turn
        self.stats = {"turns": 0, "drafts": 0, "drafts_used": 0, "barge_in_confirmations": 0, "echo_turns": 0}

    # --- connection -------------------------------------------------------------------------------------------------
    def connect(self):
        self.listen = dg.ListenStream(self.language, self.on_event)
        with self.lock:
            self.buffer = bytearray()
            self.buffer_start_s = 0.0
            self.turn = None
        self.needs_reconnect = False
        self.collection.update_one({"_id": self.session_id}, {"$push": {"stream_events": {
            "at": nv.stamp(), "phase": "connected", "model": self.listen.model, "request_id": self.listen.request_id,
            "connect_ms": self.listen.connect_ms, "reconnect": self.reconnects}}})

    def audio(self, data):
        if self.closing:
            return
        if self.needs_reconnect or self.listen is None or self.listen.closed:
            if self.reconnects >= MAX_RECONNECTS:
                return
            self.reconnects += 1
            self.emit({"type": "reconnecting", "message": "The speech recognition stream dropped; reconnecting."})
            try:
                self.connect()
                self.emit({"type": "reconnected", "model": self.listen.model})
            except dg.DeepgramError as error:
                self.needs_reconnect = True
                self.emit({"type": "error", "message": str(error), "fatal": self.reconnects >= MAX_RECONNECTS})
                return
        data = bytes(data[:len(data) - (len(data) % 2)])
        with self.lock:
            self.buffer.extend(data)
            excess = len(self.buffer) - MAX_BUFFER_S * BYTES_PER_S
            if excess > 0:
                excess -= excess % 2
                del self.buffer[:excess]
                self.buffer_start_s += excess / BYTES_PER_S
        self.listen.send(data)

    def close(self):
        self.closing = True
        if self.listen is not None:
            self.listen.finish()
        self.collection.update_one({"_id": self.session_id}, {"$push": {"stream_events": {
            "at": nv.stamp(), "phase": "closed", "audio_s": round(self.listen.audio_s, 2) if self.listen else 0,
            **self.stats}}})

    # --- buyer playback (echo reference) -----------------------------------------------------------------------------
    def playback(self, message):
        # Audio and control messages share one ordered WebSocket, so the audio received so far ends exactly where the
        # browser was when playback started or ended: listen.audio_s is that moment on Deepgram's word timeline.
        audio_s = self.listen.audio_s if self.listen is not None else 0.0
        if message.get("state") == "started":
            self.playing = True
            self.playback_end_s = None
            session = self.collection.find_one({"_id": self.session_id}, {"responses": 1})
            response = next((row for row in (session or {}).get("responses") or []
                             if row.get("response_id") == message.get("response_id")), None)
            if response:
                self.buyer_texts = [response.get("text") or "", response.get("speech") or ""]
        else:
            self.playing = False
            self.playback_ended = monotonic()
            self.playback_end_s = audio_s

    def buyer_audible(self):
        return self.playing or monotonic() - self.playback_ended < ECHO_TAIL_S

    def late_words(self, event):
        """Words Deepgram timed after the buyer's audio (and its echo tail) stopped: these cannot be buyer echo."""
        if self.playing or self.playback_end_s is None:
            return []
        limit = self.playback_end_s + ECHO_TAIL_S
        return [row.get("word") for row in event.get("words") or [] if (row.get("start") or 0) >= limit and row.get("word")]

    # --- Deepgram events (reader thread) -----------------------------------------------------------------------------
    def cut(self, first_s, last_s):
        with self.lock:
            start = max(self.buffer_start_s, (first_s if first_s is not None else self.buffer_start_s) - PAD_S)
            end_audio = self.buffer_start_s + len(self.buffer) / BYTES_PER_S
            end = min(end_audio, (last_s if last_s is not None else end_audio) + PAD_S)
            a = int((start - self.buffer_start_s) * BYTES_PER_S)
            b = int((end - self.buffer_start_s) * BYTES_PER_S)
            a -= a % 2
            b -= b % 2
            pcm = bytes(self.buffer[max(0, a):max(a, b)])
        return to_wav(pcm)

    def stt_record(self, event):
        return {"provider": "Deepgram", "model": self.listen.model if self.listen else None, "streaming": True,
                "request_id": self.listen.request_id if self.listen else None, "turn_index": event.get("turn"),
                "trigger": event.get("trigger"), "end_of_turn_confidence": event.get("confidence"),
                "languages": event.get("languages"),
                "word_confidence": round(sum(row.get("confidence") or 0 for row in event.get("words") or [])
                                         / max(1, len(event.get("words") or [])), 3) if event.get("words") else None,
                "fallback_from": None}

    def on_event(self, event):
        kind = event["type"]
        if kind in ("connected",):
            return
        if kind == "error":
            self.emit({"type": "error", "message": event.get("message")})
            return
        if kind == "closed":
            if not self.closing:
                self.needs_reconnect = True
            return
        transcript = event.get("transcript") or ""
        if kind == "start" or self.turn is None or self.turn.get("index") != event.get("turn"):
            # A turn that begins while the buyer is audible may be the buyer's own voice for its whole length (Flux
            # keeps one turn open across the buyer's sentences), so it stays under the echo rule until confirmed.
            self.turn = {"index": event.get("turn"), "supplier": False, "drafts": 0, "draft": None,
                         "echo_risk": self.buyer_audible()}
        current = self.turn
        if not current["supplier"] and transcript:
            audible = self.buyer_audible() or current["echo_risk"]
            supplier, novel = voice_audio.supplier_speech(transcript, self.buyer_texts, audible)
            late = self.late_words(event) if audible and not supplier else []
            if late:
                supplier, novel = True, late
            if supplier:
                current["supplier"] = True
                if audible:
                    self.stats["barge_in_confirmations"] += 1
                self.emit({"type": "speech", "turn": event.get("turn"), "transcript": transcript, "novel": novel[:6],
                           "during_playback": self.buyer_audible()})
        if kind == "start":
            self.emit({"type": "start", "turn": event.get("turn"), "transcript": transcript, "supplier": current["supplier"]})
        elif kind == "update":
            self.emit({"type": "update", "turn": event.get("turn"), "transcript": transcript})
        elif kind == "eager":
            self.emit({"type": "eager", "turn": event.get("turn"), "transcript": transcript})
            self.start_draft(event, current)
        elif kind == "resumed":
            if current.get("draft") is not None:
                current["draft"].discard("supplier resumed speaking (TurnResumed)")
                current["draft"] = None
            self.emit({"type": "resumed", "turn": event.get("turn")})
        elif kind == "end":
            self.end_turn(event, current)

    def start_draft(self, event, current):
        if not drafts_enabled() or current["drafts"] >= MAX_DRAFTS_PER_TURN or not event.get("transcript"):
            return
        session = self.collection.find_one({"_id": self.session_id}, {"trace": 0})
        if not session or session.get("status") != "active" or datetime.fromisoformat(session["expires_at"]) < nv.now():
            return
        buyer_recent = nv.recent_buyer_texts(session)
        text, echo_removed = voice_audio.strip_buyer_echo(event["transcript"], buyer_recent)
        wav_bytes = self.cut(event.get("first_word_s"), event.get("last_word_s"))
        stats = speech_stats(wav_bytes, event)
        check = voice_audio.transcript_check(text, stats, nv.whisper_prompt(session), buyer_recent)
        if check["action"] == "ignore":
            return
        draft = Draft(session, event["transcript"], text, check["valid"])
        number = len(session["turns"]) + 1
        draft.future = DRAFTS.submit(run_draft, session, number, text, wav_bytes, stats, self.stt_record(event),
                                     echo_removed, check)
        if current.get("draft") is not None:
            current["draft"].discard("superseded by a newer eager end of turn")
        current["draft"] = draft
        current["drafts"] += 1
        self.stats["drafts"] += 1

    def end_turn(self, event, current):
        transcript = (event.get("transcript") or "").strip()
        self.turn = None
        if not transcript:
            return
        if not current["supplier"]:
            # Only the buyer's own words came back through the microphone: never a supplier turn, never a reply.
            if current.get("draft") is not None:
                current["draft"].discard("buyer echo")
            self.stats["echo_turns"] += 1
            self.collection.update_one({"_id": self.session_id}, {"$push": {"ignored_segments": {
                "at": nv.stamp(), "reason": "buyer echo during playback (no supplier words)", "text": transcript[:300],
                "source": "stream", "turn_index": event.get("turn")}}})
            self.emit({"type": "end", "turn": event.get("turn"), "stream_turn": None, "transcript": transcript,
                       "supplier": False, "ignored": "buyer echo"})
            return
        eot_ms = None
        if self.listen is not None and event.get("last_word_s") is not None:
            eot_ms = round(max(0.0, self.listen.audio_s - event["last_word_s"]) * 1000)
        wav_bytes = self.cut(event.get("first_word_s"), event.get("last_word_s"))
        stats = speech_stats(wav_bytes, event)
        draft = current.get("draft")
        if draft is not None and draft.raw != transcript:
            draft.discard("the final transcript differs from the eager transcript")
            draft = None
        if draft is not None:
            self.stats["drafts_used"] += 1
        record = self.stt_record(event)
        record["eot_ms"] = eot_ms
        held = StreamTurn(self.session_id, transcript, wav_bytes, stats, record, eot_ms, draft)
        token = put_stream_turn(held)
        self.stats["turns"] += 1
        self.emit({"type": "end", "turn": event.get("turn"), "stream_turn": token, "transcript": transcript,
                   "eot_ms": eot_ms, "last_word_s": event.get("last_word_s"), "first_word_s": event.get("first_word_s"),
                   "audio_s": round(self.listen.audio_s, 3) if self.listen else None, "supplier": current["supplier"],
                   "trigger": event.get("trigger"), "draft": draft is not None,
                   "confidence": record.get("word_confidence")})


def finish_socket(ws):
    """Close the WebSocket and then the TCP connection. With the Werkzeug server, flask-sock otherwise lets Werkzeug
    write an HTTP 200 response onto the socket after the WebSocket frames, which Chrome reports as "Invalid frame
    header". Werkzeug's late write then fails on the closed socket and is treated as a dropped connection."""
    import socket
    try:
        ws.close()
    except Exception:  # noqa: BLE001 - already closed by the peer
        pass
    raw = getattr(ws, "sock", None)
    if raw is None or getattr(ws, "mode", "werkzeug") != "werkzeug":
        return  # gunicorn closes the connection itself once the handler returns
    try:
        raw.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


@sock.route("/<session_id>/stream", bp=nv.negotiation_bp)
def stream(ws, session_id):
    try:
        run_stream(ws, session_id)
    finally:
        finish_socket(ws)


def run_stream(ws, session_id):
    send_lock = threading.Lock()

    def emit(payload):
        with send_lock:
            try:
                ws.send(json.dumps(payload))
            except Exception:  # noqa: BLE001 - the browser left; the receive loop ends on its own
                pass

    if not nv.origin_ok():
        emit({"type": "error", "fatal": True, "message": "Streaming is restricted to a configured app origin."})
        return
    if not dg.streaming_enabled():
        emit({"type": "error", "fatal": True, "message": "Deepgram streaming is not configured (DEEPGRAM_API_KEY)."})
        return
    refused = spend_check("negotiation-stream", request.args.get("access", ""))
    if refused is not None:
        body = refused[0].get_json() if isinstance(refused, tuple) else {}
        emit({"type": "error", "fatal": True, "message": (body or {}).get("error") or "Inference is not available."})
        return
    collection = get_db().negotiation_sessions
    session = collection.find_one({"_id": session_id}, {"trace": 0})
    if not session or session.get("status") != "active" or session.get("mode") != "live_audio":
        emit({"type": "error", "fatal": True, "message": "No active live negotiation with this ID."})
        return
    context = StreamContext(session, emit)
    try:
        context.connect()
    except dg.DeepgramError as error:
        emit({"type": "error", "fatal": True, "message": str(error)})
        return
    emit({"type": "ready", "provider": "Deepgram", "model": context.listen.model, "language": context.language,
          "turn_detection": "Flux native end of turn" if context.listen.flux else "Nova-3 endpointing + UtteranceEnd",
          "connect_ms": context.listen.connect_ms, "sample_rate": dg.CAPTURE_RATE})
    expires = datetime.fromisoformat(session["expires_at"])
    last_check = monotonic()
    try:
        while True:
            data = ws.receive(timeout=1)
            if monotonic() - last_check > 5:
                last_check = monotonic()
                current = collection.find_one({"_id": session_id}, {"status": 1})
                if not current or current.get("status") not in ("active", "paused_guard") or nv.now() > expires:
                    emit({"type": "error", "fatal": True, "message": "The negotiation is no longer active."})
                    break
            if data is None:
                continue
            if isinstance(data, (bytes, bytearray)):
                context.audio(data)
                continue
            try:
                message = json.loads(data)
            except ValueError:
                continue
            if message.get("type") == "playback":
                context.playback(message)
            elif message.get("type") == "close":
                break
    finally:
        context.close()
