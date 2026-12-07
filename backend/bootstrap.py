"""Idempotent database initialization for a new deployment (for example an empty MongoDB Atlas cluster).

* Creates the indexes the application relies on. Re-running is a no-op; an index that cannot be built (for example a
  unique index over existing duplicate rows) is logged and skipped, never dropped or rewritten.
* Seeds the synthetic demonstration tender (100 m CBL-4-FRLS, mandatory ceiling Rs 15,000 incl. GST, Agent Mode) once
  per database. A marker in `app_settings` records the seed, so a tender deleted by a user is not recreated, and a
  tender ID that already exists is never overwritten. Disable with BIDTRUST_SEED_DEMO=0.

The synthetic suppliers, catalogue and price history are defined in code (demo_data.py) and need no seeding.

Runs in a background thread at server start (so an unreachable database does not block startup or health checks) and
can be run by hand: `python bootstrap.py`.
"""
import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

from pymongo.errors import OperationFailure, PyMongoError

log = logging.getLogger("bidtrust.bootstrap")
SEED_MARKER = "seed:demo-tender-v1"
SEED_TENDER_ID = "TND-2026-001"
STATE = {"state": "pending", "error": None, "at": None, "seeded": None}

INDEXES = [
    ("tenders", "tender_id", {"unique": True, "name": "tender_id_unique"}),
    ("submissions", "bid_id", {"unique": True, "name": "bid_id_unique"}),
    ("submissions", [("tender_id", 1)], {"name": "submissions_by_tender"}),
    ("demo_runs", [("state", 1), ("worker_instance", 1)], {"name": "runs_by_state"}),
    ("demo_runs", [("submission", 1)], {"name": "runs_by_submission"}),
    ("demo_runs", [("linked_tender", 1)], {"name": "runs_by_tender"}),
    ("inference_usage", "at", {"expireAfterSeconds": 2 * 86400}),  # identical to spend_guard's index
    ("inference_usage", [("client", 1), ("at", 1)], {"name": "usage_by_client"}),
    ("worker_heartbeats", "at", {"expireAfterSeconds": 86400, "name": "heartbeat_ttl"}),
    ("auth_revoked", "expires_at", {"expireAfterSeconds": 0, "name": "revoked_ttl"}),
    ("negotiation_sessions", [("created_at", 1)], {"name": "sessions_by_created"}),
]


def ensure_indexes(db):
    import agent
    import file_store

    created, skipped = 0, []
    for collection, keys, options in INDEXES:
        try:
            db[collection].create_index(keys, **options)
            created += 1
        except OperationFailure as error:
            skipped.append(f"{collection}.{options.get('name', keys)}: {error.code}")
            log.warning("Index %s on %s was not created (%s).", options.get("name", keys), collection, error.code)
    file_store.ensure_indexes(db)
    agent._ensure_indexes(db)
    return created, skipped


def seed_demo(db):
    """Insert the synthetic demonstration tender once per database. Returns True when it was inserted now."""
    if os.getenv("BIDTRUST_SEED_DEMO", "1").strip().lower() in ("0", "false", "no"):
        return False
    if db.app_settings.find_one({"_id": SEED_MARKER}, {"_id": 1}):
        return False
    import agent
    from procurement import validate_ceiling, validate_items

    created_at = datetime.now(timezone.utc)
    tender = {
        "title": "Supply of 4 sq mm FRLS copper wire for depot rewiring (synthetic demo)",
        "description": "Supply 100 metres of 4 sq mm FRLS copper wire. Delivery within 14 days. Payment net 30 days. "
                       "Synthetic demonstration tender: upload test_data/tenders/01_Master_Tender_60_pages.pdf and the "
                       "supplier quotations in test_data/quotations to run the procurement lifecycle.",
        "amount": 15000, "earnest_money_deposit": 300,
        "budget_ceiling": validate_ceiling({"amount_inr": 15000, "includes_gst": True}),
        "items": validate_items([{"sku": "CBL-4-FRLS", "quantity": 100}]),
        "items_source": {"method": "entered_in_tender_manager"},
        "end_date": (created_at + timedelta(days=60)).isoformat(), "stage": "live",
        "tender_id": SEED_TENDER_ID, "procurement_mode": "agent",
        "mode_history": [{"from": None, "to": "agent", "by": "Deployment seed", "at": created_at.isoformat()}],
        "attachments": [], "synthetic": True, "seeded_by": SEED_MARKER,
    }
    result = db.tenders.update_one({"tender_id": SEED_TENDER_ID}, {"$setOnInsert": tender}, upsert=True)
    inserted = result.upserted_id is not None
    if inserted:
        agent.record_event(db, SEED_TENDER_ID, "mode_changed", "Synthetic demonstration tender created in Agent Mode.",
                           actor_type="system", actor="Deployment seed", result="agent", evidence={"mode": "agent"},
                           key=f"{SEED_TENDER_ID}:created-mode")
    db.app_settings.update_one({"_id": SEED_MARKER}, {"$setOnInsert": {
        "at": created_at, "tender_id": SEED_TENDER_ID, "inserted": inserted}}, upsert=True)
    return inserted


def initialize(db):
    created, skipped = ensure_indexes(db)
    seeded = seed_demo(db)
    STATE.update(state="ready", error=None, at=datetime.now(timezone.utc).isoformat(), seeded=seeded,
                 indexes=created, skipped_indexes=skipped)
    log.info("Database initialized: %d indexes ensured, demo tender %s.", created, "seeded" if seeded else "unchanged")
    return STATE


def _run(attempts):
    from database import get_db
    delay = 2.0
    for attempt in range(1, attempts + 1):
        try:
            initialize(get_db())
            return
        except PyMongoError as error:
            STATE.update(state="retrying", error=type(error).__name__, at=datetime.now(timezone.utc).isoformat())
            log.warning("Database initialization attempt %d failed (%s); retrying.", attempt, type(error).__name__)
            time.sleep(delay)
            delay = min(delay * 2, 60)
    STATE.update(state="failed")


def start(attempts=20):
    """Initialize in the background. Skipped under test runners and with BIDTRUST_BOOTSTRAP=0."""
    flag = os.getenv("BIDTRUST_BOOTSTRAP")
    if flag is not None and flag.strip().lower() in ("0", "false", "no"):
        STATE.update(state="disabled")
        return False
    entry = (sys.argv[0] if sys.argv else "") or ""
    if flag is None and any(word in entry for word in ("unittest", "pytest")):
        STATE.update(state="disabled")
        return False
    threading.Thread(target=_run, args=(attempts,), daemon=True, name="bidtrust-bootstrap").start()
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    from database import get_db
    result = initialize(get_db())
    print({key: value for key, value in result.items()})
    sys.exit(0)
