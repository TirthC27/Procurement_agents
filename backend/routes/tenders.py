import os
import json
import re
from flask import Blueprint, request, jsonify
from pymongo.errors import DuplicateKeyError
import agent
import file_store
from database import get_db
from werkzeug.utils import secure_filename
import uuid
from datetime import datetime
from pathlib import Path
from functools import lru_cache

from demo_models import ModelFailure
from procurement import procurement_tender, tender_budget, validate_ceiling, validate_items
from routes.demo import enqueue
from spend_guard import check as spend_check
from tender_evidence import (
    GROUPS, MAX_PDF_BYTES, answer_question, fingerprint, index_document, prepare_index, retrieve, tender_models,
    tenders_requirements,
)

tenders_bp = Blueprint('tenders', __name__)
BENCHMARK = Path(__file__).resolve().parents[1] / "evaluation" / "tender-held.json"
PROTECTED = {"intelligence_documents", "simulated_award", "award", "attachments", "tender_id", "items_source", "items_derivation",
             "budget_history", "procurement_mode", "mode_history", "agent", "agent_lease"}
ATTACHMENT_TYPES = {".pdf", ".png", ".jpg", ".jpeg", ".xlsx", ".xls", ".csv", ".docx", ".doc", ".txt"}


def accept_items(data):
    if "items" in data:
        data["items"] = validate_items(data["items"])
        data["items_source"] = {"method": "entered_in_tender_manager"}
    if "budget_ceiling" in data:
        # Optional mandatory ceiling; distinct from the estimated value (mount), which is never enforced.
        data["budget_ceiling"] = validate_ceiling(data["budget_ceiling"])


def link_document(db, tender_key, attachment, data):
    if not data or len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF-"):
        raise ValueError("Expected a valid PDF up to 24 MiB.")
    key, needs_index = prepare_index(db, data)
    name = attachment["file_name"]
    linked = {"filename": name, "document_id": key}
    update = db.tenders.update_one({"_id": tender_key, "attachments": {"$elemMatch": attachment}}, [{"$set": {
        "intelligence_documents": {"$concatArrays": [{"$filter": {
            "input": {"$ifNull": ["$intelligence_documents", []]}, "cond": {"$ne": ["$$this.filename", name]}
        }}, [linked]]},
    }}])
    if needs_index:
        enqueue(index_document, db, key, data)
    if not update.matched_count:
        raise ValueError("The attachment changed during indexing. Select the current PDF.")
    return key, needs_index


def attachment_path(tender_id, attachment):
    """Logical storage path of a tender attachment (see file_store); served at /static/<path>."""
    name = attachment.get("file_name") or ""
    if secure_filename(name) != name or secure_filename(tender_id) != tender_id:
        raise ValueError("The tender attachment path is invalid.")
    return file_store.tender_path(tender_id, secure_filename(attachment.get("version", "")), name)


def attachment_bytes(db, tender_id, attachment, max_bytes=None):
    try:
        return file_store.get(db, attachment_path(tender_id, attachment), max_bytes)
    except ValueError:
        return None


@lru_cache(maxsize=2)
def reference_comparison(version):
    try:
        result = json.loads(BENCHMARK.read_text(encoding="utf8"))
        if not all(row["total"] == 44 for row in result["results"].values()):
            return None
        # Comparable subset: the questions every scored profile answered without a provider failure.
        rows = {}
        for batch in result.get("batches", []):
            for row in batch.get("results", []):
                rows.setdefault(batch["profile"], {})[row["id"]] = row
        scored = {profile: {key for key, row in answers.items() if not row.get("error")} for profile, answers in rows.items()}
        compared = [profile for profile, keys in scored.items() if keys]
        common = set.intersection(*(scored[profile] for profile in compared)) if compared else set()
        subset = {"questions": len(common),
                  "correct": {profile: sum(bool(rows[profile][key].get("correct")) for key in common) for profile in compared}}
        return {"fingerprints": [item["fingerprint"] for item in result["corpus"].values()],
                "profiles": result["results"], "matched_subset": subset,
                "provenance": "Reproduced from the frozen tender-held.json; see evaluation/BENCHMARK_PROVENANCE.md"}
    except (OSError, ValueError, KeyError):
        return None

