import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.agent import brand_config
from app.db.schema import open_database
from app.main import create_app
from app.tms.client import TmsClient, TmsError
from app.worker.ndr_sync import process_sync_page
from app.worker.outreach import process_outreach


class OutreachTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "outreach.sqlite"
        self.config = dict(ENABLE_OPS_API="1", TMS_API_KEY="test", OPS_ADMIN_PASSWORD="local",
                           TMS_BASE_URL="https://invalid.example", NDR_WEBHOOK_SECRET="x" * 32)
        app = create_app(self.config, db_path=path)
        self.agent = app.state.agent
        self.api = TestClient(app)
        self.tms = TmsClient(self.agent.base_url, "test", path)
        self.path = "/api/webhooks/ndr"
        self.headers = {"Authorization": "Bearer " + self.config["NDR_WEBHOOK_SECRET"]}
        self.event = dict(ndr_id="report", awb="shipment", reason_code="ADDRESS_ISSUE", status="open")
        self.shipment = dict(awb="shipment", status="NDR")

    def push(self):
        response = self.api.post(self.path, headers=self.headers, json={"event": "ndr.created", "data": self.event})
        self.assertEqual(response.status_code, 202)
        return response.json()["queued"]

    def run_job(self, **updates):
        with patch.object(self.tms, "iter_ndrs", return_value=[self.event]), patch.object(
            self.tms, "shipment", return_value={**self.shipment, **updates}
        ):
            return process_outreach(self.agent, self.tms)

    def count(self, table):
        with closing(open_database(self.agent.db_path)) as db:
            return db.execute("SELECT count(*) FROM " + table).fetchone()[0]

    def test_disabled_and_authenticated(self):
        disabled = TestClient(create_app({}))
        self.assertEqual(disabled.post(self.path).status_code, 404)
        self.assertEqual(self.api.post(self.path, json=self.event).status_code, 401)
        for body in ({}, {"event": "other", "data": self.event}, {"awb": "test"}):
            self.assertEqual(self.api.post(self.path, headers=self.headers, json=body).status_code, 422)
        self.assertEqual(self.count("outreach_jobs"), 0)

    def test_replay_and_rate_limit(self):
        self.assertTrue(self.push())
        self.assertFalse(self.push())
        with patch.object(self.tms, "iter_ndrs", side_effect=TmsError(429, 60)):
            self.assertTrue(process_outreach(self.agent, self.tms))
        self.assertFalse(self.run_job())
        with closing(open_database(self.agent.db_path)) as db, db:
            db.execute("UPDATE outreach_jobs SET retry_at=0")
        self.assertTrue(self.run_job())
        self.assertFalse(self.push())
        self.assertFalse(self.run_job())
        self.assertEqual(self.count("conversations"), 1)

    def test_poll_backstop_skips_backlog_and_deduplicates_push(self):
        old = dict(self.event, ndr_id="previous", awb="old")
        with patch.object(self.tms, "ndr_page", side_effect=[
            {"data": [old], "next_page": None}, {"data": [old, self.event], "next_page": None},
        ]):
            process_sync_page(self.tms, refresh_seconds=0, outreach=True)
            self.assertFalse(self.run_job())
            process_sync_page(self.tms, refresh_seconds=0, outreach=True)
        self.assertFalse(self.push())
        self.assertTrue(self.run_job())
        self.assertEqual(self.count("conversations"), 1)

    def test_opt_out(self):
        self.push()
        self.run_job(opted_out=True)
        self.assertEqual(self.count("conversations"), 0)

    def test_brand_policy(self):
        self.agent.brand_defaults = {"sample": brand_config.Policy(allowed_actions=("rto",))}
        self.event["brand"] = "Sample"
        self.push()
        self.run_job()
        with closing(open_database(self.agent.db_path)) as db:
            self.assertEqual(db.execute("SELECT text FROM chat_messages WHERE kind='ops_handoff'").fetchone()[0],
                             "brand_policy")
