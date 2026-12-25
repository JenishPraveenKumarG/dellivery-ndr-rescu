import io
import json
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from app.agent.address import needs_street, same_destination
from app.main import create_app


class AddressConversationTest(unittest.TestCase):
    def test_address_routing_requires_a_known_destination(self):
        original = {"line1": "Flat 1, Main Street", "city": "Chennai", "pincode": "600001"}
        correction = dict(original, line1="Flat 2, Main Street", landmark="Park")
        self.assertTrue(same_destination(original, correction))
        self.assertFalse(same_destination({}, correction))
        for change in ({"city": "Chennai North"}, {"pincode": "600002"}, {"line1": "Flat 2, Other Street"},
                       {"line1": "2 Main Street"}):
            self.assertFalse(same_destination(original, dict(correction, **change)))

    def test_house_number_prefixes_still_need_a_street(self):
        for line in ("no 89", "No. 89", "House No 89", "#89", "flat 302"):
            self.assertTrue(needs_street(line), line)
        self.assertFalse(needs_street("No 89, Example Road"))

    def test_rejected_pincode_keeps_address_and_confirmation_writes_once(self):
        shipment = {"awb": "ADDRESS-AWB", "status": "NDR", "address": {"city": "Bengaluru", "line1": "Flat 301, Example Road", "pincode": "560038"}}
        calls = Counter()
        writes = []

        def fake_tms(request, timeout):
            path = urlsplit(request.full_url).path
            calls[path] += 1
            if path == "/v1/ndr":
                result = {"data": [{
                    "ndr_id": "ADDRESS-NDR", "awb": shipment["awb"], "reason_code": "ADDRESS_ISSUE",
                    "address": {"city": "Bengaluru"},
                }]}
            elif path.startswith("/v1/pincodes/"):
                result = {"serviceable": path.endswith("/560038")}
            elif path.endswith("/address"):
                self.assertEqual(request.get_method(), "POST")
                self.assertTrue(request.get_header("Idempotency-key"))
                corrected = json.loads(request.data)
                writes.append(corrected)
                shipment["address"] = corrected
                result = shipment
            else:
                self.assertEqual(path, "/v1/shipments/ADDRESS-AWB")
                result = shipment
            response = io.BytesIO(json.dumps(result).encode())
            response.code = 200
            return response

        settings = {
            "ENABLE_CUSTOMER_DEMO": "1", "ENABLE_EVAL_API": "1",
            "CUSTOMER_DEMO_AWB": "auto", "CUSTOMER_DEMO_REASON": "ADDRESS_ISSUE",
            "TMS_API_KEY": "fake-key", "GEMINI_API_KEY": "fake-model-key", "ENABLE_LLM_DIALOGUE": "0",
            "TMS_BASE_URL": "https://invalid.example",
        }
        with TemporaryDirectory() as directory, patch("app.tms.client.urlopen", side_effect=fake_tms), patch(
            "app.agent.llm.httpx.post", side_effect=AssertionError("Address data must stay out of the model")
        ):
            db_path = Path(directory) / "chat.sqlite3"
            client = TestClient(create_app(settings, db_path=db_path))
            customer = "/api/customer/conversations"
            opened = client.post(customer).json()
            self.assertEqual(opened["flow"], "address")
            self.assertIn("correct address", opened["messages"][0]["text"])
            token = opened["conversation_id"]

            def reply(text):
                result = client.post(f"{customer}/{token}/messages", json={"text": text})
                self.assertEqual(result.status_code, 200)
                return result.json()

            flat = reply("no 89")
            self.assertEqual(flat["state"], "awaiting_reply")
            self.assertIn("street or locality", flat["messages"][0]["text"])
            self.assertEqual(reply("yes"), flat)
            self.assertIn("landmark", reply("Example Road")["messages"][0]["text"])

            invalid = reply("Flat 302, Example Road; Landmark: Sample Park; City: Bengaluru; Pincode: 56003")
            self.assertEqual(invalid["state"], "awaiting_reply")
            self.assertIn("six-digit pincode", invalid["messages"][0]["text"])
            self.assertEqual(calls["/v1/pincodes/56003"], 0)

            rejected = reply("Sorry, it is 560999")
            self.assertEqual(rejected["state"], "awaiting_reply")
            self.assertIn("isn't serviceable", rejected["messages"][0]["text"])
            self.assertEqual(reply("yes")["state"], "awaiting_reply")
            self.assertEqual(writes, [])

            proposal = reply("560038")
            self.assertEqual(proposal["state"], "awaiting_confirmation")
            for detail in ("Flat 302, Example Road", "Sample Park", "Bengaluru", "560038"):
                self.assertIn(detail, proposal["messages"][0]["text"])
            self.assertEqual(writes, [])

            # The evaluator shares the draft and confirmation path.
            eval_path = f"/api/eval/conversations/{token}/messages"
            confirmed = client.post(eval_path, json={"text": "Yes, correct"})
            self.assertEqual(confirmed.json(), {"messages": [{"text": "Your delivery address has been updated."}]})
            self.assertEqual(reply("yes")["state"], "verified")
            self.assertEqual(writes, [{
                "line1": "Flat 302, Example Road", "landmark": "Sample Park",
                "city": "Bengaluru", "pincode": "560038",
            }])
            self.assertEqual(calls["/v1/pincodes/560999"], 1)
            self.assertEqual(calls["/v1/pincodes/560038"], 1)
            self.assertGreaterEqual(calls["/v1/shipments/ADDRESS-AWB"], 3)