def get_tender_collection():
    return get_db().tenders

@tenders_bp.route('/tenders', methods=['GET'])
def get_tenders():
    """Get all tenders
    """
    db = get_db()
    tenders = list(db.tenders.find({}, {
        '_id': 0,
        'tender_id': 1,
        'title': 1,
        'description': 1,
        'stage': 1,
        'end_date': 1,
        'amount': 1,
        'earnest_money_deposit': 1,
        'items': 1,
        'award': 1,
    }))
    return jsonify(tenders), 200

@tenders_bp.route('/portal/tenders', methods=['GET'])
def get_tenders2():
    """Get all tenders
    """
    db = get_db()
    tenders = list(db.tenders.find({"stage": "live"}, {
        '_id': 0,
        'tender_id': 1,
        'title': 1,
        'description': 1,
        'stage': 1,
        'end_date': 1,
        'amount': 1,
        "attachments": 1,
        'earnest_money_deposit': 1
    }))
    return jsonify(tenders), 200







@tenders_bp.route('/tenders/<id>', methods=['GET'])
def get_tender(id):
    """Get a tender details by id"""
    db = get_db()
    tender = db.tenders.find_one({'tender_id': id}, {'_id': 0, 'agent_lease': 0})
    if tender:
        tender["procurement_mode"] = agent.mode_of(tender)
        tender["procurement"] = {"items_reason": procurement_tender(tender)["items_reason"],
                                 "submissions": db.submissions.count_documents({"tender_id": id}),
                                 "budget": tender_budget(db, {**tender, "intelligence_documents": tender.get("intelligence_documents", [])})}
        return jsonify(tender), 200
    return jsonify({'error': 'Tender not found'}), 404

@tenders_bp.route('/tenders', methods=['POST'])
def create_tender():
    """Create a new tender"""
    db = get_db()
    data = request.json
    if not isinstance(data, dict) or not data:
        return jsonify({'error': 'No data provided'}), 400
    if data.get("stage") == "awarded":
        return jsonify(error="Use the award decision workflow to award a tender."), 409
    # New tenders default to Agent Mode; "manual" may be chosen at creation.
    explicit = "procurement_mode" in data
    mode = data.get("procurement_mode", "agent")
    if mode not in agent.MODES:
        return jsonify(error="procurement_mode must be agent or manual."), 400
    for key in PROTECTED - {"tender_id"}:
        data.pop(key, None)
    try:
        accept_items(data)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    
    # Next sequence number for this year's IDs (TND-<year>-<n>). A unique index on tender_id resolves races.
    prefix = f"TND-{datetime.now().year}-"
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    numbers = [int(match.group(1)) for row in db.tenders.find({}, {"_id": 0, "tender_id": 1})
               if isinstance(row.get("tender_id"), str) and (match := pattern.match(row["tender_id"]))]
    sequence = max(numbers, default=0) + 1

    data['procurement_mode'] = mode
    data['mode_history'] = [{"from": None, "to": mode, "by": "Tender creation" if explicit else "Tender creation default",
                             "at": datetime.utcnow().isoformat()}]
    for _ in range(20):
        new_id = f"{prefix}{sequence:03d}"
        data['tender_id'] = new_id
        data.pop('_id', None)
        try:
            db.tenders.insert_one(data)
            break
        except DuplicateKeyError:
            sequence += 1
    else:
        return jsonify(error="A tender ID could not be allocated. Try again."), 409
    agent.record_event(db, new_id, "mode_changed", f"Tender created in {'Agent' if mode == 'agent' else 'Manual'} Mode.",
                       actor_type="system", actor="Tender Manager", result=mode, evidence={"mode": mode},
                       key=f"{new_id}:created-mode")
    
    return jsonify({"message": "Tender created successfully", "tender_id": new_id, "procurement_mode": mode}), 201

