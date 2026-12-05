import os
import math
from flask import Blueprint, request, jsonify, current_app, send_from_directory
from database import get_db
from werkzeug.utils import secure_filename
import uuid
from datetime import datetime
import threading
from pathlib import Path
from ai_eval import evaluate_submission_async, evaluate_indexed_bid
from demo_models import DemoModels, ModelFailure
from demo_workflow import source_text
from tender_evidence import tender_snapshot

submissions_bp = Blueprint('submissions', __name__)


@submissions_bp.route("/submissions/<bid_id>/tender-evidence", methods=["GET", "POST"])
def submission_tender_evidence(bid_id):
    db = get_db()
    bid = db.submissions.find_one({"bid_id": bid_id})
    if not bid:
        return jsonify(error="Submission not found."), 404
    try:
        snapshot = tender_snapshot(db, bid["tender_id"])
        saved = bid.get("evaluation", {}).get("tender_evidence")
        if request.method == "GET":
            return jsonify(evaluation=saved if saved and saved.get("document_ids") == snapshot else None)
        folder = (Path(current_app.static_folder) / "submissions" / bid_id).resolve()
        text = []
        models = DemoModels(lambda _: None)
        for attachment in bid.get("attachments", []):
            name = attachment.get("file_name", "")
            path = (folder / name).resolve()
            if path.parent == folder and path.is_file() and path.suffix.lower() == ".pdf" and path.stat().st_size <= 5 * 1024 * 1024:
                text.append(source_text({"format": "pdf", "content": path.read_bytes()}, models, "Read bid PDF"))
        if not text:
            raise ValueError("Attach a readable supplier quotation PDF.")
        return jsonify(evaluation=evaluate_indexed_bid(db, bid, "\n\n".join(text)))
    except (ValueError, ModelFailure) as error:
        return jsonify(error=str(error)), 409

@submissions_bp.route('/tenders/<tender_id>/submit', methods=['POST'])
@submissions_bp.route('/tenders/<tender_id>/submissions', methods=['POST'])
def create_submission(tender_id):
    """Create a new submission for a tender"""
    db = get_db()
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        return jsonify({'error': 'No data provided'}), 400
    
    # Validate required fields
    required_fields = ['bidder_name', 'bidder_contact', 'bidder_phone', 'bidder_email', 'bid_amount']
    missing_fields = [field for field in required_fields if field not in data]
    if missing_fields:
        return jsonify({'error': f'Missing required fields: {", ".join(missing_fields)}'}), 400

    if any(not isinstance(data[field], str) or not data[field].strip() for field in required_fields[:-1]):
        return jsonify({'error': 'Bidder name and contact fields must be nonempty text.'}), 400
    amount = data['bid_amount']
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not 0 <= amount <= 10**12 or not math.isfinite(amount):
        return jsonify({'error': 'Bid amount must be a finite, non-negative INR amount.'}), 400
    if not db.tenders.find_one({'tender_id': tender_id}, {'_id': 1}):
        return jsonify({'error': 'Tender not found.'}), 404
    if 'bid_id' in data and (not isinstance(data['bid_id'], str) or not data['bid_id'].strip()):
        return jsonify({'error': 'Bid ID must be nonempty text.'}), 400
    if data.get('bid_id') and db.submissions.find_one({'bid_id': data['bid_id']}, {'_id': 1}):
        return jsonify({'error': 'Bid ID already exists.'}), 409
    # Documents enter this workflow through the attachment upload, with server-issued URLs.
    data = {key: data[key] for key in (*required_fields, 'company_name', 'bid_id', 'vendor_id') if key in data}
    
    # Create vendor if company_name is provided
    if 'company_name' in data:
        vendor_id = f"vendor-{uuid.uuid4().hex}"
        db.vendors.insert_one({
            'vendor_id': vendor_id,
            'company_name': data['company_name'],
            'created_at': datetime.utcnow()
        })
        data['vendor_id'] = vendor_id
    
    # make new bid_id like - "bid-<uuid4().hex>"
    if 'bid_id' not in data:
        data['bid_id'] = f"bid-{uuid.uuid4().hex}"
    
    data['tender_id'] = tender_id
    data['submitted_at'] = datetime.utcnow()
    
    # Default stage 0: on upload
    if 'current_stage' not in data:
        data['current_stage'] = 0
    
    # Initialize attachments list if not present
    if 'attachments' not in data:
        data['attachments'] = []
        
    db.submissions.insert_one(data)

    
    return jsonify({"message": "Submission created successfully", "bid_id": data['bid_id']}), 201


