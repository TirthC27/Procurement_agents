"""Provider call durations from the stored trace of one negotiation session (agent, Guard, Scribe)."""
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import database  # noqa: E402

db = database.client_for()[database.DB_NAME]
query = {"_id": sys.argv[1]} if len(sys.argv) > 1 else {}
session = db.negotiation_sessions.find_one(query, sort=[("created_at", -1)])
groups = defaultdict(list)
for row in session.get("trace") or []:
    if row.get("status") != "completed" or row.get("duration_ms") is None:
        continue
    stage = row["stage"]
    kind = "agent" if stage.startswith("Agent") else "guard" if "Guard" in stage else "scribe" if "Scribe" in stage else stage.split(" ·")[0]
    groups[(kind, row.get("model"))].append(row["duration_ms"])
print(session["_id"])
for key, values in sorted(groups.items(), key=lambda item: str(item[0])):
    print(key, "n", len(values), "median", statistics.median(values), "max", max(values))
