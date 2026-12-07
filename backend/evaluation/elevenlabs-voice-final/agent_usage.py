"""Token usage and latency of each agent call in the latest (or given) negotiation session."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import database  # noqa: E402

db = database.client_for()[database.DB_NAME]
query = {"_id": sys.argv[1]} if len(sys.argv) > 1 else {}
session = db.negotiation_sessions.find_one(query, sort=[("created_at", -1)])
for turn in session.get("turns") or []:
    for call in (turn.get("interpretation") or {}).get("calls") or []:
        print(turn["n"], call.get("latency_ms"), json.dumps(call.get("usage"))[:200])