@submissions_bp.get('/tenders/<tender_id>/submissions-kanban')
def submissions_kanban(tender_id):
    columns = {str(stage): [] for stage in range(2, 7)}
    for submission in get_db().submissions.find({'tender_id': tender_id}, {'_id': 0}):
        stage = submission.get('current_stage', 0)
        stage = min(max(stage, 2), 6) if type(stage) is int else 2
        columns[str(stage)].append({
            **submission, 'submission_date': submission.get('submitted_at'), 'eval_score': submission.get('evaluation_score'),
        })
    return jsonify(columns)

@submissions_bp.route('/tenders/<tender_id>/submissions', methods=['GET'])
def get_submissions(tender_id):
    """Get all submissions for a tender with specific fields"""
    db = get_db()
    submissions = list(db.submissions.find({'tender_id': tender_id}))
    tender = db.tenders.find_one({"tender_id": tender_id}, {"intelligence_documents": 1})
    documents = sorted({item["document_id"] for item in (tender or {}).get("intelligence_documents", [])})
    
    result = []
    for sub in submissions:
        # vendor name
        vendor_name = sub.get('bidder_name')
        if not vendor_name and 'vendor_id' in sub:
            vendor = db.vendors.find_one({'vendor_id': sub['vendor_id']})
            if vendor:
                vendor_name = vendor.get('company_name')
        
        # individual scores
        individual_scores = {}
        if 'evaluation' in sub:
            eval_data = sub['evaluation']
            individual_scores = {
                'verification_score': eval_data.get('verification_score'),
                'elegibility_score': eval_data.get('elegibility_score'),
                'technical_score': eval_data.get('technical_score'),
                'financial_score': eval_data.get('financial_score'),
                'legal_score': eval_data.get('legal_score')
            }

        evidence = sub.get("evaluation", {}).get("tender_evidence", {})
        evidence_status = None
        if documents:
            evidence_status = "pending"
            if evidence.get("document_ids") == documents:
                evidence_status = ("held" if any(item["status"] == "violation" for item in evidence.get("findings", []))
                                   else "review" if evidence.get("needs_review") else "checked")
        result.append({
            'vendor_name': vendor_name,
            'submission_id': sub.get('bid_id'),
            'total_score': sub.get('evaluation_score'),
            'individual_scores': individual_scores,
            'current_stage': sub.get('current_stage', 0),
            'tender_evidence_status': evidence_status,
        })
        
    return jsonify(result), 200