@tenders_bp.route('/tenders/<id>', methods=['PUT'])
def update_tender(id):
    """Update a tender details/status by id"""
    db = get_db()
    data = request.json
    if not isinstance(data, dict) or not data:
        return jsonify({'error': 'No data provided'}), 400
    if data.get("stage") == "awarded":
        return jsonify(error="Use the award decision workflow to award a tender."), 409
    if any(key.split(".", 1)[0] in PROTECTED for key in data):
        return jsonify(error="Use the attachment and award workflows to change those fields."), 400
    try:
        accept_items(data)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    
    # if stage is live/awarded, then edit is restricted
    existing_tender = db.tenders.find_one({'tender_id': id})
    if not existing_tender:
        return jsonify({'error': 'Tender not found'}), 404
    if existing_tender['stage'] in ['live', 'awarded']:
        return jsonify({'error': 'Cannot edit tender in live or awarded stage'}), 403
        
    result = db.tenders.update_one(
        {'tender_id': id},
        {'$set': data}
    )
    
    if result.matched_count:
        updated_tender = db.tenders.find_one({'tender_id': id}, {'_id': 0})
        return jsonify(updated_tender), 200
    return jsonify({'error': 'Tender not found'}), 404

@tenders_bp.route('/tenders/<id>', methods=['DELETE'])
def delete_tender(id):
    """Delete a tender by id"""
    db = get_db()
    if db.tenders.find_one({'tender_id': id, 'award': {'$exists': True}}, {'_id': 1}):
        return jsonify(error="An awarded tender is kept as an audit record and cannot be deleted."), 409
    result = db.tenders.delete_one({'tender_id': id})
    if result.deleted_count:
        return jsonify({'message': 'Tender deleted'}), 200
    return jsonify({'error': 'Tender not found'}), 404

@tenders_bp.route('/tenders/<id>/attachments', methods=['POST'])
def add_attachment(id):
    """Add attachment to a tender by id"""
    db = get_db()
    request.max_content_length = MAX_PDF_BYTES + 256 * 1024
    tender = db.tenders.find_one({"tender_id": id}, {"_id": 1})
    if not tender:
        return jsonify(error="Tender not found."), 404
    if 'file' not in request.files:
        return jsonify({'error': 'No file part'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'No selected file'}), 400
    
    if file:
        filename = secure_filename(file.filename)
        if not filename:
            return jsonify(error="Expected a valid attachment name."), 400
        if Path(filename).suffix.lower() not in ATTACHMENT_TYPES:
            return jsonify(error="Unsupported attachment type."), 400
        is_pdf = filename.lower().endswith(".pdf")
        if is_pdf:
            refused = spend_check("tender-indexing")
            if refused is not None:
                return refused
            header = file.stream.read(5)
            file.stream.seek(0)
            if header != b"%PDF-":
                return jsonify(error="Expected a valid PDF."), 400
        version = uuid.uuid4().hex
        attachment_data = {
            "file_name": filename,
            "url": f"/static/tender/{id}/{version}/{filename}",
            "version": version,
        }
        try:
            file_path = attachment_path(id, attachment_data)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        data = file.stream.read(MAX_PDF_BYTES + 1)
        if not data or len(data) > MAX_PDF_BYTES:
            return jsonify(error="Tender attachments must be non-empty and at most 24 MiB."), 400
        file_store.put(db, file_path, data)
        
        result = db.tenders.update_one(
            {'tender_id': id},
            [{"$set": {
                "attachments": {"$concatArrays": [{"$filter": {"input": {"$ifNull": ["$attachments", []]},
                    "cond": {"$ne": ["$$this.file_name", filename]}}}, [attachment_data]]},
                "intelligence_documents": {"$filter": {"input": {"$ifNull": ["$intelligence_documents", []]},
                    "cond": {"$ne": ["$$this.filename", filename]}}},
            }}]
        )
        
        if is_pdf:
            try:
                key, _ = link_document(db, tender["_id"], attachment_data, data)
                return jsonify(**attachment_data, document_id=key), 201
            except ValueError as error:
                return jsonify(**attachment_data, indexing_error=str(error)), 201
        return jsonify(attachment_data), 201

