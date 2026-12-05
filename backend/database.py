import os
from threading import Lock

from dotenv import load_dotenv
from flask import current_app, g, has_app_context
from pymongo import MongoClient

load_dotenv()

_clients = {}
_lock = Lock()
DB_NAME = "db"


def client_for(uri=None):
    """Return one pooled MongoClient per URI for the whole process."""
    uri = uri or os.environ.get("MONGODB_URI")
    with _lock:
        if uri not in _clients:
            _clients[uri] = MongoClient(uri)
        return _clients[uri]


def get_db():
    if not has_app_context():
        return client_for()[DB_NAME]
    if 'db' not in g:
        uri = current_app.config.get('MONGO_URI', os.environ.get('MONGODB_URI'))
        g.db = client_for(uri)[current_app.config.get('MONGO_DBNAME', DB_NAME)]
    return g.db


def init_db(app):
    pass
