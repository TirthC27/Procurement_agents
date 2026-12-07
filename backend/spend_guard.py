"""Lightweight protection against uncontrolled hosted-inference spending.

Every endpoint that can start paid inference passes through `inference_guard`. It enforces:
* an optional shared access token (`INFERENCE_ACCESS_TOKEN`, sent as `X-BidTrust-Access`),
* an administrator pause switch stored in MongoDB,
* a per-client hourly limit and a global daily limit, counted in MongoDB.
"""
import hmac
import os
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import jsonify, request

from database import get_db

SETTINGS_ID = "inference"
_indexed = []  # the TTL index is created once per process (bootstrap.py also ensures it)


def limits():
    return {
        "hourly_per_client": int(os.getenv("INFERENCE_HOURLY_LIMIT", "120")),
        "daily_total": int(os.getenv("INFERENCE_DAILY_LIMIT", "1500")),
        "token_required": bool(os.getenv("INFERENCE_ACCESS_TOKEN", "").strip()),
    }


def settings(db):
    return db.app_settings.find_one({"_id": SETTINGS_ID}) or {"_id": SETTINGS_ID, "paused": False}


def usage(db):
    now = datetime.now(timezone.utc)
    return {
        "last_hour": db.inference_usage.count_documents({"at": {"$gte": now - timedelta(hours=1)}}),
        "last_day": db.inference_usage.count_documents({"at": {"$gte": now - timedelta(days=1)}}),
    }


def check(kind, supplied=None):
    """Return None when inference may start, otherwise a Flask error response. `supplied` is the access token when the
    caller cannot send headers (browser WebSockets pass it as a query parameter instead)."""
    token = os.getenv("INFERENCE_ACCESS_TOKEN", "").strip()
    supplied = request.headers.get("X-BidTrust-Access", "") if supplied is None else supplied
    if token and not hmac.compare_digest(supplied, token):
        return jsonify(error="This deployment requires an inference access token."), 403
    db = get_db()
    if settings(db).get("paused"):
        return jsonify(error="Hosted inference is paused by an administrator. Resume it in Admin › System."), 503
    if not _indexed:
        db.inference_usage.create_index("at", expireAfterSeconds=2 * 86400)
        _indexed.append(True)
    now = datetime.now(timezone.utc)
    from auth import client_ip
    client = client_ip()
    rules = limits()
    if db.inference_usage.count_documents({"client": client, "at": {"$gte": now - timedelta(hours=1)}}) >= rules["hourly_per_client"]:
        return jsonify(error="Hourly inference limit reached for this client. Try again later."), 429
    if db.inference_usage.count_documents({"at": {"$gte": now - timedelta(days=1)}}) >= rules["daily_total"]:
        return jsonify(error="Daily inference budget for this deployment is exhausted."), 429
    db.inference_usage.insert_one({"client": client, "kind": kind, "at": now})
    return None


def access_check():
    """Access token and administrator pause only (no usage count). For requests whose cost is already bounded by a
    counted request, e.g. speech for a reply produced by a counted negotiation turn (at most two syntheses each)."""
    token = os.getenv("INFERENCE_ACCESS_TOKEN", "").strip()
    if token and not hmac.compare_digest(request.headers.get("X-BidTrust-Access", ""), token):
        return jsonify(error="This deployment requires an inference access token."), 403
    if settings(get_db()).get("paused"):
        return jsonify(error="Hosted inference is paused by an administrator. Resume it in Admin › System."), 503
    return None


def inference_guard(kind):
    def decorate(view):
        @wraps(view)
        def guarded(*args, **kwargs):
            refused = check(kind)
            return refused if refused is not None else view(*args, **kwargs)
        return guarded
    return decorate
