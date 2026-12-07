"""ElevenLabs characters used by this work, from the stored TTS events and probe artifacts (the API key lacks the
user_read permission, so the account quota itself cannot be read)."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import database  # noqa: E402

db = database.client_for()[database.DB_NAME]
sessions = list(db.negotiation_sessions.find({"tts_events": {"$exists": True}}, {"tts_events": 1, "created_at": 1}))
chars = requests = 0
for session in sessions:
    for row in session.get("tts_events") or []:
        if row.get("phase") == "requested" and not row.get("cached"):
            requests += 1
            chars += row.get("chars") or 0
probe = json.loads((HERE / "tts-probe.json").read_text(encoding="utf-8")) if (HERE / "tts-probe.json").exists() else {"runs": []}
probe_cost = sum(int(row.get("character_cost") or 0) for run in probe["runs"] for row in run.get("tts", []) if row.get("ok"))
probe_chars = sum(row.get("chars") or 0 for run in probe["runs"] for row in run.get("tts", []) if row.get("ok"))
print(json.dumps({"negotiation_sessions_with_tts": len(sessions), "tts_requests": requests, "tts_characters": chars,
                  "probe_characters": probe_chars, "probe_character_cost_header": probe_cost}, indent=1))
