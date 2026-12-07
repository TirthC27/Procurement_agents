import math
import uuid
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_from_directory
from werkzeug.utils import secure_filename

import agent
import spreadsheet
from database import get_db
from demo_data import SUPPLIER_BY_ID
from financial import budget_check
from procurement import (active_versions, current_budget_block, pricing_record, rank_submissions, supplier_for_name,
                         tender_budget, tender_document_state)
from routes.demo import MAX_FILE_BYTES, check_pdf_pages, limit_text, start_submission_evaluation
from spend_guard import check as spend_check

submissions_bp = Blueprint('submissions', __name__)
ALLOWED_ATTACHMENTS = {".pdf": (b"%PDF-",), ".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
                       # Spreadsheets are validated structurally by spreadsheet.read_workbook (format, macros, encryption, limits).
                       ".xlsx": None, ".xls": None, ".csv": None}
SECTIONS = ("verification", "eligibility", "technical", "financial", "legal")
LANGUAGES = {"en", "hi", "hinglish"}
AGENT_MODE_ERROR = ("This tender is in Agent Mode: the BidTrust agent performs intermediate stage transitions and pricing. "
                    "Switch to Manual Mode to approve stages by hand.")


def now():
    return datetime.now(timezone.utc).isoformat()


def section_scores(evaluation):
    return {f"{'elegibility' if name == 'eligibility' else name}_score": (evaluation.get(name) or {}).get("score")
            for name in SECTIONS}


def evidence_status(evaluation, documents):
    evidence = (evaluation or {}).get("tender_evidence") or {}
    if not documents:
        return None
    if evidence.get("document_ids") != documents:
        return "pending"
    if any(item.get("status") == "violation" for item in evidence.get("findings", [])):
        return "held"
    return "review" if evidence.get("needs_review") else "checked"


@submissions_bp.route("/submissions/<bid_id>/tender-evidence", methods=["GET"])
def submission_tender_evidence(bid_id):
    db = get_db()
    bid = db.submissions.find_one({"bid_id": bid_id})
    if not bid:
        return jsonify(error="Submission not found."), 404
    tender = db.tenders.find_one({"tender_id": bid["tender_id"]}) or {}
    snapshot, _ = tender_document_state(db, tender) if tender else ([], None)
    saved = (bid.get("evaluation") or {}).get("tender_evidence")
    return jsonify(evaluation=saved if saved and saved.get("document_ids") == snapshot else None,
                   evaluation_state=bid.get("evaluation_state"), error=bid.get("evaluation_error"))


@submissions_bp.post("/submissions/<bid_id>/evaluate")
@submissions_bp.post("/submissions/<bid_id>/tender-evidence")
def evaluate_submission(bid_id):
    refused = spend_check("submission-evaluation")
    if refused is not None:
        return refused
    try:
        run_id = start_submission_evaluation(get_db(), bid_id)
    except ValueError as error:
        return jsonify(error=str(error)), 409
    return jsonify(run_id=run_id, evaluation_state="queued"), 202


