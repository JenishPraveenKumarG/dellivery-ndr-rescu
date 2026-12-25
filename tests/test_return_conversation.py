import io
import json
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from app.agent import returns
from app.db.schema import open_database
from app.main import create_app


class ReturnConversationTest(unittest.TestCase):
    def test_return_requires_explicit_confirmation_and_writes_once(self):
        self.exercise_return(already_returning=False)

    def test_existing_return_is_verified_without_sending_another_write(self):
        self.exercise_return(already_returning=True)

    def exercise_return(self, already_returning):
        shipment = {"awb": "RETURN-AWB", "status": "NDR"}
        writes = []

        def fake_tms(request, timeout):
            path = urlsplit(request.full_url).path
            if path == "/v1/ndr":
                result = {"data": [{"awb": "RETURN-AWB", "ndr_id": "RETURN-NDR", "reason_code": returns.REASON}]}
            elif path == "/v1/shipments/RETURN-AWB/rto":
                self.assertEqual(request.get_method(), "POST")
                self.assertTrue(request.get_header("Idempotency-key"))
                writes.append(json.loads(request.data))
                shipment["status"] = "RTO_CONFIRMED"
                result = shipment
            else:
                self.assertEqual(path, "/v1/shipments/RETURN-AWB")
                self.assertEqual(request.get_method(), "GET")
                result = shipment
            response = io.BytesIO(json.dumps(result).encode())
            response.code = 200
            return response

        settings = {
            "ENABLE_CUSTOMER_DEMO": "1", "ENABLE_EVAL_API": "1",
            "CUSTOMER_DEMO_AWB": "auto", "CUSTOMER_DEMO_REASON": returns.REASON,
            "TMS_API_KEY": "fake-key", "TMS_BASE_URL": "https://invalid.example",
        }
        with TemporaryDirectory() as directory, patch("app.tms.client.urlopen", side_effect=fake_tms):
            db_path = Path(directory) / "chat.sqlite3"
            client = TestClient(create_app(settings, db_path=db_path))
            customer = "/api/customer/conversations"
            opened = client.post(customer).json()
            self.assertEqual(opened["flow"], "return")
            self.assertEqual(opened["state"], "awaiting_reply")
            token = opened["conversation_id"]
            path = f"{customer}/{token}/messages"

            def customer_reply(text):
                response = client.post(path, json={"text": text})
                self.assertEqual(response.status_code, 200)
                return response.json()

            for text in ("yes", "I want a discount", "Do not cancel it"):
                self.assertEqual(customer_reply(text)["state"], "awaiting_reply")
            self.assertEqual(customer_reply("Return parcel")["state"], "awaiting_confirmation")
            self.assertEqual(customer_reply("Keep parcel")["state"], "awaiting_reply")
            self.assertEqual(customer_reply("yes")["state"], "awaiting_reply")
            proposal = customer_reply("Maine order hi nahi kiya. Cancel karo")
            self.assertEqual(proposal["state"], "awaiting_confirmation")
            self.assertEqual(proposal["messages"][0]["text"], returns.PROMPTS["hinglish"])
            self.assertEqual(writes, [])

            if already_returning:
                shipment["status"] = "RTO_CONFIRMED"
            eval_path = f"/api/eval/conversations/{token}/messages"
            response = client.post(eval_path, json={"text": "Haan sahi hai"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"messages": [{"text": returns.COMPLETIONS["hinglish"]}]})
            self.assertEqual(customer_reply("yes")["state"], "verified")
            self.assertEqual(writes, [] if already_returning else [{"reason": returns.REASON}])
            with closing(open_database(db_path)) as database:
                events = database.execute("SELECT event FROM demo_timeline ORDER BY rowid").fetchall()
                self.assertEqual(events, [("first_message",), ("return_requested",), ("return_verified",)])
