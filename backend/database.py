import os
from threading import Lock

from dotenv import load_dotenv
from flask import current_app, g, has_app_context
from pymongo import MongoClient

load_dotenv()

_clients = {}
_lock = Lock()


def db_name():
    # The database name is fixed per deployment; "db" is the name every existing installation uses.
    return os.environ.get("MONGODB_DB", "").strip() or "db"


DB_NAME = db_name()


def _options(uri):
    """Connection options suitable for MongoDB Atlas. Values set in the URI take precedence."""
    text = (uri or "").lower()
    options = {"appname": "bidtrust-backend"}
    if "serverselectiontimeoutms" not in text:
        options["serverSelectionTimeoutMS"] = int(os.environ.get("MONGODB_TIMEOUT_MS", "8000"))
    if "connecttimeoutms" not in text:
        options["connectTimeoutMS"] = 10000
    if "maxpoolsize" not in text:
        options["maxPoolSize"] = int(os.environ.get("MONGODB_MAX_POOL", "50"))
    if text.startswith("mongodb+srv://") or "tls=true" in text or "ssl=true" in text:
        try:
            import certifi
            options["tlsCAFile"] = certifi.where()
        except ImportError:
            pass
    return options


def client_for(uri=None):
    """Return one pooled MongoClient per URI for the whole process."""
    uri = uri or os.environ.get("MONGODB_URI")
    with _lock:
        if uri not in _clients:
            _clients[uri] = MongoClient(uri, **_options(uri))
        return _clients[uri]


def get_db():
    if not has_app_context():
        return client_for()[db_name()]
    if 'db' not in g:
        uri = current_app.config.get('MONGO_URI', os.environ.get('MONGODB_URI'))
        g.db = client_for(uri)[current_app.config.get('MONGO_DBNAME', db_name())]
    return g.db


def ping(timeout_ms=3000):
    """(ok, error text). A short connectivity check for the readiness endpoint."""
    try:
        client_for().admin.command("ping", maxTimeMS=timeout_ms)
        return True, None
    except Exception as error:  # noqa: BLE001 - reported to the health endpoint, never raised
        return False, type(error).__name__


def init_db(app):
    pass
