"""How many hosted-inference requests (spend guard) fall in the current hourly window, by minute offset."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import database  # noqa: E402

db = database.client_for()[database.DB_NAME]
now = datetime.now(timezone.utc)
print([(k, db.inference_usage.count_documents({"at": {"$gte": now - timedelta(hours=1) + timedelta(minutes=k)}}))
       for k in range(0, 60, 5)])
