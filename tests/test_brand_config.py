import json
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.agent import brand_config, dialogue, returns
from app.db import repo
from app.db.schema import open_database
from app.main import create_app
from app.tms.client import TmsClient


class BrandTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite"
        app = create_app({"ENABLE_OPS_API": "1", "OPS_ADMIN_PASSWORD": "password",
                          "TMS_API_KEY": "key", "TMS_BASE_URL": "https://invalid.example"}, db_path=self.path)
        self.client = TestClient(app)
        self.agent = app.state.agent
        self.url = "/api/ops/brands"
        self.rule = dict(brand="boAt", tone="warm_casual", allowed_actions=["prepaid"], languages=["hi"])
        self.event = dict(brand=" BOAT ", reason_code=returns.REASON, ndr_id="sample", awb="sample")

    def login(self):
        self.client.post("/api/ops/login", json={"username": "admin", "password": "password"}).raise_for_status()

    def test_access_validation_and_scope(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.client.post(self.url, json=self.rule).status_code, 401)
        self.login()
        for field, bad in (("brand", " "), ("tone", "unknown"), ("languages", []), ("allowed_actions", ["invalid"])):
            self.assertEqual(self.client.post(self.url, json={**self.rule, field: bad}).status_code, 422)
        self.client.post(self.url, json=self.rule).raise_for_status()
        rows = self.client.get(self.url).json()
        self.assertEqual(len(rows), 10)
        self.assertIn(dict(self.rule, customized=True), rows)
        with closing(open_database(self.path)) as db:
            self.assertIsNone(brand_config.lookup(db, "other", "boat", {}))
            self.assertIsNone(brand_config.lookup(db, repo.tenant_hash("key"), "unknown", {}))
        self.assertEqual(brand_config.Policy().tone, "concise_professional")
        self.assertEqual(len(brand_config.Policy().allowed_actions), 4)
        self.assertEqual(len(brand_config.Policy().languages), 4)

    def test_handoff_and_stop(self):
        self.login()
        self.client.post(self.url, json=self.rule).raise_for_status()
        client = TmsClient(self.agent.base_url, "key", self.path)
        with patch.object(TmsClient, "request") as transport:
            token, replies = self.agent.open_ndr_conversation(client, self.event, {"status": "NDR"})
            self.assertEqual(replies, [brand_config.HANDOFF_TEXT["hi"]])
            self.assertEqual(self.agent.handle_message(token, "return parcel"), [])
            self.assertEqual(self.agent.handle_message(token, "yes"), [])
            transport.assert_not_called()
        with closing(open_database(self.path)) as db:
            self.assertEqual(repo.read_message(db, 1, "ops_handoff"), "brand_policy")
            self.assertIn("rto", db.execute("SELECT detail FROM demo_timeline WHERE event='ops_handoff'").fetchone()[0])
        with patch("app.agent.orchestrator.process_opt_out") as stop:
            self.assertTrue(self.agent.handle_message(token, "STOP", language="en"))
            stop.assert_called_once()

    def test_language_and_updated_policy(self):
        self.login()
        self.client.post(self.url, json=dict(self.rule, allowed_actions=["rto"])).raise_for_status()
        client = TmsClient(self.agent.base_url, "key", self.path)
        token, _ = self.agent.open_ndr_conversation(client, self.event, {"status": "NDR"})
        self.assertEqual(self.agent.handle_message(token, "return parcel", language="en"), [returns.PROMPTS["hi"]])
        self.client.post(self.url, json=self.rule).raise_for_status()
        self.assertEqual(self.agent.handle_message(token, "yes"), [brand_config.HANDOFF_TEXT["hi"]])

    def test_tone_and_safety(self):
        model = Mock()
        def generate(context, instructions, schema, parse, usage):
            self.assertEqual(json.loads(context)["tone"], "warm_casual")
            return parse(json.dumps({"reply": "Can I offer a discount?"}))
        model.structured.side_effect = generate
        trusted = "Which day works?"
        turn = dialogue.Turn("other", "en", None, "tomorrow")
        self.assertEqual(dialogue.draft_reply(model, turn, trusted, "CUSTOMER_NOT_REACHABLE", "open",
                                              None, tone="warm_casual"), trusted)
        model.structured.assert_called_once()