@submissions_bp.route('/tenders/<tender_id>/submit', methods=['POST'])
@submissions_bp.route('/tenders/<tender_id>/submissions', methods=['POST'])
def create_submission(tender_id):
    """Create a supplier submission linked to a registered synthetic supplier when one matches."""
    db = get_db()
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        return jsonify({'error': 'No data provided'}), 400
    required_fields = ['bidder_name', 'bidder_contact', 'bidder_phone', 'bidder_email', 'bid_amount']
    missing_fields = [field for field in required_fields if field not in data]
    if missing_fields:
        return jsonify({'error': f'Missing required fields: {", ".join(missing_fields)}'}), 400
    if any(not isinstance(data[field], str) or not data[field].strip() for field in required_fields[:-1]):
        return jsonify({'error': 'Bidder name and contact fields must be nonempty text.'}), 400
    amount = data['bid_amount']
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not 0 <= amount <= 10**12 or not math.isfinite(amount):
        return jsonify({'error': 'Bid amount must be a finite, non-negative INR amount.'}), 400
    tender = db.tenders.find_one({'tender_id': tender_id}, {'_id': 1, 'stage': 1, 'award': 1})
    if not tender:
        return jsonify({'error': 'Tender not found.'}), 404
    if tender.get('award') or tender.get('stage') == 'awarded':
        return jsonify({'error': 'This tender has already been awarded.'}), 409
    if 'bid_id' in data and (not isinstance(data['bid_id'], str) or not data['bid_id'].strip()):
        return jsonify({'error': 'Bid ID must be nonempty text.'}), 400
    if data.get('bid_id') and db.submissions.find_one({'bid_id': data['bid_id']}, {'_id': 1}):
        return jsonify({'error': 'Bid ID already exists.'}), 409
    supplier_id = data.get('supplier_id')
    if supplier_id is not None and supplier_id not in SUPPLIER_BY_ID:
        return jsonify({'error': 'Select a supplier from the synthetic supplier register.'}), 400
    supplier = SUPPLIER_BY_ID.get(supplier_id) or supplier_for_name(data.get('company_name')) or supplier_for_name(data['bidder_name'])
    if supplier_id and supplier_for_name(data['bidder_name']) not in (None, supplier):
        return jsonify({'error': 'The bidder name belongs to a different registered supplier.'}), 400
    language = data.get('language', 'en')
    if language not in LANGUAGES:
        return jsonify({'error': 'Language must be en, hi, or hinglish.'}), 400
    record = {key: data[key] for key in (*required_fields, 'company_name', 'bid_id') if key in data}
    record.update(
        bid_id=record.get('bid_id') or f"bid-{uuid.uuid4().hex}", tender_id=tender_id,
        supplier_id=supplier["id"] if supplier else None, language=language,
        submitted_at=datetime.utcnow(), current_stage=0, attachments=[], stage_history=[],
    )
    db.submissions.insert_one(record)
    agent.record_event(db, tender_id, 'submission_received', f"Supplier submission received from {record['bidder_name']}.",
                       actor_type='supplier', actor=record['bidder_name'], bid=record, result='received',
                       evidence={'registered': supplier is not None, 'supplier_id': record['supplier_id']},
                       key=f"{record['bid_id']}:received")
    return jsonify({"message": "Submission created successfully", "bid_id": record['bid_id'],
                    "supplier_id": record["supplier_id"],
                    "registered": supplier is not None}), 201


@submissions_bp.get('/tenders/<tender_id>/submissions-kanban')
def submissions_kanban(tender_id):
    db = get_db()
    columns = {str(stage): [] for stage in range(2, 7)}
    submissions = list(db.submissions.find({'tender_id': tender_id}, {'_id': 0}))
    versions = active_versions(submissions)
    tender = db.tenders.find_one({'tender_id': tender_id}) or {}
    budget = tender_budget(db, tender) if tender and not tender.get('award') else None
    ranking = rank_submissions(submissions, budget)
    for submission in submissions:
        stage = submission.get('current_stage', 0)
        stage = min(max(stage, 2), 6) if type(stage) is int else 2
        version = versions.get(submission['bid_id']) or {}
        quotation = (submission.get('evaluation') or {}).get('quotation') or {}
        block = current_budget_block(budget, submission)
        category = version.get('category')
        if block and category == 'eligible':
            category = 'held' if block['level'] == 'hold' else 'clarification'
        rank = ranking.get(submission['bid_id']) or {}
        columns[str(stage)].append({
            'evaluation_status': (submission.get('evaluation') or {}).get('status'),
            'policy_score': rank.get('policy_score'), 'policy_rank': rank.get('rank'),
            'agent': submission.get('agent'), 'pricing_finalized': bool(submission.get('pricing')),
            'budget_block': block, 'revision_of': submission.get('revision_of'),
            'bid_id': submission['bid_id'], 'bidder_name': submission.get('bidder_name'),
            'supplier_id': submission.get('supplier_id'), 'current_stage': submission.get('current_stage', 0),
            'submission_date': submission.get('submitted_at'), 'eval_score': submission.get('evaluation_score'),
            'evaluation_state': submission.get('evaluation_state'), 'attachments': submission.get('attachments', []),
            'award': submission.get('award'),
            # The evaluated GST-inclusive quotation total; None (not 0) when no quotation has been evaluated.
            # `bid_amount` is an intake placeholder and is not a quotation amount.
            'quotation_total_paise': quotation.get('gross_paise'),
            'category': category, 'active': version.get('active', False),
        })
    if request.args.get('meta') == '1':
        # Opt-in envelope so existing callers that expect the bare column map are unchanged.
        return jsonify(columns=columns, procurement_mode=agent.mode_of(tender), agent=tender.get('agent'))
    return jsonify(columns)


