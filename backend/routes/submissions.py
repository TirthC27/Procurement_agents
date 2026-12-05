import math
import uuid
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_from_directory
from werkzeug.utils import secure_filename

from database import get_db
from demo_data import SUPPLIER_BY_ID
from procurement import rank_submissions, supplier_for_name, tender_document_state
from routes.demo import MAX_FILE_BYTES, start_submission_evaluation
from spend_guard import check as spend_check

submissions_bp = Blueprint('submissions', __name__)
ALLOWED_ATTACHMENTS = {".pdf": (b"%PDF-",), ".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",)}
SECTIONS = ("verification", "eligibility", "technical", "financial", "legal")
LANGUAGES = {"en", "hi", "hinglish"}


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
    return jsonify({"message": "Submission created successfully", "bid_id": record['bid_id'],
                    "supplier_id": record["supplier_id"],
                    "registered": supplier is not None}), 201


@submissions_bp.get('/tenders/<tender_id>/submissions-kanban')
def submissions_kanban(tender_id):
    columns = {str(stage): [] for stage in range(2, 7)}
    for submission in get_db().submissions.find({'tender_id': tender_id}, {'_id': 0}):
        stage = submission.get('current_stage', 0)
        stage = min(max(stage, 2), 6) if type(stage) is int else 2
        columns[str(stage)].append({
            'bid_id': submission['bid_id'], 'bidder_name': submission.get('bidder_name'),
            'supplier_id': submission.get('supplier_id'), 'current_stage': submission.get('current_stage', 0),
            'submission_date': submission.get('submitted_at'), 'eval_score': submission.get('evaluation_score'),
            'evaluation_state': submission.get('evaluation_state'), 'attachments': submission.get('attachments', []),
            'award': submission.get('award'),
        })
    return jsonify(columns)


@submissions_bp.route('/tenders/<tender_id>/submissions', methods=['GET'])
def get_submissions(tender_id):
    db = get_db()
    tender = db.tenders.find_one({"tender_id": tender_id}) or {}
    documents = tender_document_state(db, tender)[0] if tender else []
    result = []
    submissions = list(db.submissions.find({'tender_id': tender_id}))
    ranking = rank_submissions(submissions)
    for sub in submissions:
        evaluation = sub.get('evaluation') or {}
        supplier = SUPPLIER_BY_ID.get(sub.get('supplier_id'))
        result.append({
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
        })
    result.sort(key=lambda row: (row['policy_rank'] is None, row['policy_rank'] or 0, -(row['total_score'] or 0)))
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
    tender = db.tenders.find_one({'tender_id': submission.get('tender_id')}, {'_id': 0, 'items': 1, 'award': 1, 'title': 1})
    submission['tender'] = tender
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
    """Upload a quotation PDF, PNG or JPEG (≤ 2 MiB) and start the shared SIE evaluation."""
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
        return jsonify({'error': 'Upload a PDF, PNG or JPEG quotation.'}), 400
    data = file.stream.read(MAX_FILE_BYTES + 1)
    if not data or len(data) > MAX_FILE_BYTES:
        return jsonify({'error': 'Quotation files must be smaller than 2 MiB.'}), 400
    if not data.startswith(ALLOWED_ATTACHMENTS[suffix]):
        return jsonify({'error': 'The file contents do not match its type.'}), 400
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
    try:
        run_id = start_submission_evaluation(db, bid_id)
    except ValueError as error:
        return jsonify(**attachment_data, evaluation_error=str(error)), 201
    return jsonify(**attachment_data, evaluation_run_id=run_id), 201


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
    if (bid.get('pricing') or {}).get('evaluation_id') == evaluation.get('evaluation_id'):
        return jsonify(pricing=bid['pricing'], already_finalized=True), 200
    pricing = {"pricing_id": f"PRC-{uuid.uuid4().hex[:12].upper()}", "evaluation_id": evaluation['evaluation_id'],
               "quotation_id": quotation.get('quotation_id'), "quote_reference": quotation.get('reference'),
               "supplier_id": bid.get('supplier_id'), "total_paise": quotation['gross_paise'],
               "net_paise": quotation.get('net_paise'), "gst_paise": quotation.get('gst_paise'),
               "lines": quotation.get('lines', []), "currency": "INR", "finalized_by": reviewer.strip(),
               "at": now(), "simulated": True, "commits_funds": False}
    result = db.submissions.update_one({'_id': bid['_id'], 'evaluation.evaluation_id': evaluation['evaluation_id']},
                                       {'$set': {'pricing': pricing}})
    if not result.modified_count:
        return jsonify(error="The evaluation changed while pricing. Reload and try again."), 409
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
    reviewer = data.get('reviewer') if isinstance(data.get('reviewer'), str) and data['reviewer'].strip() else 'Unrecorded reviewer'
    result = db.submissions.update_one(
        {'_id': submission['_id'], 'current_stage': submission.get('current_stage', {'$exists': False})},
        {'$set': {'current_stage': new_stage},
         '$push': {'stage_history': {'from': old_stage, 'to': new_stage, 'by': reviewer.strip()[:80], 'at': now()}}}
    )
    if not result.matched_count:
        return jsonify({'error': 'The submission stage changed. Reload and try again.'}), 409
    return jsonify({"message": "Stage updated successfully", "old_stage": old_stage, "new_stage": new_stage}), 200
