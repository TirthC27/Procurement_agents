"""Root-cause evidence for the latest human Deccan negotiation (session 7c9e053b...). Exports the stored supplier-turn
audio (accepted turns only; the old route did not keep rejected or ignored segments), re-transcribes each turn with SIE
Whisper (the live model) and ElevenLabs Scribe v3, and reports audio statistics and the live timeline.

Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/elevenlabs-voice-final/investigate_deccan_session.py
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
sys.path.insert(0, str(BACKEND))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")
import database  # noqa: E402
import elevenlabs_voice as el  # noqa: E402
import voice_audio  # noqa: E402
from demo_models import DemoModels, ModelFailure  # noqa: E402

SESSION = sys.argv[1] if len(sys.argv) > 1 else "7c9e053b40154ec7996211b56e0c3c56"
db = database.client_for()[database.DB_NAME]
session = db.negotiation_sessions.find_one({"_id": SESSION})
audio_dir = HERE / "deccan-session-audio"
audio_dir.mkdir(exist_ok=True)
models = DemoModels(lambda entry: None)
rows = []
stored = {row["turn"]: bytes(row["wav"]) for row in db.negotiation_audio.find({"session_id": SESSION})}
for turn in session["turns"]:
    entry = {"turn": turn["n"], "received_at": turn["at"], "live_transcript": turn["text"], "valid": turn.get("valid"),
             "audio": turn.get("audio"), "client": turn.get("client"),
             "live_interpretation": {key: (turn.get("interpretation") or {}).get(key) for key in ("source", "model", "latency_ms")},
             "grounding": turn.get("grounding")}
    wav = stored.get(turn["n"])
    if wav:
        path = audio_dir / f"turn{turn['n']:02d}.wav"
        path.write_bytes(wav)
        entry["audio_file"] = str(path.relative_to(HERE))
        try:
            entry["sie_whisper_now"] = models.transcribe(wav, "wav", "investigation", cached=False)["text"]
        except ModelFailure as error:
            entry["sie_whisper_now"] = f"error: {error}"
        for language in ("en", "hinglish"):
            try:
                entry[f"scribe_v3_{language}"] = el.transcribe(wav, language=language, keyterms=False)["text"]
            except el.ElevenLabsError as error:
                entry[f"scribe_v3_{language}"] = f"error: {error}"
        entry["stats_now"] = voice_audio.audio_stats(wav)
    else:
        entry["audio_file"] = None
    rows.append(entry)
    print(f"turn {turn['n']}: live={turn['text'][:80]!r}\n   whisper_now={entry.get('sie_whisper_now', '')[:120]!r}"
          f"\n   scribe_en={entry.get('scribe_v3_en', '')[:160]!r}\n   scribe_hinglish={entry.get('scribe_v3_hinglish', '')[:160]!r}"
          f"\n   duration={turn['audio'].get('duration_ms')} voiced={turn['audio'].get('voiced_ms')} peak={turn['audio'].get('peak_dbfs')}"
          f" clipped={turn['audio'].get('clipped_pct')} client={turn.get('client')}")
timeline = []
for turn in session["turns"]:
    timeline.append({"at": turn["at"], "event": f"supplier turn {turn['n']} received", "text": turn["text"][:120]})
for event in session.get("speech_events") or []:
    timeline.append({"at": event["at"], "event": f"buyer speech {event['phase']} ({event.get('action')})",
                     "interrupted": event.get("interrupted")})
for row in session.get("ignored_segments") or []:
    timeline.append({"at": row["at"], "event": "segment ignored", "reason": row.get("reason"), "text": row.get("text", "")[:80]})
timeline.sort(key=lambda row: row["at"])
out = {"session_id": SESSION, "supplier_id": session["supplier_id"], "tender_id": session["tender_id"],
       "stt": session.get("stt"), "reasoning": session.get("reasoning"), "tts": session.get("tts"),
       "dialogue": session.get("dialogue"), "turns": rows, "timeline": timeline,
       "counteroffers": session.get("counteroffers"), "outcome": session.get("outcome"),
       "offer_history": session["lines"][0].get("history"), "verification": session.get("verification")}
(HERE / "deccan-session-investigation.json").write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