@submissions_bp.route('/tenders/<tender_id>/submissions', methods=['GET'])
def get_submissions(tender_id):
    db = get_db()
    tender = db.tenders.find_one({"tender_id": tender_id}) or {}
    documents = tender_document_state(db, tender)[0] if tender else []
    result = []
    submissions = list(db.submissions.find({'tender_id': tender_id}))
    # An awarded tender's comparison is a historical record; the ceiling gate protects open decisions only.
    budget = tender_budget(db, tender) if tender and not tender.get('award') else None
    ranking = rank_submissions(submissions, budget)
    versions = active_versions(submissions)
    for sub in submissions:
        evaluation = sub.get('evaluation') or {}
        supplier = SUPPLIER_BY_ID.get(sub.get('supplier_id'))
        version = versions.get(sub.get('bid_id')) or {}
        block = current_budget_block(budget, sub)
        if block and version.get('category') == 'eligible':
            # The stored evaluation was eligible, but the tender's current mandatory ceiling blocks it.
            version = {**version, 'category': 'held' if block['level'] == 'hold' else 'clarification'}
        result.append({
            'active': version.get('active', False), 'category': version.get('category'),
            'version': version.get('version'), 'versions': version.get('versions'),
            'superseded_by': version.get('superseded_by'), 'revision_of': sub.get('revision_of'),
            'source': 'negotiation' if sub.get('revision_of') else 'upload',
            'negotiation': sub.get('negotiation'), 'submitted_at': sub.get('submitted_at'),
            'quote_reference': (evaluation.get('quotation') or {}).get('reference'),
            'provider_failures': evaluation.get('provider_failures') or [],
            'vendor_name': sub.get('bidder_name') or (supplier or {}).get('name'),
            'supplier_id': sub.get('supplier_id'), 'supplier_name': (supplier or {}).get('name'),
            'submission_id': sub.get('bid_id'),
            'total_score': sub.get('evaluation_score'),
            'individual_scores': section_scores(evaluation),
            'current_stage': sub.get('current_stage', 0),
            'evaluation_state': sub.get('evaluation_state'),
            'evaluation_run_id': sub.get('evaluation_run_id'),
            'evaluation_status': evaluation.get('status'),
            'evaluation_error': sub.get('evaluation_error'),
            'tender_evidence_status': evidence_status(evaluation, documents),
            'pricing_finalized': bool(sub.get('pricing')),
            'awarded': bool(sub.get('award')),
            'quotation_total_paise': (evaluation.get('quotation') or {}).get('gross_paise'),
            'policy_rank': (ranking.get(sub.get('bid_id')) or {}).get('rank'),
            'policy_score': (ranking.get(sub.get('bid_id')) or {}).get('policy_score'),
            'policy_components': (ranking.get(sub.get('bid_id')) or {}).get('components'),
            'budget_block': block,
            'agent': sub.get('agent'),
            'agents': evaluation.get('agents'),
            'source_format': (evaluation.get('quotation') or {}).get('source_format'),
        })
    order = {"eligible": 0, "provider_pending": 1, "clarification": 2, "pending": 3, "held": 4, "failed": 5,
             "no_quotation": 6, "superseded": 7}
    result.sort(key=lambda row: (order.get(row['category'], 7), row['policy_rank'] or 0, str(row['vendor_name'] or ''),
                                 -(row['version'] or 0)))
    return jsonify(result), 200


