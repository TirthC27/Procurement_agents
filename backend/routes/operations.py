"""ERP purchase-order ledger and administration views over the same synthetic records.

Purchase orders are the simulated receipts issued by the approval workflow. Status changes here are
mock ERP events; no real order, payment or message is sent.
"""
import os

from flask import Blueprint, jsonify, request
from pymongo.errors import DuplicateKeyError

from database import get_db
from demo_data import SUPPLIER_BY_ID
from procurement import now
from routes.demo import ACTIVE
from spend_guard import SETTINGS_ID, limits, settings, usage
from vapi_voice import allowed_origins, vapi_key

operations_bp = Blueprint("operations", __name__, url_prefix="/operations")
ORDER_FLOW = ["issued", "acknowledged", "goods_received", "invoice_matched"]


def orders(db):
    rows = []
    events = {row["_id"]: row for row in db.erp_orders.find({})}
    for run in db.demo_runs.find({"receipt.id": {"$exists": True}}, {
            "receipt": 1, "award": 1, "award_voided": 1, "linked_tender": 1, "submission": 1, "scenario": 1,
            "review": 1, "decision.recommendation": 1}).sort("receipt.at", -1):
        receipt = run["receipt"]
        record = events.get(receipt["id"], {})
        proposal = (run.get("decision") or {}).get("recommendation") or {}
        rows.append({
            "po_id": receipt["id"], "run_id": run["_id"], "scenario": run.get("scenario"),
            "supplier_id": receipt["supplier_id"],
            "supplier_name": receipt.get("supplier_name") or SUPPLIER_BY_ID.get(receipt["supplier_id"], {}).get("name"),
            "tender_id": run.get("linked_tender") or receipt.get("tender_id") or proposal.get("tender_id"),
            "submission_id": run.get("submission"), "award_id": (run.get("award") or {}).get("award_id"),
            "total_paise": receipt["total_paise"], "approved_by": (run.get("review") or {}).get("reviewer"),
            "issued_at": receipt["at"], "status": "voided" if run.get("award_voided") else record.get("status", "issued"),
            "history": record.get("history", []), "void_reason": (run.get("award_voided") or {}).get("reason"),
            "simulated": True,
        })
    return rows


@operations_bp.get("/purchase-orders")
def list_orders():
    return jsonify(orders=orders(get_db()), flow=ORDER_FLOW, simulated=True)


@operations_bp.post("/purchase-orders/<po_id>/advance")
def advance_order(po_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    actor = data.get("actor")
    if not isinstance(actor, str) or not actor.strip():
        return jsonify(error="An actor name is required for ERP events."), 400
    order = next((row for row in orders(db) if row["po_id"] == po_id), None)
    if not order:
        return jsonify(error="Purchase order not found."), 404
    if order["status"] == "voided" or order["status"] == ORDER_FLOW[-1]:
        return jsonify(error="This purchase order has no further ERP steps."), 409
    target = ORDER_FLOW[ORDER_FLOW.index(order["status"]) + 1]
    try:
        result = db.erp_orders.update_one(
            {"_id": po_id, "status": {"$in": [order["status"]] + ([None] if order["status"] == "issued" else [])}},
            {"$set": {"status": target}, "$push": {"history": {"from": order["status"], "to": target,
                                                                "by": actor.strip()[:80], "at": now()}}},
            upsert=order["status"] == "issued")
    except DuplicateKeyError:
        return jsonify(error="The purchase order changed. Reload and try again."), 409
    if not (result.modified_count or result.upserted_id):
        return jsonify(error="The purchase order changed. Reload and try again."), 409
    return jsonify(next(row for row in orders(db) if row["po_id"] == po_id))


@operations_bp.get("/status")
def status():
    db = get_db()
    return jsonify({
        "providers": {"superlinked_sie": bool(os.getenv("SIE_API_KEY", "").strip()),
                      "groq": bool(os.getenv("GROQ_API_KEY", "").strip()),
                      "vapi": bool(vapi_key())},
        "models": {key: os.getenv(key) for key in ("SIE_OCR_MODEL", "SIE_EXTRACT_MODEL", "SIE_EMBED_MODEL",
                                                    "SIE_RERANK_MODEL", "SIE_GUARD_MODEL", "SIE_WHISPER_MODEL",
                                                    "GROQ_MODEL", "TENDER_GROQ_MODEL")},
        "allowed_origins": sorted(allowed_origins()),
        "inference": {**limits(), **usage(db), "paused": bool(settings(db).get("paused")),
                      "paused_by": settings(db).get("by"), "paused_at": settings(db).get("at")},
        "records": {"tenders": db.tenders.count_documents({}), "awarded_tenders": db.tenders.count_documents({"award": {"$exists": True}}),
                    "submissions": db.submissions.count_documents({}), "runs": db.demo_runs.count_documents({}),
                    "active_runs": db.demo_runs.count_documents({"state": {"$in": ACTIVE}}),
                    "purchase_orders": db.demo_runs.count_documents({"receipt.id": {"$exists": True}}),
                    "benchmarks": db.demo_benchmarks.count_documents({}),
                    "indexed_tender_documents": db.tender_documents.count_documents({"state": "ready"})},
        "recent": [{"run_id": run["_id"], "scenario": run.get("scenario"), "state": run.get("state"),
                    "decision": (run.get("decision") or {}).get("status"), "at": run.get("created_at")}
                   for run in db.demo_runs.find({}, {"scenario": 1, "state": 1, "decision.status": 1, "created_at": 1})
                   .sort("created_at", -1).limit(12)],
    })


PREFERENCE_SECTIONS = {"notifications", "system"}


@operations_bp.route("/preferences/<section>", methods=["GET", "PUT"])
def preferences(section):
    """Stored demo preferences. Saving them changes no provider behaviour and sends no notifications."""
    if section not in PREFERENCE_SECTIONS:
        return jsonify(error="Unknown preference section."), 404
    db = get_db()
    key = f"preferences:{section}"
    if request.method == "GET":
        return jsonify((db.app_settings.find_one({"_id": key}) or {}).get("values"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or len(str(data)) > 4000:
        return jsonify(error="Send a preferences object under 4 KB."), 400
    record = {"values": data, "at": now()}
    db.app_settings.update_one({"_id": key}, {"$set": record}, upsert=True)
    return jsonify(data)


@operations_bp.post("/inference")
def set_inference():
    data = request.get_json(silent=True) or {}
    actor = data.get("actor")
    if not isinstance(data.get("paused"), bool) or not isinstance(actor, str) or not actor.strip():
        return jsonify(error="Send paused (true/false) and an actor name."), 400
    get_db().app_settings.update_one({"_id": SETTINGS_ID}, {"$set": {"paused": data["paused"], "by": actor.strip()[:80],
                                                                     "at": now()}}, upsert=True)
    return status()