@tenders_bp.route('/tenders/<id>/attachments/<filename>', methods=['DELETE'])
def remove_attachment(id, filename):
    """Remove attachment from a tender by id"""
    db = get_db()
    old = db.tenders.find_one({"tender_id": id, "attachments.file_name": filename}, {"attachments.$": 1})
    if not old:
        return jsonify(error="Attachment or tender not found."), 404
    attachment = old["attachments"][0]
    result = db.tenders.update_one(
        {'tender_id': id, 'attachments': {'$elemMatch': attachment}},
        {'$pull': {'attachments': attachment, 'intelligence_documents': {'filename': filename}}}
    )
    
    if result.modified_count:
        try:
            file_store.delete(db, attachment_path(id, attachment))
        except ValueError:
            pass
        return jsonify({'message': 'Attachment removed'}), 200
    
    return jsonify({'error': 'Attachment or Tender not found'}), 404


@tenders_bp.route("/tenders/<id>/intelligence", methods=["GET", "POST"])
def intelligence(id):
    db = get_db()
    tender = db.tenders.find_one({"tender_id": id}, {"attachments": 1, "intelligence_documents": 1, "external_source_url": 1})
    if not tender:
        return jsonify(error="Tender not found."), 404
    attachments = {item["file_name"]: item for item in tender.get("attachments", [])
                   if item.get("file_name", "").lower().endswith(".pdf")}
    if request.method == "POST":
        body = request.get_json(silent=True)
        name = body.get("filename") if isinstance(body, dict) else None
        if not isinstance(name, str) or name not in attachments or secure_filename(name) != name:
            return jsonify(error="Select a PDF attached to this tender."), 400
        refused = spend_check("tender-indexing")
        if refused is not None:
            return refused
        data = attachment_bytes(db, id, attachments[name], MAX_PDF_BYTES)
        if data is None:
            return jsonify(error="The tender attachment is unavailable."), 404
        try:
            key, needs_index = link_document(db, tender["_id"], attachments[name], data)
        except ValueError as error:
            return jsonify(error=str(error)), 409
        return jsonify(document_id=key, cache_hit=not needs_index), 202 if needs_index else 200
    documents = []
    for link in tender.get("intelligence_documents", []):
        if link["filename"] in attachments:
            metadata = db.tender_documents.find_one({"_id": link["document_id"]}, {"trace": 0})
            if metadata:
                documents.append({**metadata, **link, "url": attachments[link["filename"]]["url"]})
    comparison = reference_comparison(BENCHMARK.stat().st_mtime_ns) if BENCHMARK.is_file() else None
    if comparison and not any(doc["fingerprint"] in comparison["fingerprints"] for doc in documents):
        comparison = None
    full = db.tenders.find_one({"_id": tender["_id"]}, {"tender_id": 1, "items": 1, "items_source": 1,
                                                       "items_derivation": 1, "title": 1, "award": 1})
    return jsonify(documents=documents, attachments=list(attachments.values()), title=full.get("title"),
                   items=full.get("items", []), items_source=full.get("items_source"), award=full.get("award"),
                   items_reason=procurement_tender(full)["items_reason"],
                   publisher_url=tender.get("external_source_url"), benchmark=comparison)


