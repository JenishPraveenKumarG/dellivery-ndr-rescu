import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from app.db import repo
from app.db.schema import open_database
from app.main import create_app
from app.worker.reminders import check_reminders


class VoiceReminderTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "voice.sqlite"
        app = create_app({"ENABLE_OPS_API": "1", "TMS_API_KEY": "key", "OPS_ADMIN_PASSWORD": "password"},
                         db_path=self.path)
        self.client = TestClient(app)
        self.tenant = app.state.ops_tenant
        with closing(open_database(self.path)) as db:
            event = dict(awb="sample", ndr_id="test", reason_code="CUSTOMER_NOT_REACHABLE")
            repo.save_ndrs(db, self.tenant, {"data": [event]})
            token = repo.start_conversation(db, self.tenant, "test", "Which day works?")
            self.url = f"/api/ops/scenarios/{token}/call"
        self.client.post("/api/ops/login", json={"username": "admin", "password": "password"}).raise_for_status()

    def call(self, event, call_id="a" * 32):
        return self.client.post(self.url, json={"event": event, "call_id": call_id}).status_code

    def age(self):
        with closing(open_database(self.path)) as db, db:
            db.execute("UPDATE chat_messages SET created_at=datetime('now','-16 seconds')")
            db.execute("UPDATE conversation_history SET created_at=datetime('now','-16 seconds')")

    def test_delay_retry_and_no_second_reminder(self):
        self.assertEqual(TestClient(self.client.app).post(self.url, json={"event": "ringing", "call_id": "a"*32}).status_code, 401)
        self.assertEqual(self.call("ringing"), 409)
        self.age()
        self.assertEqual(self.call("ringing"), 200)
        self.assertEqual(self.call("ringing"), 200)
        self.assertEqual(self.call("ringing", "b"*32), 409)
        self.assertEqual(self.call("answered"), 200)
        self.assertEqual(self.call("ended"), 200)
        self.assertEqual(self.call("answered"), 409)
        check_reminders(self.path, self.tenant, 0, 0)
        with closing(open_database(self.path)) as db:
            self.assertIsNone(repo.read_message(db, 1, "reminder"))
            self.assertEqual(repo.read_message(db, 1, "ops_handoff"), "no_reply")
            self.assertEqual(db.execute("SELECT count(*) FROM demo_timeline WHERE event LIKE 'voice_%'").fetchone()[0], 3)

    def test_unresolved_reply_then_reminder_then_call_then_staff(self):
        with closing(open_database(self.path)) as db, db:
            repo.seed_history(db, 1)
            repo.append_history(db, 1, "customer", "not sure")
            repo.append_history(db, 1, "assistant", "Which day works?")
        case = "/api/ops/cases/1"
        self.assertEqual(self.client.get(case).json()["state"], "open")
        self.age()
        self.assertEqual(self.client.get(case).json()["state"], "call_due")
        self.assertEqual(self.client.get(case + "/chat").json()["conversation_id"], self.url.split("/")[-2])
        check_reminders(self.path, self.tenant, 15, 15)
        self.assertEqual(self.call("ringing"), 409)
        self.age()
        check_reminders(self.path, self.tenant, 15, 15)
        self.assertEqual(self.client.get(case).json()["state"], "call_due")
        history = self.client.get(case + "/chat").json()["messages"]
        self.assertTrue(history[-1]["reminder"])
        self.assertEqual(history[-2]["role"], "assistant")
        self.assertNotIn("reminder", history[-2])
        self.assertEqual(history[-3]["role"], "customer")
        self.assertEqual(self.call("ringing"), 200)
        check_reminders(self.path, self.tenant, 0, 0)
        self.assertEqual(self.client.get(case).json()["state"], "calling")
        self.assertEqual(self.call("missed"), 200)
        self.assertEqual(self.call("missed"), 200)
        detail = self.client.get(case).json()
        self.assertEqual(detail["state"], "needs_staff")
        self.assertEqual(detail["call_phase"], "missed")
        self.assertEqual(sum(e["event"] == "ops_handoff" for e in detail["timeline"]), 1)

    def test_declined_call_routes_to_staff(self):
        self.age()
        self.assertEqual(self.call("ringing"), 200)
        self.assertEqual(self.call("declined"), 200)
        self.assertEqual(self.client.get("/api/ops/cases/1").json()["state"], "needs_staff")

    def test_call_end_respects_pending(self):
        self.check_protected_case("pending")

    def test_call_end_respects_verified(self):
        self.check_protected_case("verified")

    def test_call_end_respects_opt_out(self):
        self.check_protected_case("opt_out")

    def check_protected_case(self, state):
        self.age()
        self.assertEqual(self.call("ringing"), 200)
        self.assertEqual(self.call("answered"), 200)
        with closing(open_database(self.path)) as db, db:
            if state == "opt_out":
                repo.save_message(db, 1, "customer_stop", "STOP")
            else:
                db.execute("INSERT INTO booking_jobs (conversation_id, request_body, idempotency_key, state) VALUES (1, '{}', 'test', ?)", (state,))
        self.assertEqual(self.call("ended"), 200)
        check_reminders(self.path, self.tenant, 0, 0)
        with closing(open_database(self.path)) as db:
            self.assertIsNone(repo.read_message(db, 1, "ops_handoff"))

    def test_takeover_during_ring(self):
        self.age()
        self.assertEqual(self.call("ringing"), 200)
        with closing(open_database(self.path)) as db, db:
            repo.save_message(db, 1, "ops_takeover", "staff")
        self.assertEqual(self.call("answered"), 409)

    def test_recent_customer_turn_stops_call(self):
        self.age()
        with closing(open_database(self.path)) as db, db:
            repo.seed_history(db, 1)
            repo.append_history(db, 1, "customer", "hello")
        self.assertEqual(self.call("ringing"), 409)