@submissions_bp.route('/submissions/<bid_id>', methods=['GET'])
def get_submission(bid_id):
    """Get a specific submission details with combined evaluation logic"""
    db = get_db()
    submission = db.submissions.find_one({'bid_id': bid_id}, {'_id': 0})
    
    if not submission:
        return jsonify({'error': 'Submission not found'}), 404
        
    # Fetch associated tender to get requirements
    tender_id = submission.get('tender_id')
    tender_reqs = {}
    if tender_id:
        tender = db.tenders.find_one({'tender_id': tender_id}, {'_id': 0, 'requirements': 1})
        
        tender_reqs = tender['requirements']

    # Combine Requirements and Evaluation if evaluation exists
    if 'evaluation' in submission:
        eval_data = submission['evaluation']
        
        def merge_criteria(req_list, eval_list):
            merged = []
            if req_list and isinstance(req_list, list):
                for i, req in enumerate(req_list):
                    status = eval_list[i] if eval_list and i < len(eval_list) else None
                    merged.append({"requirement": req, "met": status})
            return merged

        # 1. Eligibility
        eligibility = {
            "score": eval_data.get('elegibility_score'),
            "reasoning": eval_data.get('elegibility_reasoning'),
            "items": merge_criteria(tender_reqs.get('eligibility'), eval_data.get('elegibility'))
        }

        # 2. Legal
        legal = {
            "score": eval_data.get('legal_score'),
            "reasoning": eval_data.get('legal_reasoning'),
            "items": merge_criteria(tender_reqs.get('legal'), eval_data.get('legal'))
        }

        # 3. Financial
        financial = {
            "score": eval_data.get('financial_score'),
            "reasoning": eval_data.get('financial_reasoning'),
            "checklist": merge_criteria(tender_reqs.get('financial_checklist'), eval_data.get('financial_checklist')),
            "breakdown": eval_data.get('financial')
        }

        # 4. Technical
        tech_skus_merged = []
        req_skus = tender_reqs.get('technical_sku', {})
        eval_skus = eval_data.get('technical_sku', {})
        
        if req_skus:
            for component, specs in req_skus.items():
                comp_results = eval_skus.get(component, [])
                spec_list = []
                if isinstance(specs, dict):
                    for idx, (spec_key, spec_val) in enumerate(specs.items()):
                        met = comp_results[idx] if idx < len(comp_results) else None
                        spec_list.append({
                            "spec": spec_key,
                            "required": spec_val,
                            "met": met
                        })
                tech_skus_merged.append({
                    "component": component,
                    "specs": spec_list
                })

        technical = {
            "score": eval_data.get('technical_score'),
            "reasoning": eval_data.get('technical_reasoning'),
            "checklist": merge_criteria(tender_reqs.get('technical_checklist'), eval_data.get('technical_checklist')),
            "skus": tech_skus_merged
        }

        # 5. Verification
        verification = {
            "score": eval_data.get('verification_score'),
            "reasoning": eval_data.get('verification_reasoning'),
            "items": []
        }
        if 'verification' in eval_data:
            for k, v in eval_data['verification'].items():
                verification['items'].append({"check": k, "passed": v})

        # Replace raw evaluation with structured data
        submission['evaluation'] = {
            "eligibility": eligibility,
            "legal": legal,
            "financial": financial,
            "technical": technical,
            "verification": verification
        }

    # Vendor details logic
    current_stage = submission.get('current_stage', 0)
    try:
        stage_val = int(current_stage)
    except (ValueError, TypeError):
        stage_val = 0

    if stage_val > 1 and 'vendor_id' in submission:
        vendor = db.vendors.find_one({'vendor_id': submission['vendor_id']}, {'_id': 0})
        if vendor:
            submission['vendor_details'] = vendor

    return jsonify(submission), 200

@submissions_bp.route('/submissions/<bid_id>/attachments/<filename>', methods=['GET'])
def get_submission_attachment(bid_id, filename):
    """Get bid file attachment by filename"""
    # serve file
    directory = os.path.join(current_app.static_folder, 'submissions', bid_id)
    return send_from_directory(directory, filename)

@submissions_bp.route('/submissions/<bid_id>/attachments', methods=['POST'])
def add_submission_attachment(bid_id):
    """Upload an attachment for a submission"""
    db = get_db()
    if not db.submissions.find_one({'bid_id': bid_id}, {'_id': 1}):
        return jsonify({'error': 'Submission not found.'}), 404
    
    if 'file' not in request.files:
        return jsonify({'error': 'No file part'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'No selected file'}), 400
        
    if file:
        filename = secure_filename(file.filename)
        # Save to static/submissions/{bid_id}/
        upload_folder = os.path.join(current_app.static_folder, 'submissions', bid_id)
        os.makedirs(upload_folder, exist_ok=True)
        
        file_path = os.path.join(upload_folder, filename)
        file.save(file_path)
        
        # URL for accessing the file
        file_url = f"/submissions/{bid_id}/attachments/{filename}"
        
        attachment_data = {
            "file_name": filename,
            "url": file_url,
            "uploaded_at": datetime.utcnow()
        }
        
        db.submissions.update_one(
            {'bid_id': bid_id},
            {'$push': {'attachments': attachment_data}, '$unset': {'evaluation.tender_evidence': ''}}
        )
        threading.Thread(target=evaluate_submission_async, args=(bid_id,), daemon=True).start()
        
        return jsonify(attachment_data), 201

@submissions_bp.route('/submissions/<submission_id>/update_stage', methods=['POST'])
def update_submission_stage(submission_id):
    """Update stage for a submission"""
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
    
    result = db.submissions.update_one(
        {'_id': submission['_id'], 'current_stage': submission.get('current_stage', {'$exists': False})},
        {'$set': {'current_stage': new_stage}}
    )
    if not result.matched_count:
        return jsonify({'error': 'The submission stage changed. Reload and try again.'}), 409
    
    return jsonify({
        "message": "Stage updated successfully",
        "old_stage": old_stage,
        "new_stage": new_stage
    }), 200


