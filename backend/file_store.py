"""Uploaded documents stored in MongoDB instead of the container filesystem.

Hosted containers (Render, Cloud Run) have an ephemeral disk, so tender attachments, supplier quotations and supplier
messages are kept in MongoDB. Each file is addressed by a logical path such as `tender/<id>/<version>/<name>` or
`submissions/<bid_id>/<name>`, which matches the URL layout used before (`/static/<path>`).

Layout: one metadata document in `stored_files` (`_id` = path) and the content split into chunks of at most 4 MiB in
`stored_file_chunks`, so files larger than MongoDB's 16 MiB document limit (tender PDFs up to 24 MiB) fit. A replaced
file is written under a new version first and the old chunks are removed afterwards, so readers never see a mix.

Files written by older versions under `backend/static/` are still read from disk as a fallback (local development).
"""
import hashlib
import mimetypes
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from bson.binary import Binary

FILES = "stored_files"
CHUNKS = "stored_file_chunks"
CHUNK_BYTES = 4 * 1024 * 1024
LEGACY_ROOT = (Path(__file__).resolve().parent / "static").resolve()


def _clean(path):
    parts = [part for part in str(path).replace("\\", "/").split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise ValueError("The stored file path is invalid.")
    return "/".join(parts)


def tender_path(tender_id, version, filename):
    return _clean(f"tender/{tender_id}/{version or ''}/{filename}")


def submission_path(bid_id, filename):
    from werkzeug.utils import secure_filename
    return _clean(f"submissions/{secure_filename(str(bid_id))}/{filename}")


def content_type(path):
    return mimetypes.guess_type(path)[0] or "application/octet-stream"


def ensure_indexes(db):
    db[CHUNKS].create_index([("file", 1), ("version", 1), ("n", 1)], unique=True, name="file_chunks")


def put(db, path, data, mime=None):
    """Store `data` (bytes) at `path`, replacing any earlier file. Returns the metadata document."""
    path = _clean(path)
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("Stored file content must be bytes.")
    data = bytes(data)
    version = uuid4().hex
    chunks = [data[start:start + CHUNK_BYTES] for start in range(0, len(data), CHUNK_BYTES)] or [b""]
    for index, chunk in enumerate(chunks):
        db[CHUNKS].insert_one({"file": path, "version": version, "n": index, "data": Binary(chunk)})
    meta = {"_id": path, "version": version, "length": len(data), "chunks": len(chunks),
            "sha256": hashlib.sha256(data).hexdigest(), "content_type": mime or content_type(path),
            "uploaded_at": datetime.now(timezone.utc)}
    previous = db[FILES].find_one_and_replace({"_id": path}, meta, upsert=True)
    if previous and previous.get("version") != version:
        db[CHUNKS].delete_many({"file": path, "version": previous.get("version")})
    return meta


def _legacy(path):
    candidate = (LEGACY_ROOT / path).resolve()
    if LEGACY_ROOT in candidate.parents and candidate.is_file():
        return candidate
    return None


def stat(db, path):
    """Metadata for `path` ({length, content_type, ...}) or None."""
    try:
        path = _clean(path)
    except ValueError:
        return None
    meta = db[FILES].find_one({"_id": path})
    if meta:
        return meta
    legacy = _legacy(path)
    if legacy:
        return {"_id": path, "length": legacy.stat().st_size, "content_type": content_type(path), "legacy": True}
    return None


def get(db, path, max_bytes=None):
    """Return the bytes stored at `path`, or None when it does not exist or exceeds `max_bytes`."""
    try:
        path = _clean(path)
    except ValueError:
        return None
    meta = db[FILES].find_one({"_id": path})
    if meta:
        if max_bytes is not None and meta.get("length", 0) > max_bytes:
            return None
        rows = sorted(db[CHUNKS].find({"file": path, "version": meta["version"]}), key=lambda row: row["n"])
        if len(rows) != meta.get("chunks"):
            return None  # a concurrent replacement removed this version; the caller treats it as missing
        data = b"".join(bytes(row["data"]) for row in rows)
        return data if len(data) == meta.get("length") else None
    legacy = _legacy(path)
    if legacy and (max_bytes is None or legacy.stat().st_size <= max_bytes):
        return legacy.read_bytes()
    return None


def delete(db, path):
    try:
        path = _clean(path)
    except ValueError:
        return
    meta = db[FILES].find_one_and_delete({"_id": path})
    db[CHUNKS].delete_many({"file": path})
    if meta is None:
        legacy = _legacy(path)
        if legacy:
            legacy.unlink(missing_ok=True)