@tenders_bp.post("/tenders/<id>/intelligence/<document_id>/query")
def query_intelligence(id, document_id):
    db = get_db()
    tender = db.tenders.find_one({"tender_id": id, "intelligence_documents.document_id": document_id},
                                 {"intelligence_documents": 1, "attachments": 1})
    if not tender:
        return jsonify(error="Document is not linked to this tender."), 404
    doc = db.tender_documents.find_one({"_id": document_id, "state": "ready"})
    if not doc:
        return jsonify(error="Wait for the tender document to finish indexing."), 409
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Expected a query request."), 400
    trace = []
    models = tender_models(trace.append)
    try:
        mode = data.get("mode")
        if mode == "trace":
            return jsonify(trace=doc.get("trace", []))
        if mode == "tables":
            page = data.get("page")
            if type(page) is not int or not 1 <= page <= doc["page_count"]:
                return jsonify(error="Select a page in this PDF."), 400
            saved = db.tender_pages.find_one({"document_id": document_id, "page": page}, {"tables": 1})
            if "tables" in (saved or {}):
                return jsonify(tables=saved["tables"])
            link = next(item for item in tender["intelligence_documents"] if item["document_id"] == document_id)
            attachment = next((item for item in tender.get("attachments", []) if item["file_name"] == link["filename"]), None)
            content = attachment_bytes(db, id, attachment, MAX_PDF_BYTES) if attachment else None
            if content is None:
                return jsonify(error="The original tender attachment is unavailable."), 404
            from io import BytesIO
            import pdfplumber
            if fingerprint(content) != doc["fingerprint"]:
                return jsonify(error="The file changed. Index the current attachment first."), 409
            with pdfplumber.open(BytesIO(content)) as pdf:
                tables = [table[:150] for table in pdf.pages[page-1].extract_tables()][:20]
            db.tender_pages.update_one({"document_id": document_id, "page": page}, {"$set": {"tables": tables}})
            return jsonify(tables=tables)
        if mode in (None, "answer", "search", "requirements"):
            refused = spend_check(f"tender-{mode or 'answer'}")
            if refused is not None:
                return refused
        if mode == "requirements":
            group = data.get("group")
            if not isinstance(group, str) or group not in GROUPS:
                return jsonify(error="Select a valid requirement category."), 400
            result = {"requirements": tenders_requirements(db, document_id, group, models)}
        else:
            question = data.get("question")
            section = data.get("section")
            if not isinstance(question, str) or not 3 <= len(question.strip()) <= 1000:
                return jsonify(error="Enter a question or search phrase of 3–1,000 characters."), 400
            if section is not None and (not isinstance(section, str) or len(section) > 130):
                return jsonify(error="Invalid section filter."), 400
            page_range = data.get("pages")
            if page_range is not None and (not isinstance(page_range, list) or len(page_range) != 2
                    or any(type(number) is not int for number in page_range)
                    or not 1 <= page_range[0] <= page_range[1] <= doc["page_count"]):
                return jsonify(error="Select a valid PDF page range."), 400
            rows = list(db.tender_chunks.find({"document_id": document_id}))
            passages = retrieve(models, rows, question, profile="evidence", k=5, pool=12,
                                section=section, page_range=page_range)
            result = {"passages": passages} if mode == "search" else answer_question(models, question, passages)
        return jsonify(**result, trace=trace)
    except ModelFailure as error:
        return jsonify(error=str(error), trace=trace), 502