@submissions_bp.route('/submissions/<bid_id>', methods=['GET'])
def get_submission(bid_id):
    db = get_db()
    submission = db.submissions.find_one({'bid_id': bid_id}, {'_id': 0})
    if not submission:
        return jsonify({'error': 'Submission not found'}), 404
    supplier = SUPPLIER_BY_ID.get(submission.get('supplier_id'))
    if supplier:
        submission['vendor_details'] = supplier
    tender_doc = db.tenders.find_one({'tender_id': submission.get('tender_id')}) or {}
    tender = {key: tender_doc[key] for key in ('items', 'award', 'title', 'amount', 'budget_ceiling') if key in tender_doc} or None
    submission['tender'] = tender
    budget = tender_budget(db, tender_doc) if tender_doc else None
    submission['budget_state'] = budget
    submission['budget_block'] = current_budget_block(budget, submission)
    quotation = (submission.get('evaluation') or {}).get('quotation') or {}
    # Authoritative comparison with the tender's estimated value (not a ceiling; its tax basis is not recorded).
    submission['budget_check'] = budget_check((tender or {}).get('amount'), quotation.get('net_paise'),
                                              quotation.get('gross_paise'))
    return jsonify(submission), 200


@submissions_bp.route('/submissions/<bid_id>/attachments/<filename>', methods=['GET'])
def get_submission_attachment(bid_id, filename):
    root = (Path(current_app.static_folder) / 'submissions').resolve()
    directory = (root / secure_filename(bid_id)).resolve()
    if directory.parent != root:
        return jsonify(error="Attachment not found."), 404
    return send_from_directory(directory, filename)


@submissions_bp.route('/submissions/<bid_id>/attachments', methods=['POST'])
def add_submission_attachment(bid_id):
    """Upload a quotation PDF, PNG or JPEG within the configured size and page limits and start the SIE evaluation."""
    db = get_db()
    request.max_content_length = MAX_FILE_BYTES + 256 * 1024
    submission = db.submissions.find_one({'bid_id': bid_id}, {'_id': 1, 'tender_id': 1, 'award': 1})
    if not submission:
        return jsonify({'error': 'Submission not found.'}), 404
    if submission.get('award'):
        return jsonify({'error': 'An awarded submission cannot be changed.'}), 409
    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'error': 'Select a quotation file.'}), 400
    filename = secure_filename(file.filename)
    suffix = Path(filename).suffix.lower()
    if not filename or suffix not in ALLOWED_ATTACHMENTS:
        return jsonify({'error': 'Upload a PDF, PNG, JPEG, XLSX, XLS or CSV quotation.'}), 400
    data = file.stream.read(MAX_FILE_BYTES + 1)
    if not data or len(data) > MAX_FILE_BYTES:
        return jsonify({'error': f'Quotation files must be at most {MAX_FILE_BYTES / 1048576:g} MiB ({limit_text()}).'}), 400
    if ALLOWED_ATTACHMENTS[suffix] and not data.startswith(ALLOWED_ATTACHMENTS[suffix]):
        return jsonify({'error': 'The file contents do not match its type.'}), 400
    if ALLOWED_ATTACHMENTS[suffix] is None:
        try:
            spreadsheet.read_workbook(data, filename)
        except spreadsheet.SpreadsheetError as error:
            return jsonify({'error': str(error)}), 400
    if suffix == '.pdf':
        try:
            check_pdf_pages(data)
        except ValueError as error:
            return jsonify({'error': str(error)}), 400
    refused = spend_check("submission-evaluation")
    if refused is not None:
        return refused
    upload_folder = (Path(current_app.static_folder) / 'submissions' / secure_filename(bid_id)).resolve()
    upload_folder.mkdir(parents=True, exist_ok=True)
    (upload_folder / filename).write_bytes(data)
    attachment_data = {"file_name": filename, "url": f"/submissions/{bid_id}/attachments/{filename}",
                       "uploaded_at": datetime.utcnow(), "bytes": len(data)}
    db.submissions.update_one({'bid_id': bid_id}, [{"$set": {"attachments": {"$concatArrays": [
        {"$filter": {"input": {"$ifNull": ["$attachments", []]}, "cond": {"$ne": ["$$this.file_name", filename]}}},
        [attachment_data]]}}}])
    agent.record_event(db, submission.get('tender_id'), 'quotation_received', f'Quotation file {filename} received.',
                       actor_type='supplier', actor='Supplier upload', bid={**submission, 'bid_id': bid_id}, result='received',
                       evidence={'file_name': filename, 'bytes': len(data)})
    try:
        run_id = start_submission_evaluation(db, bid_id)
    except ValueError as error:
        return jsonify(**attachment_data, evaluation_error=str(error)), 201
    return jsonify(**attachment_data, evaluation_run_id=run_id), 201


