"""Deployment behaviour: server-side sign-in gate and restart reconciliation (no database, no inference)."""
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import auth
from routes import demo
from server import app
from tests.test_agent import FakeDB


class AuthGateTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"AUTH_REQUIRED": "true", "DEMO_LOGIN_EMAIL": "admin@demo.com",
                                      "DEMO_LOGIN_PASSWORD": "a-test-password"})
        env.start()
        self.addCleanup(env.stop)
        revoked = patch("auth.get_db", return_value=MagicMock(**{"auth_revoked.find_one.return_value": None}))
        revoked.start()
        self.addCleanup(revoked.stop)
        auth._failures.clear("login:127.0.0.1")
        self.client = app.test_client()

    def login(self, password="a-test-password"):
        return self.client.post("/api/auth/login", json={"email": "Admin@Demo.com", "password": password})

    def test_protected_routes_need_a_valid_token(self):
        db = MagicMock()
        db.tenders.find.return_value = []
        with patch("routes.tenders.get_db", return_value=db):
            self.assertEqual(self.client.get("/tenders").status_code, 401)
            self.assertEqual(self.client.get("/tenders", headers={"Authorization": "Bearer forged"}).status_code, 401)
            self.assertEqual(self.login("wrong").status_code, 401)
            token = self.login().json["data"]["authToken"]
            self.assertEqual(self.client.get("/tenders", headers={"Authorization": f"Bearer {token}"}).status_code, 200)
            # Query tokens are for GET only (iframes, links, WebSocket upgrades), never for state changes.
            self.assertEqual(self.client.get(f"/tenders?access_token={token}").status_code, 200)
            self.assertEqual(self.client.post(f"/tenders?access_token={token}", json={"title": "x"}).status_code, 401)

    def test_public_paths_and_preflight_stay_open(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertEqual(self.client.get("/demo-api/assets/deccan.pdf").status_code, 200)
        self.assertNotEqual(self.client.options("/tenders").status_code, 401)

    def test_repeated_failed_sign_ins_are_rate_limited(self):
        with patch.dict(os.environ, {"LOGIN_MAX_FAILURES": "3"}):
            codes = [self.login("wrong").status_code for _ in range(4)]
        self.assertEqual(codes, [401, 401, 401, 429])

    def test_production_refuses_incomplete_configuration(self):
        with patch.dict(os.environ, {"BIDTRUST_ENV": "production", "AUTH_SECRET_KEY": "short", "DEMO_LOGIN_PASSWORD": "",
                                     "MONGODB_URI": "mongodb://127.0.0.1:27017", "APP_ORIGINS": "http://localhost:5173"}):
            self.assertEqual(len(auth.configuration_problems()), 4)


class RestartReconciliationTest(unittest.TestCase):
    def test_work_of_a_live_process_is_kept_and_a_dead_process_is_reconciled(self):
        db = FakeDB()
        now = datetime.now(timezone.utc).isoformat()
        db.worker_heartbeats.insert_one({"_id": "live-worker", "ts": datetime.now(timezone.utc).timestamp()})
        db.demo_runs.insert_one({"_id": "r-live", "state": "running", "worker_instance": "live-worker", "created_at": now})
        db.demo_runs.insert_one({"_id": "r-dead", "state": "running", "worker_instance": "dead-worker", "created_at": now})
        demo.reconcile_interrupted(db, resume=False)
        self.assertEqual(db.demo_runs.find_one({"_id": "r-live"})["state"], "running")
        self.assertEqual(db.demo_runs.find_one({"_id": "r-dead"})["state"], "failed")


if __name__ == "__main__":
    unittest.main()
