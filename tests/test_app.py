"""
Backend tests for Smart Queue.

Run from the project folder:

    python -m unittest discover -s tests -v

The tests use a temporary SQLite database and never touch instance/queue.db.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

_TMP = tempfile.TemporaryDirectory()
os.environ["DATABASE_PATH"] = str(Path(_TMP.name) / "test-queue.db")
os.environ["SECRET_KEY"] = "unit-test-secret-key-not-for-production"
os.environ["ADMIN_PIN"] = "9876"
os.environ["APP_BASE_URL"] = "https://queue.example.test"
os.environ["COOKIE_SECURE"] = "0"
os.environ["SERVICE_NAME"] = "Test Service"
os.environ["QUEUE_SLUG"] = "main"

import app as app_module  # noqa: E402
import queue_logic as ql  # noqa: E402

PIN = "9876"


class SmartQueueTestCase(unittest.TestCase):
    def setUp(self) -> None:
        ql.init_db()
        ql.admin_reset(False, "Test Service")
        app_module._rate_hits.clear()
        self.client = app_module.app.test_client()

    # -- helpers ---------------------------------------------------------

    def join(self, name="Alex", party=1, phone="", notes="", key=None):
        headers = {}
        if key:
            headers["Idempotency-Key"] = key
        return self.client.post(
            "/api/public/join",
            json={
                "name": name,
                "partySize": party,
                "phone": phone,
                "notes": notes,
            },
            headers=headers,
        )

    def login(self):
        response = self.client.post("/api/admin/login", json={"pin": PIN})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.get_json()["csrf"]

    def admin_state(self):
        if not self.client.get("/api/admin/session").get_json().get("authenticated"):
            self.login()
        response = self.client.get("/api/admin/state")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.get_json()["state"]

    def action(self, name, ticket_id=""):
        csrf = self.login()
        response = self.client.post(
            f"/api/admin/action/{name}",
            json={"id": ticket_id},
            headers={"X-CSRF-Token": csrf},
        )
        return response

    # -- queue basics ----------------------------------------------------

    def test_tickets_start_at_101_and_share_one_queue(self):
        first = self.join(name="Alex")
        second = self.join(name="Maria")

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)

        first_data = first.get_json()
        second_data = second.get_json()

        self.assertEqual(first_data["ticket"], "Q-101")
        self.assertEqual(second_data["ticket"], "Q-102")
        self.assertEqual(first_data["serviceName"], "Test Service")

        # Original store.js behaviour: the first ever ticket is called
        # immediately when nobody is serving.
        self.assertEqual(first_data["status"], "serving")
        self.assertEqual(second_data["status"], "waiting")

        public = self.client.get("/api/public/status").get_json()
        self.assertEqual(public["nowServing"]["ticket"], "Q-101")
        self.assertEqual(public["waitingCount"], 1)

    def test_idempotency_key_prevents_duplicate_ticket(self):
        first = self.join(name="Alex", key="retry-key-001")
        replay = self.join(name="Alex", key="retry-key-001")

        self.assertEqual(first.status_code, 201)
        self.assertEqual(replay.status_code, 200)

        first_data = first.get_json()
        replay_data = replay.get_json()

        self.assertEqual(first_data["id"], replay_data["id"])
        self.assertEqual(first_data["ticket"], replay_data["ticket"])
        self.assertNotEqual(first_data["token"], replay_data["token"])

        state = self.admin_state()
        self.assertEqual(len(state["queue"]), 1)

        # The rotated token must work.
        token_check = self.client.get(
            f"/api/public/ticket/{first_data['id']}",
            headers={"X-Ticket-Token": replay_data["token"]},
        )
        self.assertEqual(token_check.status_code, 200)

    def test_validation_rejects_bad_input(self):
        short_name = self.join(name="A")
        self.assertEqual(short_name.status_code, 400)
        self.assertEqual(short_name.get_json()["code"], "invalid_name")

        empty_name = self.join(name="   ")
        self.assertEqual(empty_name.status_code, 400)

        bad_party = self.join(name="Alex", party=0)
        self.assertEqual(bad_party.status_code, 400)
        self.assertEqual(bad_party.get_json()["code"], "invalid_party_size")

        huge_party = self.join(name="Alex", party=99)
        self.assertEqual(huge_party.status_code, 400)

    def test_input_is_sanitised(self):
        response = self.join(
            name="  Alex\u0000\nTan  ",
            phone="+1 (555) 010-9999 ext 7",
            notes="wheelchair\r\naccess",
        )
        self.assertEqual(response.status_code, 201)

        state = self.admin_state()
        entry = state["queue"][0]
        self.assertEqual(entry["name"], "Alex Tan")
        self.assertEqual(entry["phone"], "+1 (555) 010-9999 7")
        self.assertEqual(entry["notes"], "wheelchair access")

    def test_public_status_never_exposes_names_or_phone(self):
        self.join(name="Private Person", phone="+1 555 000 1111")
        response = self.client.get("/api/public/status")
        body = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Private Person", body)

        data = response.get_json()
        for item in data["nextTickets"]:
            self.assertEqual(set(item.keys()), {"ticket", "joinedAt"})
        for key in ("name", "phone", "notes"):
            self.assertNotIn(key, data)

    def test_ticket_requires_the_secret_token(self):
        joined = self.join(name="Alex").get_json()
        ticket_id = joined["id"]
        token = joined["token"]

        with_token = self.client.get(
            f"/api/public/ticket/{ticket_id}",
            headers={"X-Ticket-Token": token},
        )
        self.assertEqual(with_token.status_code, 200)
        self.assertEqual(with_token.get_json()["ticket"]["name"], "Alex")

        without_token = self.client.get(f"/api/public/ticket/{ticket_id}")
        self.assertEqual(without_token.status_code, 404)

        wrong_token = self.client.get(
            f"/api/public/ticket/{ticket_id}",
            headers={"X-Ticket-Token": "not-the-token"},
        )
        self.assertEqual(wrong_token.status_code, 404)

    def test_leave_queue_removes_ticket(self):
        joined = self.join(name="Alex").get_json()
        response = self.client.post(
            f"/api/public/ticket/{joined['id']}/leave",
            headers={"X-Ticket-Token": joined["token"]},
        )
        self.assertEqual(response.status_code, 200)

        after = self.client.get(
            f"/api/public/ticket/{joined['id']}",
            headers={"X-Ticket-Token": joined["token"]},
        )
        self.assertEqual(after.status_code, 404)
        self.assertEqual(
            self.client.get("/api/public/status").get_json()["waitingCount"], 0
        )

    # -- admin auth ------------------------------------------------------

    def test_admin_requires_login_and_csrf(self):
        unauthenticated = self.client.get("/api/admin/state")
        self.assertEqual(unauthenticated.status_code, 401)

        wrong_pin = self.client.post("/api/admin/login", json={"pin": "0000"})
        self.assertEqual(wrong_pin.status_code, 401)

        csrf = self.login()

        no_csrf = self.client.post("/api/admin/action/next", json={})
        self.assertEqual(no_csrf.status_code, 403)

        with_csrf = self.client.post(
            "/api/admin/action/next",
            json={},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(with_csrf.status_code, 200)

    def test_logout_clears_the_session(self):
        csrf = self.login()
        response = self.client.post(
            "/api/admin/logout", headers={"X-CSRF-Token": csrf}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/api/admin/state").status_code, 401)

    def test_default_pin_is_blocked_on_a_public_url(self):
        original = app_module.ADMIN_PIN
        app_module.ADMIN_PIN = "1234"
        try:
            response = self.client.post("/api/admin/login", json={"pin": "1234"})
        finally:
            app_module.ADMIN_PIN = original
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["code"], "default_pin")

    # -- queue controls --------------------------------------------------

    def test_call_next_serve_skip_and_recall(self):
        self.join(name="Alex")
        self.join(name="Maria")
        self.join(name="Sam")

        state = self.action("next").get_json()["state"]
        self.assertEqual(
            [q["status"] for q in state["queue"]],
            ["served", "serving", "waiting"],
        )

        maria = next(q for q in state["queue"] if q["name"] == "Maria")
        state = self.action("serve", maria["id"]).get_json()["state"]
        sam = next(q for q in state["queue"] if q["name"] == "Sam")
        self.assertEqual(sam["status"], "serving")

        state = self.action("skip", sam["id"]).get_json()["state"]
        sam = next(q for q in state["queue"] if q["name"] == "Sam")
        self.assertEqual(sam["status"], "skipped")

        state = self.action("recall", sam["id"]).get_json()["state"]
        sam = next(q for q in state["queue"] if q["name"] == "Sam")
        self.assertEqual(sam["status"], "serving")

        state = self.action("remove", sam["id"]).get_json()["state"]
        self.assertFalse(any(q["name"] == "Sam" for q in state["queue"]))

    def test_feedback_is_stored_for_served_ticket(self):
        joined = self.join(name="Alex").get_json()
        token = joined["token"]
        ticket_id = joined["id"]

        state = self.action("serve", ticket_id).get_json()["state"]
        entry = next(q for q in state["queue"] if q["id"] == ticket_id)
        self.assertEqual(entry["status"], "served")

        feedback = self.client.post(
            f"/api/public/ticket/{ticket_id}/feedback",
            headers={"X-Ticket-Token": token},
            json={"rating": "good", "comment": "Fast and friendly"},
        )
        self.assertEqual(feedback.status_code, 200)

        ticket = self.client.get(
            f"/api/public/ticket/{ticket_id}",
            headers={"X-Ticket-Token": token},
        ).get_json()
        self.assertEqual(ticket["feedback"]["rating"], "good")
        self.assertEqual(ticket["feedback"]["comment"], "Fast and friendly")

    def test_queue_full_returns_503(self):
        original = app_module.MAX_QUEUE_SIZE
        app_module.MAX_QUEUE_SIZE = 2
        try:
            self.assertEqual(self.join(name="Alex").status_code, 201)
            self.assertEqual(self.join(name="Maria").status_code, 201)
            full = self.join(name="Sam")
            self.assertEqual(full.status_code, 503)
            self.assertEqual(full.get_json()["code"], "queue_full")
        finally:
            app_module.MAX_QUEUE_SIZE = original

    # -- rate limiting ---------------------------------------------------

    def test_join_rate_limit(self):
        original = app_module._RATE_LIMITS["join"]
        app_module._RATE_LIMITS["join"] = (3, 60)
        try:
            statuses = [self.join(name=f"Guest {i}").status_code for i in range(4)]
        finally:
            app_module._RATE_LIMITS["join"] = original
        self.assertEqual(statuses[:3], [201] * 3)
        self.assertEqual(statuses[3], 429)

    # -- QR / static / headers ------------------------------------------

    def test_qr_codes_are_generated_by_the_server(self):
        svg = self.client.get("/api/public/qr.svg")
        self.assertEqual(svg.status_code, 200)
        self.assertIn("image/svg+xml", svg.content_type)
        self.assertIn(b"<svg", svg.data)

        png = self.client.get("/api/public/qr.png?download=1")
        self.assertEqual(png.status_code, 200)
        self.assertEqual(png.content_type, "image/png")
        self.assertTrue(png.data.startswith(b"\x89PNG"))
        self.assertIn("attachment", png.headers["Content-Disposition"])

        status = self.client.get("/api/public/status").get_json()
        self.assertEqual(status["joinUrl"], "https://queue.example.test/join?q=main")

    def test_pages_and_assets_are_served_but_private_files_are_not(self):
        for path in ("/", "/join", "/ticket", "/staff", "/display", "/join.html"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)

        self.assertEqual(self.client.get("/js/store.js").status_code, 200)
        self.assertEqual(self.client.get("/css/styles.css").status_code, 200)
        self.assertEqual(self.client.get("/queue_logic.py").status_code, 404)
        self.assertEqual(self.client.get("/.env").status_code, 404)
        self.assertEqual(self.client.get("/app.py").status_code, 404)

    def test_security_headers(self):
        response = self.client.get("/join")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])

        api = self.client.get("/api/public/status")
        self.assertEqual(api.headers["Cache-Control"], "no-store")


class ConcurrencyTestCase(unittest.TestCase):
    def setUp(self) -> None:
        ql.init_db()
        ql.admin_reset(False, "Test Service")

    def test_parallel_joins_get_unique_tickets(self):
        results: list[str] = []
        errors: list[BaseException] = []
        lock = threading.Lock()

        def worker(index: int) -> None:
            try:
                result = ql.join_customer(
                    name=f"Guest {index}",
                    party_size=1,
                    phone="",
                    notes="",
                    idempotency_key=f"concurrent-{index}",
                    max_queue_size=200,
                    service_name="Test Service",
                    queue_slug="main",
                    base_url="https://queue.example.test",
                )
                with lock:
                    results.append(result["ticket"])
            except BaseException as exc:  # noqa: BLE001 - collected for assertion
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        self.assertFalse(errors, errors)
        self.assertEqual(len(results), 20)
        self.assertEqual(len(set(results)), 20)
        numbers = sorted(int(ticket.split("-")[1]) for ticket in results)
        self.assertEqual(numbers, list(range(101, 121)))

        conn = ql.connect()
        try:
            count = conn.execute("SELECT COUNT(*) AS c FROM queue").fetchone()["c"]
        finally:
            conn.close()
        self.assertEqual(count, 20)


if __name__ == "__main__":
    unittest.main()
