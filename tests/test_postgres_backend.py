"""Optional PostgreSQL integration tests.

These tests only run when DATABASE_URL points at a real PostgreSQL/Supabase
database. They verify schema creation, atomic numbering, idempotency, admin
actions, and that secrets are not exposed on public endpoints.

Example:

    $env:DATABASE_URL = "postgresql://..."
    python -m unittest tests.test_postgres_backend -v
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
if DATABASE_URL.lower().startswith(("postgres://", "postgresql://")):
    os.environ["SECRET_KEY"] = "postgres-test-secret-key-not-for-production"
    os.environ["ADMIN_PIN"] = "9876"
    os.environ["APP_BASE_URL"] = "https://queue.example.test"
    os.environ["COOKIE_SECURE"] = "0"
    os.environ["SERVICE_NAME"] = "Postgres Test Service"
    os.environ["QUEUE_SLUG"] = "main"
    import app as app_module  # noqa: E402
    import queue_logic as ql  # noqa: E402


@unittest.skipUnless(
    DATABASE_URL.lower().startswith(("postgres://", "postgresql://")),
    "DATABASE_URL is not configured for PostgreSQL",
)
class PostgresBackendTestCase(unittest.TestCase):
    def setUp(self) -> None:
        ql.init_db()
        ql.admin_reset(False, "Postgres Test Service")
        app_module._rate_hits.clear()
        self.client = app_module.app.test_client()

    def login(self) -> str:
        response = self.client.post("/api/admin/login", json={"pin": "9876"})
        self.assertEqual(response.status_code, 200)
        return response.get_json()["csrf"]

    def test_full_flow_on_postgres(self) -> None:
        first = self.client.post("/api/public/join", json={"name": "Alex"})
        second = self.client.post(
            "/api/public/join",
            json={"name": "Maria"},
            headers={"Idempotency-Key": "pg-retry-key"},
        )
        replay = self.client.post(
            "/api/public/join",
            json={"name": "Maria"},
            headers={"Idempotency-Key": "pg-retry-key"},
        )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(first.get_json()["ticket"], "Q-101")
        self.assertEqual(second.get_json()["ticket"], replay.get_json()["ticket"])
        self.assertNotEqual(second.get_json()["token"], replay.get_json()["token"])

        status = self.client.get("/api/public/status")
        self.assertEqual(status.status_code, 200)
        self.assertNotIn("Alex", status.get_data(as_text=True))

        csrf = self.login()
        state = self.client.get("/api/admin/state").get_json()["state"]
        self.assertEqual(len(state["queue"]), 2)

        action = self.client.post(
            "/api/admin/action/next",
            json={},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(action.status_code, 200)
        state = action.get_json()["state"]
        self.assertEqual(state["queue"][0]["status"], "served")
        self.assertEqual(state["queue"][1]["status"], "serving")

        ticket = self.client.get(
            f"/api/public/ticket/{first.get_json()['id']}",
            headers={"X-Ticket-Token": first.get_json()["token"]},
        )
        self.assertEqual(ticket.status_code, 200)
        self.assertEqual(ticket.get_json()["ticket"]["name"], "Alex")


if __name__ == "__main__":
    unittest.main()
