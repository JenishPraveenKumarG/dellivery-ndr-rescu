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

    def test_chat_reminder_wins(self):
        self.age()
        check_reminders(self.path, self.tenant, 0, 900)
        self.assertEqual(self.call("ringing"), 409)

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
