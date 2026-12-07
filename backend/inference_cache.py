"""Content-addressed reuse of completed model stages for resumable evaluations.

A stage is reused only when its exact inputs (model, instructions, schema and payload) were already answered
successfully. Reuse is always written to the run trace with status "cached" and the original request ID, so a
resumed evaluation never presents an earlier answer as a new inference call.
"""
import hashlib
import json
from datetime import datetime, timezone


def cache_key(*parts):
    encoded = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class InferenceCache:
    def __init__(self, collection):
        self.collection = collection
        self._indexed = False

    def _ensure_index(self):
        if not self._indexed:
            # Completed stages expire after 30 days; they are a resume aid, not an audit record.
            self.collection.create_index("created_at", expireAfterSeconds=30 * 86400)
            self._indexed = True

    def get(self, key):
        return self.collection.find_one({"_id": key})

    def put(self, key, stage, provider, model, value, meta):
        self._ensure_index()
        self.collection.update_one({"_id": key}, {"$setOnInsert": {
            "stage": stage, "provider": provider, "model": model, "value": value,
            "request_id": (meta or {}).get("request_id"), "served_by": (meta or {}).get("served_by"),
            "created_at": datetime.now(timezone.utc),
        }}, upsert=True)