MESSAGE_FILE = "supplier_message.txt"


@submissions_bp.post('/submissions/<bid_id>/message')
def add_submission_message(bid_id):
    """Record a supplier's WhatsApp-style text quotation and evaluate it with the shared text extraction."""
    db = get_db()
    submission = db.submissions.find_one({'bid_id': bid_id}, {'_id': 1, 'tender_id': 1, 'award': 1, 'supplier_id': 1,
                                                              'bidder_name': 1})
    if not submission:
        return jsonify({'error': 'Submission not found.'}), 404
    if submission.get('award'):
        return jsonify({'error': 'An awarded submission cannot be changed.'}), 409
    data = request.get_json(silent=True) or {}
    text = data.get('text')
    if not isinstance(text, str) or not text.strip() or len(text) > 9000:
        return jsonify({'error': 'Paste the supplier message (1 to 9,000 characters).'}), 400
    refused = spend_check("submission-evaluation")
    if refused is not None:
        return refused
    folder = (Path(current_app.static_folder) / 'submissions' / secure_filename(bid_id)).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / MESSAGE_FILE).write_text(text.strip(), encoding='utf-8')
    attachment = {"file_name": MESSAGE_FILE, "url": f"/submissions/{bid_id}/attachments/{MESSAGE_FILE}",
                  "uploaded_at": datetime.utcnow(), "bytes": len(text.encode('utf-8')), "kind": "message",
                  "channel": data.get('channel') if data.get('channel') in ('whatsapp', 'email', 'sms') else 'whatsapp'}
    db.submissions.update_one({'bid_id': bid_id}, [{"$set": {"attachments": {"$concatArrays": [
        {"$filter": {"input": {"$ifNull": ["$attachments", []]}, "cond": {"$ne": ["$$this.file_name", MESSAGE_FILE]}}},
        [attachment]]}}}])
    agent.record_event(db, submission.get('tender_id'), 'quotation_received', 'Supplier text message received.',
                       actor_type='supplier', actor=attachment['channel'].capitalize() + ' message',
                       bid={**submission, 'bid_id': bid_id}, result='received',
                       evidence={'file_name': MESSAGE_FILE, 'characters': len(text), 'channel': attachment['channel']})
    try:
        run_id = start_submission_evaluation(db, bid_id)
    except ValueError as error:
        return jsonify(**attachment, evaluation_error=str(error)), 201
    return jsonify(**attachment, evaluation_run_id=run_id), 201


