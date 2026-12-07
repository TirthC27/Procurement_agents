import logging
import os

from flask import Flask, jsonify, request
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

import auth
import bootstrap
from routes.tenders import tenders_bp
from routes.submissions import submissions_bp
from routes.vendors import vendors_bp
from routes.files import files_bp
from routes.demo import demo_bp
from routes.voice import voice_bp
from routes.operations import operations_bp
from routes.negotiation_voice import negotiation_bp
import routes.negotiation_stream  # noqa: F401  (adds the Deepgram streaming WebSocket route to negotiation_bp)
from database import init_db, ping
from vapi_voice import allowed_origins
import agent

if auth.production():
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    problems = auth.configuration_problems()
    if problems:
        # Refuse to start with an unsafe or incomplete production configuration (variable names only, never values).
        raise RuntimeError("Production configuration is incomplete: " + " ".join(problems))

# Uploaded files are served from MongoDB by routes/files.py (/static/<path>), not from the container disk.
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = int(float(os.getenv("MAX_UPLOAD_MB", "64")) * 1024 * 1024)
app.config["JSON_SORT_KEYS"] = False

# Behind Render's (or any) HTTPS proxy: trust X-Forwarded-Proto/Host so request.is_secure and generated URLs reflect
# the public https address. The client address for rate limits is read by auth.client_ip (CLIENT_IP_SOURCE).
hops = int(os.getenv("TRUST_PROXY_HOPS", "1" if auth.production() else "0"))
if hops > 0:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=0, x_proto=hops, x_host=hops)

# Browser access is limited to the configured app origins (APP_ORIGINS). Tokens travel in the Authorization header,
# not cookies, so credentials mode is off.
CORS(app, origins=sorted(allowed_origins()), supports_credentials=False, max_age=600,
     allow_headers=["Authorization", "Content-Type", "X-BidTrust-Access", "ngrok-skip-browser-warning"],
     methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])

# Initialize Database
init_db(app)

# Server-side demo authentication and request rate limiting (before every route).
auth.init_app(app)

# Register Blueprints
app.register_blueprint(tenders_bp)
app.register_blueprint(submissions_bp)
app.register_blueprint(vendors_bp)
app.register_blueprint(files_bp)
app.register_blueprint(demo_bp)
app.register_blueprint(voice_bp)
app.register_blueprint(operations_bp)
app.register_blueprint(negotiation_bp)


@app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    # Document links may carry ?access_token=; never leak the URL to other sites.
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # Tender and quotation PDFs are shown in <iframe>s of the frontend only.
    ancestors = " ".join(sorted(allowed_origins())) or "'none'"
    response.headers.setdefault("Content-Security-Policy", f"frame-ancestors 'self' {ancestors}")
    if request.is_secure or auth.production():
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.path.startswith("/api/auth/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(413)
def too_large(_error):
    # Oversized uploads are cut off before the route runs; return the configured limits as JSON for the UI.
    from routes.demo import limit_text
    return jsonify(error=f"The upload is larger than the allowed size ({limit_text()})."), 413


@app.route('/')
def index():
    return jsonify({"message": "Tender Management API is running"}), 200


@app.get('/healthz')
def healthz():
    """Liveness: the process serves requests. Used by the container health check; does not touch the database."""
    return jsonify(status="ok"), 200


@app.get('/readyz')
def readyz():
    """Readiness: database reachable, initialization and agent supervisor state. Contains no secrets."""
    ok, error = ping()
    body = {"status": "ready" if ok else "unavailable", "database": "ok" if ok else error,
            "initialization": bootstrap.STATE.get("state"), "supervisor": agent.supervisor_status(),
            "auth_required": auth.required(), "environment": "production" if auth.production() else "development"}
    return jsonify(body), 200 if ok else 503


# Idempotent indexes and the synthetic demo tender, in the background so a slow database cannot block startup.
bootstrap.start()

# Agent Mode supervisor: drives autonomous stage transitions in the backend (never in the browser). It resumes all
# Agent Mode tenders and interrupted evaluations on start-up. One process at a time holds the supervisor lease in
# MongoDB. Disabled under test runners or with BIDTRUST_AGENT_SUPERVISOR=0.
agent.start_supervisor(app)

if __name__ == '__main__':
    # Development server. Production uses gunicorn (see gunicorn.conf.py and the Dockerfile).
    port = int(os.environ.get('PORT', 8080))
    app.run(debug=False, port=port, host='0.0.0.0')
