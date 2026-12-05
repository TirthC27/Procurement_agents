"""Vendor views over the synthetic supplier register used by the procurement engine."""
from flask import Blueprint, jsonify, request

from database import get_db
from demo_data import SUPPLIER_BY_ID
from procurement import now, vendor_overview, vendor_profile

vendors_bp = Blueprint('vendors', __name__)


@vendors_bp.get('/vendors')
def list_vendors():
    return jsonify(vendors=vendor_overview(get_db()), synthetic=True, source="Synthetic supplier register (mock)")


@vendors_bp.get('/vendors/<vendor_id>')
def get_vendor(vendor_id):
    profile = vendor_profile(get_db(), vendor_id)
    if profile is None:
        return jsonify(error="Supplier not found in the synthetic register."), 404
    return jsonify(profile), 200


@vendors_bp.post('/vendors/<vendor_id>/notes')
def add_note(vendor_id):
    if vendor_id not in SUPPLIER_BY_ID:
        return jsonify(error="Supplier not found in the synthetic register."), 404
    data = request.get_json(silent=True) or {}
    note, reviewer = data.get("note"), data.get("reviewer")
    if not isinstance(note, str) or not 1 <= len(note.strip()) <= 1000 or not isinstance(reviewer, str) or not reviewer.strip():
        return jsonify(error="Enter a note of up to 1,000 characters and a reviewer name."), 400
    record = {"supplier_id": vendor_id, "note": note.strip(), "reviewer": reviewer.strip()[:80], "at": now()}
    get_db().vendor_notes.insert_one(dict(record))
    return jsonify(record), 201