@submissions_bp.get('/submissions/<bid_id>/attachments/<filename>/preview')
def preview_submission_attachment(bid_id, filename):
    """Read-only workbook preview of a stored spreadsheet attachment (deterministic, no inference)."""
    from routes.demo import spreadsheet_summary
    bid = get_db().submissions.find_one({'bid_id': bid_id, 'attachments.file_name': filename}, {'_id': 1})
    root = (Path(current_app.static_folder) / 'submissions').resolve()
    path = (root / secure_filename(bid_id) / secure_filename(filename)).resolve()
    if not bid or path.parent.parent != root or not path.is_file() or path.suffix.lower() not in ('.xlsx', '.xls', '.csv'):
        return jsonify(error="Spreadsheet attachment not found."), 404
    try:
        return jsonify(spreadsheet_summary(path.read_bytes(), filename))
    except spreadsheet.SpreadsheetError as error:
        return jsonify(error=str(error)), 400


@submissions_bp.get('/submissions/<bid_id>/quotation.csv')
def export_quotation_csv(bid_id):
    """Extracted quotation lines and cell evidence as CSV. Supplier text is neutralised against formula injection."""
    import csv
    import io
    bid = get_db().submissions.find_one({'bid_id': bid_id}, {'evaluation': 1, 'bidder_name': 1})
    if not bid or not (bid.get('evaluation') or {}).get('quotation'):
        return jsonify(error="No evaluated quotation."), 404
    evaluation = bid['evaluation']
    quotation = evaluation['quotation']
    refs = (evaluation.get('document') or {}).get('cell_refs') or {}
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["supplier", "reference", "sku", "quantity", "unit", "net_unit_inr", "net_inr", "gst_inr", "gross_inr",
                     "quantity_cell", "unit_price_cell"])
    for index, line in enumerate(quotation.get('lines') or []):
        writer.writerow([spreadsheet.csv_safe(value) for value in (
            quotation.get('supplier'), quotation.get('reference'), line.get('sku'), line.get('quantity'), line.get('unit'),
            line.get('net_unit_paise', 0) / 100, line.get('net_paise', 0) / 100, line.get('gst_paise', 0) / 100,
            line.get('gross_paise', 0) / 100,
            ((refs.get(f"lines.{index}.quantity") or [{}])[0]).get('ref'),
            ((refs.get(f"lines.{index}.unit_price_inr") or [{}])[0]).get('ref'))])
    return current_app.response_class(output.getvalue(), mimetype='text/csv',
                                      headers={'Content-Disposition': f'attachment; filename="{secure_filename(bid_id)}.csv"'})


@submissions_bp.post('/submissions/<bid_id>/pricing')
def finalize_pricing(bid_id):
    """Persist the evaluated quotation's pricing. Does not award the tender or commit money."""
    db = get_db()
    data = request.get_json(silent=True) or {}
    reviewer = data.get('reviewer')
    if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer) > 80:
        return jsonify(error="A reviewer name is required to finalize pricing."), 400
    bid = db.submissions.find_one({'bid_id': bid_id})
    if not bid:
        return jsonify(error="Submission not found."), 404
    evaluation = bid.get('evaluation') or {}
    quotation = evaluation.get('quotation') or {}
    if bid.get('evaluation_state') != 'completed' or evaluation.get('state') != 'completed':
        return jsonify(error="Complete the supplier evaluation before finalizing pricing."), 409
    if evaluation.get('status') != 'eligible' or quotation.get('gross_paise') is None:
        return jsonify(error="Only a policy-eligible quotation with computed totals can be priced."), 409
    tender = db.tenders.find_one({'tender_id': bid['tender_id']}) or {}
    if agent.is_agent(tender):
        return jsonify(error=AGENT_MODE_ERROR), 409
    block = current_budget_block(tender_budget(db, tender), bid)
    if block:
        return jsonify(error=block['message'], budget_block=block), 409
    versions = active_versions(list(db.submissions.find({'tender_id': bid['tender_id']})))
    if not (versions.get(bid_id) or {}).get('active'):
        return jsonify(error="A newer quotation version exists for this supplier. Finalize pricing on the active version."), 409
    if (bid.get('pricing') or {}).get('evaluation_id') == evaluation.get('evaluation_id'):
        return jsonify(pricing=bid['pricing'], already_finalized=True), 200
    pricing = pricing_record(bid, evaluation, reviewer.strip(), "human")
    result = db.submissions.update_one({'_id': bid['_id'], 'evaluation.evaluation_id': evaluation['evaluation_id']},
                                       {'$set': {'pricing': pricing}})
    if not result.modified_count:
        return jsonify(error="The evaluation changed while pricing. Reload and try again."), 409
    agent.record_event(db, bid['tender_id'], 'pricing_finalized', 'Pricing finalized by a reviewer (Manual Mode). '
                       'This is not an award and commits no funds.', actor_type='human', actor=reviewer.strip(), bid=bid,
                       result='passed', evidence={key: pricing.get(key) for key in (
                           'pricing_id', 'quote_reference', 'net_paise', 'gst_paise', 'total_paise', 'commits_funds')},
                       evaluation_id=evaluation['evaluation_id'])
    return jsonify(pricing=pricing), 200


