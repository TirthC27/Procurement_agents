"""Connectivity checks for a deployed BidTrust backend. Starts no paid inference.

Usage (PowerShell or bash):
  python scripts/check_deployment.py --backend https://<service>.onrender.com --origin https://<project>.vercel.app \
      --email admin@demo.com --password-env DEMO_LOGIN_PASSWORD [--frontend https://<project>.vercel.app]

The password is read from the named environment variable so it does not appear in shell history.
Checks: liveness and readiness (database), CORS preflight for the frontend origin, sign-in, rejection without a token,
the main API route groups (tenders, submissions, vendors, operations, voice, demo, files), the secure WebSocket upgrade
of the live-voice stream, and (with --frontend) SPA routing and security headers on the static host.
Needs `requests` and `websockets` (both in backend/requirements.txt).
"""
import argparse
import asyncio
import json
import os
import sys

import requests

RESULTS = []


def check(name, passed, detail=""):
    RESULTS.append(passed)
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
    return passed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", required=True)
    parser.add_argument("--origin", required=True, help="Frontend origin that APP_ORIGINS allows")
    parser.add_argument("--email", default="admin@demo.com")
    parser.add_argument("--password-env", default="DEMO_LOGIN_PASSWORD")
    parser.add_argument("--frontend", help="Frontend URL to check SPA routing and headers")
    parser.add_argument("--timeout", type=float, default=90, help="Seconds; free Render instances need ~1 min to wake")
    args = parser.parse_args()
    base, origin = args.backend.rstrip("/"), args.origin.rstrip("/")
    session = requests.Session()
    session.headers["Origin"] = origin

    response = session.get(f"{base}/healthz", timeout=args.timeout)
    check("Liveness /healthz", response.status_code == 200, str(response.status_code))
    response = session.get(f"{base}/readyz", timeout=args.timeout)
    body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
    check("Readiness /readyz (database)", response.status_code == 200 and body.get("database") == "ok",
          json.dumps({key: body.get(key) for key in ("database", "initialization", "auth_required", "environment")}))
    check("Agent supervisor running", bool((body.get("supervisor") or {}).get("running")), json.dumps(body.get("supervisor")))
    if base.startswith("https://"):
        check("HSTS header", "strict-transport-security" in {key.lower() for key in response.headers})

    preflight = session.options(f"{base}/tenders", headers={
        "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"})
    allowed = preflight.headers.get("Access-Control-Allow-Origin")
    check("CORS preflight allows the frontend origin", allowed == origin and "authorization" in
          preflight.headers.get("Access-Control-Allow-Headers", "").lower(), f"allow-origin={allowed}")
    other = session.options(f"{base}/tenders", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    check("CORS refuses other origins", other.headers.get("Access-Control-Allow-Origin") is None)

    response = session.get(f"{base}/tenders")
    check("Protected route without token returns 401", response.status_code == 401, str(response.status_code))
    password = os.getenv(args.password_env, "")
    response = session.post(f"{base}/api/auth/login", json={"email": args.email, "password": "wrong-password"})
    check("Wrong password rejected", response.status_code == 401, str(response.status_code))
    if not password:
        check("Sign-in", False, f"set {args.password_env} to the demo password")
        return finish()
    response = session.post(f"{base}/api/auth/login", json={"email": args.email, "password": password})
    token = ((response.json() or {}).get("data") or {}).get("authToken") if response.ok else None
    if not check("Sign-in returns a token", bool(token), str(response.status_code)):
        return finish()
    session.headers["Authorization"] = f"Bearer {token}"
    check("Token accepted by /api/auth/me", session.get(f"{base}/api/auth/me").status_code == 200)

    routes = [("GET", "/tenders", 200), ("GET", "/portal/tenders", 200), ("GET", "/vendors", 200),
              ("GET", "/vendors/SUP-01", 200), ("GET", "/operations/status", 200), ("GET", "/operations/purchase-orders", 200),
              ("GET", "/demo-api/scenarios", 200), ("GET", "/voice-api/config", 200),
              ("GET", "/voice-api/negotiations/voice-config", 200), ("GET", "/submissions/does-not-exist", 404),
              ("GET", "/tenders/does-not-exist", 404), ("GET", "/static/tender/none/none/missing.pdf", 404),
              ("GET", "/demo-api/assets/deccan.pdf", 200)]
    tenders = []
    for method, path, expected in routes:
        response = session.request(method, f"{base}{path}")
        is_json = "json" in response.headers.get("content-type", "") or path.endswith(".pdf")
        check(f"{method} {path}", response.status_code == expected and (is_json or expected == 404),
              f"{response.status_code} {response.headers.get('content-type', '')}")
        if path == "/tenders" and response.ok:
            tenders = response.json()
    if tenders:
        tender_id = tenders[0]["tender_id"]
        for path in (f"/tenders/{tender_id}", f"/tenders/{tender_id}/submissions", f"/tenders/{tender_id}/activity",
                     f"/tenders/{tender_id}/submissions-kanban?meta=1", f"/tenders/{tender_id}/intelligence"):
            response = session.get(f"{base}{path}")
            check(f"GET {path}", response.status_code == 200, str(response.status_code))
    check("Synthetic demo tender present", any(row.get("tender_id") == "TND-2026-001" for row in tenders),
          f"{len(tenders)} tender(s)")

    asyncio.run(websocket_check(base, origin, token))

    if args.frontend:
        front = args.frontend.rstrip("/")
        for path in ("/", "/login", "/vendors", "/tender-manager/TND-2026-001"):
            response = requests.get(f"{front}{path}", timeout=30)
            check(f"Frontend {path} serves the app", response.status_code == 200 and "<div id=\"root\"" in response.text,
                  str(response.status_code))
        headers = {key.lower(): value for key, value in requests.get(front, timeout=30).headers.items()}
        check("Frontend allows the microphone for its own origin", "microphone=(self)" in headers.get("permissions-policy", ""))
        check("Frontend served over HTTPS", front.startswith("https://"))
    session.post(f"{base}/api/auth/logout")
    check("Token revoked after sign-out", session.get(f"{base}/api/auth/me").status_code == 401)
    return finish()


async def websocket_check(base, origin, token):
    import websockets

    url = base.replace("https://", "wss://").replace("http://", "ws://")
    url += f"/voice-api/negotiations/connectivity-check/stream?access_token={token}"
    try:
        async with websockets.connect(url, origin=origin, open_timeout=30) as socket:
            message = json.loads(await asyncio.wait_for(socket.recv(), 30))
        # Without a session the server answers with a fatal error over the open socket: the upgrade went through.
        check("WebSocket upgrade " + ("(wss)" if url.startswith("wss") else "(ws)"), message.get("type") == "error",
              message.get("message", "")[:90])
    except Exception as error:  # noqa: BLE001
        check("WebSocket upgrade", False, f"{type(error).__name__}: {error}")
    try:
        async with websockets.connect(url.split("?")[0], origin=origin, open_timeout=30) as socket:
            await socket.recv()
        check("WebSocket without token is refused", False)
    except Exception as error:  # noqa: BLE001
        check("WebSocket without token is refused", "401" in str(error), type(error).__name__)


def finish():
    failed = RESULTS.count(False)
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} checks passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