@tenders_bp.put("/tenders/<id>/budget-ceiling")
def set_budget_ceiling(id):
    """Enter, correct or clear the mandatory budget ceiling, including on a live tender. Awarded tenders are final.

    Body: {"budget_ceiling": {"amount_inr", "includes_gst", "resolution_note"?} | null, "actor"}. Existing evaluations
    are re-checked against the new ceiling wherever they are ranked, priced or approved.
    """
    db = get_db()
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or "budget_ceiling" not in data:
        return jsonify(error="Send budget_ceiling (or null to clear it)."), 400
    actor = data.get("actor")
    if not isinstance(actor, str) or not actor.strip():
        return jsonify(error="An actor name is required to change a mandatory budget."), 400
    tender = db.tenders.find_one({"tender_id": id})
    if not tender:
        return jsonify(error="Tender not found."), 404
    if tender.get("award") or tender.get("stage") == "awarded":
        return jsonify(error="An awarded tender's budget cannot be changed."), 409
    try:
        ceiling = validate_ceiling(data["budget_ceiling"])
    except ValueError as error:
        return jsonify(error=str(error)), 400
    change = {"from": tender.get("budget_ceiling"), "to": ceiling, "by": actor.strip()[:80], "at": datetime.utcnow().isoformat()}
    db.tenders.update_one({"_id": tender["_id"]}, {"$set": {"budget_ceiling": ceiling}, "$push": {"budget_history": change}})
    updated = db.tenders.find_one({"_id": tender["_id"]})
    budget = tender_budget(db, updated)
    agent.record_event(db, id, "budget_updated", "Mandatory budget ceiling " + ("cleared" if ceiling is None else
                       f"set to ₹{ceiling['amount_inr']:,.2f} {'including' if ceiling['includes_gst'] else 'excluding'} GST")
                       + f"; status {budget.get('status')}.", actor_type="human", actor=actor.strip()[:80],
                       result=budget.get("status"), evidence={"from": change["from"], "to": ceiling, "status": budget.get("status")})
    agent.wake()
    return jsonify(budget=budget)


@tenders_bp.put("/tenders/<id>/procurement-mode")
def set_procurement_mode(id):
    """Switch a tender between Agent Mode and Manual Mode. Body: {"mode": "agent"|"manual", "actor"}.

    Switching keeps every stage, pricing and evaluation record. Agent Mode resumes from the current stages; it does not
    repeat completed work. An awarded tender's mode is final.
    """
    db = get_db()
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("mode") not in agent.MODES:
        return jsonify(error="Send mode: agent or manual."), 400
    actor = data.get("actor")
    if not isinstance(actor, str) or not actor.strip():
        return jsonify(error="An actor name is required to change the procurement mode."), 400
    tender = db.tenders.find_one({"tender_id": id})
    if not tender:
        return jsonify(error="Tender not found."), 404
    if tender.get("award") or tender.get("stage") == "awarded":
        return jsonify(error="An awarded tender's procurement mode cannot be changed."), 409
    mode, previous = data["mode"], agent.mode_of(tender)
    if mode != previous:
        change = {"from": previous, "to": mode, "by": actor.strip()[:80], "at": datetime.utcnow().isoformat()}
        result = db.tenders.update_one({"_id": tender["_id"], "award": {"$exists": False}},
                                       {"$set": {"procurement_mode": mode,
                                                 **({"agent.state": "manual"} if mode == "manual" else {})},
                                        "$push": {"mode_history": change}})
        if not result.matched_count:
            return jsonify(error="The tender changed. Reload and try again."), 409
        agent.record_event(db, id, "mode_changed", f"Switched to {'Agent' if mode == 'agent' else 'Manual'} Mode.",
                           actor_type="human", actor=actor.strip()[:80], result=mode, evidence=change)
        if mode == "agent":
            agent.wake()
    updated = db.tenders.find_one({"_id": tender["_id"]}, {"procurement_mode": 1, "agent": 1, "mode_history": 1})
    return jsonify(procurement_mode=agent.mode_of(updated), agent=updated.get("agent"),
                   mode_history=updated.get("mode_history", []))


@tenders_bp.get("/tenders/<id>/activity")
def tender_activity(id):
    """Persisted procurement events for the tender (agent, human, supplier and engine actions), oldest first."""
    db = get_db()
    tender = db.tenders.find_one({"tender_id": id}, {"procurement_mode": 1, "agent": 1, "award": 1, "mode_history": 1})
    if not tender:
        return jsonify(error="Tender not found."), 404
    state = (tender.get("agent") or {})
    if tender.get("award"):
        state = {**state, "state": "awarded"}
    elif not agent.is_agent(tender):
        state = {**state, "state": "manual"}
    return jsonify(procurement_mode=agent.mode_of(tender), agent=state, mode_history=tender.get("mode_history", []),
                   events=agent.timeline(db, id))
