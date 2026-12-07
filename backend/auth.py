"""Server-side demo authentication and request rate limiting.

One shared demo account is configured on the server (`DEMO_LOGIN_EMAIL`, `DEMO_LOGIN_PASSWORD`); the password never
ships in the frontend bundle. A successful sign-in returns a signed, expiring bearer token (HMAC with
`AUTH_SECRET_KEY`, via itsdangerous). When authentication is enforced, every route except the health checks, the login
route, public sample assets and the Vapi webhook requires that token:

* `Authorization: Bearer <token>` for fetch/XHR requests;
* `?access_token=<token>` for GET requests that cannot send headers (WebSocket upgrade, <iframe>/<a> document links).

Sign-out revokes the token server-side (MongoDB `auth_revoked`, expires with the token).

Enforcement is on in production (`BIDTRUST_ENV=production`) and can be switched on elsewhere with `AUTH_REQUIRED=true`.
Rate limits are kept in process memory. The backend runs as one process (see gunicorn.conf.py), so they are exact for a
single instance; they reset on restart.
"""
import hmac
import os
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from flask import Blueprint, g, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from database import get_db

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")

PUBLIC_PATHS = {"/", "/healthz", "/readyz", "/api/auth/login", "/voice-api/vapi/tool"}
PUBLIC_PREFIXES = ("/demo-api/assets/", "/voice-api/samples/")
DEV_EMAIL, DEV_PASSWORD = "admin@demo.com", "demo123"
_dev_secret = secrets.token_urlsafe(48)


def _flag(name, default=False):
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def production():
    return os.getenv("BIDTRUST_ENV", "development").strip().lower() == "production"


def required():
    return _flag("AUTH_REQUIRED", production())


def token_hours():
    return max(0.25, float(os.getenv("AUTH_TOKEN_HOURS", "12")))


def demo_email():
    return (os.getenv("DEMO_LOGIN_EMAIL") or DEV_EMAIL).strip().lower()


def demo_password():
    configured = os.getenv("DEMO_LOGIN_PASSWORD", "")
    return configured if configured else ("" if production() else DEV_PASSWORD)


def secret_key():
    return os.getenv("AUTH_SECRET_KEY", "").strip() or ("" if production() else _dev_secret)


def configuration_problems():
    """Production settings that must be present before the server accepts traffic (names only, never values)."""
    if not production():
        return []
    problems = []
    if len(os.getenv("AUTH_SECRET_KEY", "").strip()) < 32:
        problems.append("AUTH_SECRET_KEY must be set to a random value of at least 32 characters.")
    if len(os.getenv("DEMO_LOGIN_PASSWORD", "")) < 8:
        problems.append("DEMO_LOGIN_PASSWORD must be set (at least 8 characters).")
    uri = os.getenv("MONGODB_URI", "").strip()
    if not uri or "127.0.0.1" in uri or "localhost" in uri:
        problems.append("MONGODB_URI must point at the hosted database (MongoDB Atlas).")
    origins = [value.strip() for value in os.getenv("APP_ORIGINS", "").split(",") if value.strip()]
    if not origins or any(not value.startswith("https://") for value in origins):
        problems.append("APP_ORIGINS must list the HTTPS frontend origin(s), e.g. https://<project>.vercel.app.")
    return problems


def _serializer():
    return URLSafeTimedSerializer(secret_key(), salt="bidtrust-auth")


def demo_user(email):
    return {"_id": "demo-admin", "id": "demo-admin", "firstName": "Demo", "lastName": "Admin", "fullName": "Demo Admin",
            "name": "Demo Admin", "email": email, "role": "admin", "employeeId": "DEMO001",
            "department": "Administration", "designation": "System Administrator", "phoneNumber": "",
            "shiftPattern": "day", "isActive": True,
            "permissions": ["read", "write", "admin", "data_ingestion", "user_management"],
            "managedDepartments": ["Administration", "Operations", "Management", "Technical"],
            "integrationAccess": {"email": True, "whatsapp": True, "iotFeeds": True, "regulatoryPortals": True},
            "emergencyContact": {"name": "", "relationship": "", "phone": ""},
            "lastLogin": datetime.now(timezone.utc).isoformat(), "createdAt": "2026-01-01T00:00:00+00:00",
            "updatedAt": "2026-01-01T00:00:00+00:00"}


# ------------------------------------------------------------------ rate limiting

class SlidingWindow:
    """Thread-safe per-key event counter over a sliding time window."""

    def __init__(self):
        self._events = {}
        self._lock = threading.Lock()

    def hit(self, key, limit, window_s, record=True):
        """True if another event for `key` is allowed; records it when `record`."""
        now = time.monotonic()
        with self._lock:
            events = self._events.setdefault(key, deque())
            while events and events[0] <= now - window_s:
                events.popleft()
            if len(events) >= limit:
                return False
            if record:
                events.append(now)
            if len(self._events) > 50_000:  # bound memory under address churn
                for stale in [name for name, rows in self._events.items() if not rows][:25_000]:
                    self._events.pop(stale, None)
            return True

    def add(self, key, window_s):
        now = time.monotonic()
        with self._lock:
            self._events.setdefault(key, deque()).append(now)

    def clear(self, key):
        with self._lock:
            self._events.pop(key, None)


