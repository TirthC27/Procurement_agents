"""Latest ElevenLabs TTS events (model, voice, errors) from the most recent negotiation session."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import database  # noqa: E402

db = database.client_for()[database.DB_NAME]
session = db.negotiation_sessions.find_one({}, sort=[("created_at", -1)])
print(session["_id"], session.get("created_at"), session.get("supplier_id"))
for row in session.get("tts_events") or []:
    print(row.get("at"), row.get("phase"), row.get("model"), row.get("voice_id"),
          (row.get("error") or {}).get("message", "")[:160], row.get("voice_fallback") and "voice fallback")
for row in session.get("speech_events") or []:
    if row.get("phase") == "ended":
        print("played via", row.get("speech_api"), "|", str(row.get("model"))[:120])