@submissions_bp.route('/submissions/<submission_id>/update_stage', methods=['POST'])
def update_submission_stage(submission_id):
    """Advance to the next evaluation stage. Awarding (stage 6) only happens through the approval workflow."""
    db = get_db()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Expected a JSON stage request.'}), 400
    submission = db.submissions.find_one({'bid_id': submission_id})
    if not submission:
        return jsonify({'error': 'Submission not found'}), 404
    old_stage = submission.get('current_stage', 0)
    if type(old_stage) is not int or old_stage >= 5:
        return jsonify({'error': 'This submission must be reviewed through the approval workflow.'}), 409
    next_stage = max(3, old_stage + 1)
    new_stage = data.get('stage', next_stage)
    if type(new_stage) is not int or new_stage != next_stage:
        return jsonify({'error': 'Only the next evaluation stage can be selected.'}), 400
    if submission.get('evaluation_state') != 'completed':
        return jsonify({'error': 'Complete the supplier evaluation before advancing this submission.'}), 409
    tender = db.tenders.find_one({'tender_id': submission.get('tender_id')}) or {}
    if agent.is_agent(tender):
        # In Agent Mode the backend agent performs these transitions; reviewers only give the final approval.
        return jsonify({'error': AGENT_MODE_ERROR}), 409
    if new_stage >= 5:
        # Manual moves into final review follow the same mandatory budget rule as the AI evaluation.
        block = current_budget_block(tender_budget(db, tender), submission)
        if block:
            return jsonify({'error': block['message'], 'budget_block': block}), 409
    reviewer = data.get('reviewer') if isinstance(data.get('reviewer'), str) and data['reviewer'].strip() else 'Unrecorded reviewer'
    result = db.submissions.update_one(
        {'_id': submission['_id'], 'current_stage': submission.get('current_stage', {'$exists': False})},
        {'$set': {'current_stage': new_stage},
         '$push': {'stage_history': {'from': old_stage, 'to': new_stage, 'by': reviewer.strip()[:80], 'at': now()}}}
    )
    if not result.matched_count:
        return jsonify({'error': 'The submission stage changed. Reload and try again.'}), 409
    label = {3: 'RFI approved', 4: 'Technical Evaluation approved', 5: 'Financial Proposal approved'}.get(new_stage, 'Stage approved')
    agent.record_event(db, submission.get('tender_id'), 'stage_approved', f'{label} by a reviewer (Manual Mode).',
                       actor_type='human', actor=reviewer.strip()[:80], bid=submission, result='passed',
                       evidence={'stage_move': {'from': old_stage, 'to': new_stage}},
                       evaluation_id=(submission.get('evaluation') or {}).get('evaluation_id'))
    return jsonify({"message": "Stage updated successfully", "old_stage": old_stage, "new_stage": new_stage}), 200