_requests = SlidingWindow()
_failures = SlidingWindow()


def client_ip():
    """Client address for rate limits and inference quotas.

    CLIENT_IP_SOURCE: `remote` (socket address; default outside production), `xff-first` (first X-Forwarded-For entry;
    default in production - Render and Google front ends put the original client first and overwrite it), or
    `xff-last` (the address the nearest proxy saw)."""
    source = (os.getenv("CLIENT_IP_SOURCE") or ("xff-first" if production() else "remote")).strip().lower()
    forwarded = [part.strip() for part in request.headers.get("X-Forwarded-For", "").split(",") if part.strip()]
    if forwarded and source == "xff-first":
        return forwarded[0][:64]
    if forwarded and source == "xff-last":
        return forwarded[-1][:64]
    return request.remote_addr or "unknown"


def request_limit():
    configured = os.getenv("API_RATE_LIMIT_PER_MINUTE")
    if configured:
        return int(configured)
    return 300 if production() else 0


def login_limit():
    return int(os.getenv("LOGIN_MAX_FAILURES", "10")), float(os.getenv("LOGIN_WINDOW_MINUTES", "15")) * 60


# ------------------------------------------------------------------ tokens

def issue_token(email):
    sid = uuid4().hex
    return _serializer().dumps({"sub": email, "sid": sid, "role": "admin"}), sid


def _revoked(sid):
    try:
        return get_db().auth_revoked.find_one({"_id": sid}, {"_id": 1}) is not None
    except Exception:  # noqa: BLE001 - an unreachable database must not turn into a 500 on every request
        return False


def verify_token(token):
    """Return the token claims or None."""
    if not token or not secret_key():
        return None
    try:
        claims = _serializer().loads(token, max_age=int(token_hours() * 3600))
    except (SignatureExpired, BadSignature):
        return None
    if not isinstance(claims, dict) or claims.get("sub") != demo_email() or _revoked(claims.get("sid")):
        return None
    return claims


def presented_token():
    header = request.headers.get("Authorization", "")
    if header[:7].lower() == "bearer ":
        return header[7:].strip()
    if request.method == "GET":
        return request.args.get("access_token", "").strip()
    return ""


def is_public(path):
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)


def enforce():
    """before_request hook: rate limit, then authentication for protected routes."""
    if request.method == "OPTIONS":
        return None  # CORS preflight carries no credentials
    path = request.path
    if path in ("/healthz", "/readyz", "/"):
        return None
    limit = request_limit()
    if limit and not _requests.hit(f"req:{client_ip()}", limit, 60):
        return jsonify(error="Too many requests from this client. Wait a minute and try again."), 429
    if is_public(path) or not required():
        return None
    claims = verify_token(presented_token())
    if claims is None:
        return jsonify(error="Sign in required.", code="auth_required"), 401
    g.auth = claims
    return None


# ------------------------------------------------------------------ routes

@auth_bp.post("/login")
def login():
    data = request.get_json(silent=True) or {}
    email, password = data.get("email"), data.get("password")
    if not isinstance(email, str) or not isinstance(password, str) or len(email) > 254 or len(password) > 256:
        return jsonify(success=False, error="Enter an email address and password."), 400
    max_failures, window = login_limit()
    key = f"login:{client_ip()}"
    if not _failures.hit(key, max_failures, window, record=False):
        return jsonify(success=False, error="Too many failed sign-in attempts. Try again later."), 429
    expected = demo_password()
    valid = bool(expected) and bool(secret_key())
    valid = hmac.compare_digest(email.strip().lower().encode(), demo_email().encode()) and valid
    valid = hmac.compare_digest(password.encode(), expected.encode()) and valid
    if not valid:
        _failures.add(key, window)
        return jsonify(success=False, error="Invalid email or password."), 401
    _failures.clear(key)
    token, _ = issue_token(demo_email())
    return jsonify(success=True, data={"authToken": token, "user": demo_user(demo_email()),
                                       "expiresInSeconds": int(token_hours() * 3600)})


@auth_bp.get("/me")
def me():
    claims = getattr(g, "auth", None) or verify_token(presented_token())
    if claims is None and not required():
        # Sign-in is not enforced (local development): a token from before a restart stays usable.
        claims = {"sub": demo_email()}
    if claims is None:
        return jsonify(success=False, error="Sign in required.", code="auth_required"), 401
    return jsonify(success=True, data=demo_user(claims["sub"]))


@auth_bp.post("/logout")
def logout():
    claims = getattr(g, "auth", None) or verify_token(presented_token())
    if claims and claims.get("sid"):
        try:
            db = get_db()
            db.auth_revoked.update_one({"_id": claims["sid"]}, {"$set": {
                "expires_at": datetime.now(timezone.utc) + timedelta(hours=token_hours())}}, upsert=True)
        except Exception:  # noqa: BLE001 - the browser discards its token either way
            pass
    return jsonify(success=True)


def remote_allowed(loopback):
    """Paid voice routes from non-loopback clients: allowed for authenticated deployments or with VAPI_ALLOW_REMOTE."""
    return (request.remote_addr in loopback or os.getenv("VAPI_ALLOW_REMOTE", "").lower() == "true"
            or (required() and getattr(g, "auth", None) is not None))


def init_app(app):
    app.register_blueprint(auth_bp)
    app.before_request(enforce)
