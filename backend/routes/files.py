"""Serve uploaded documents from MongoDB (file_store). URLs keep the layout used when files lived on disk."""
from io import BytesIO

from flask import Blueprint, abort, send_file

import file_store
from database import get_db

files_bp = Blueprint('files', __name__)


def serve(path):
    db = get_db()
    meta = file_store.stat(db, path)
    data = file_store.get(db, path) if meta else None
    if data is None:
        abort(404)
    name = path.rsplit("/", 1)[-1]
    return send_file(BytesIO(data), mimetype=meta.get("content_type") or file_store.content_type(name),
                     download_name=name, max_age=0)


@files_bp.route('/static/<path:path>')
def get_static_file(path):
    """Tender attachments are stored with URLs of the form /static/tender/<id>/<version>/<file>."""
    return serve(path)


@files_bp.route('/tenders/<tender_id>/<filename>')
def get_tender_file(tender_id, filename):
    """Legacy tender attachment URL (seed data)."""
    return serve(f"tender/{tender_id}/{filename}")


@files_bp.route('/bids/<tender_id>/submissions/<vendor_identifier>/<filename>')
def get_submission_file(tender_id, vendor_identifier, filename):
    """Legacy submission attachment URL (seed data)."""
    return serve(f"bids/{tender_id}/submissions/{vendor_identifier}/{filename}")
