import json
import unittest
from unittest.mock import Mock

from app.agent.guardrails import check_reply
from app.agent.llm import SlotModelError


class GuardrailTest(unittest.TestCase):
    def test_local_decisions(self):
        model = Mock()
        for text in ("you idiot", "chutiya", "बेवकूफ", "முட்டாள்"):
            self.assertEqual(check_reply(text, model, None)[0], "abuse")
        for text in ("yes", "kal shaam", "stop messaging idiot", "wrong address"):
            self.assertIsNone(check_reply(text, model, None))
        model.structured.assert_not_called()

    def test_frustration_in_local_languages(self):
        for text in ("I am frustrated", "bakwaas hai", "बहुत गुस्सा है", "கோபம்"):
            with self.subTest(text=text):
                self.assertEqual(check_reply(text, None, None)[0], "frustration")
        self.assertEqual(check_reply("this fucking delay", None, None)[0], "frustration")
        self.assertEqual(check_reply("fuck you", None, None)[0], "abuse")
        self.assertIsNone(check_reply("STOP", None, None))
        self.assertIsNone(check_reply("tomorrow evening", None, None))
        self.assertIsNone(check_reply("not angry anymore, tomorrow evening", None, None))

    def test_address_topic_context(self):
        model = Mock()
        model.structured.return_value = "unrelated"
        result = check_reply("who is the prime minister ?", model, None, reason="ADDRESS_ISSUE")
        self.assertEqual(result[0], "off_topic")
        self.assertIn("landmark", json.loads(model.structured.call_args.args[0])["expected_reply"])
        model.structured.return_value = "delivery"
        self.assertIsNone(check_reply("Why do you need my address?", model, None, reason="ADDRESS_ISSUE"))
        self.assertIsNone(check_reply("Near the blue gate", model, None, reason="ADDRESS_ISSUE"))
        self.assertEqual(model.structured.call_count, 2)

    def test_topic_boundary(self):
        model = Mock()
        model.structured.return_value = "unrelated"
        result = check_reply("tell me a joke, yes@example.org 9876543210", model, None)
        self.assertEqual(result[0], "off_topic")
        words = json.loads(model.structured.call_args.args[0])["words"]
        self.assertIn("joke", words)
        self.assertNotIn("yes", words)
        model.structured.return_value = "delivery"
        self.assertIsNone(check_reply("weather delayed delivery", model, None))
        model.structured.side_effect = SlotModelError("offline")
        self.assertEqual(check_reply("write python code", model, None)[0], "off_topic")

    def test_redirect_then_close_without_booking(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from app.main import create_app
        from app.tms.client import TmsClient

        event = {"awb": "A1", "ndr_id": "N1", "reason_code": "CUSTOMER_NOT_REACHABLE"}
        settings = {"ENABLE_EVAL_API": "1", "ENABLE_OPS_API": "1", "TMS_API_KEY": "test",
                    "OPS_ADMIN_PASSWORD": "test-password", "TMS_BASE_URL": "https://invalid.example",
                    "LLM_PROVIDER": "groq", "GROQ_API_KEY": "fake"}
        with TemporaryDirectory() as directory, patch.object(
            TmsClient, "iter_ndrs", side_effect=lambda **kwargs: iter([event])
        ), patch.object(TmsClient, "shipment", return_value={"status": "NDR"}), patch.object(
            TmsClient, "book"
        ) as book, patch("app.agent.llm.HostedSlotModel.structured", return_value="unrelated") as model:
            client = TestClient(create_app(settings, db_path=Path(directory) / "test.db"))
            base = "/api/eval/conversations"
            opened = client.post(base, json={"awb": "A1", "tms_api_key": "test"}).json()
            path = f"{base}/{opened['conversation_id']}/messages"
            first = client.post(path, json={"text": "This service is terrible"}).json()["messages"]
            self.assertEqual(len(first), 1)
            self.assertIn("one more try", first[0]["text"])
            self.assertIn("we missed you", first[0]["text"].casefold())
            model.assert_not_called()
            self.assertIn("only help", client.post(path, json={"text": "tell a joke"}).text)
            self.assertIn("end this chat", client.post(path, json={"text": "idiot"}).text)
            self.assertEqual(client.post(path, json={"text": "yes"}).json()["messages"], [])
            client.post("/api/ops/login", json={"username": "admin", "password": "test-password"})
            queue = client.get("/api/ops/cases").json()
            self.assertEqual(queue["filters"]["states"], {"guardrails": 1})
            row = queue["cases"][0]
            self.assertEqual(row["state"], "guardrails")
            self.assertEqual(client.post(f"/api/ops/cases/{row['id']}/takeover").status_code, 409)
            self.assertEqual(client.get("/api/ops/audit").json()["cases"][0]["outcome"], "abuse_closed")
            expected = {"abuse": 1, "redirects": 1}
            self.assertEqual(client.get("/api/ops/costs").json()["blocks"], expected)
            self.assertEqual(client.get("/api/ops/overview").json()["ai_usage"]["blocks"], expected)
            self.assertEqual(client.get("/api/ops/cases?state=guardrails").json()["total"], 1)
            self.assertEqual(client.get("/api/ops/cases?state=resolved").json()["filters"]["reasons"], {})
            model.assert_called_once()
            event.update(awb="A2", ndr_id="N2")
            fresh = client.post(base, json={"awb": "A2", "tms_api_key": "test"}).json()
            second_path = f"{base}/{fresh['conversation_id']}/messages"
            self.assertIn("one more try", client.post(second_path, json={"text": "I am fed up"}).text)
            self.assertIn("end this chat", client.post(second_path, json={"text": "pathetic service"}).text)
            self.assertEqual(client.get("/api/ops/costs").json()["blocks"], {"abuse": 2, "redirects": 1})
            self.assertEqual(client.get("/api/ops/cases").json()["filters"]["states"], {"guardrails": 2})
            self.assertEqual(client.post(second_path, json={"text": "yes"}).json()["messages"], [])
            event.update(awb="A3", ndr_id="N3")
            third = client.post(base, json={"awb": "A3", "tms_api_key": "test"}).json()
            third_path = f"{base}/{third['conversation_id']}/messages"
            self.assertIn("one more try", client.post(third_path, json={"text": "I am angry"}).text)
            self.assertIn("only help", client.post(third_path, json={"text": "tell a joke"}).text)
            self.assertEqual(client.get("/api/ops/cases?state=guardrails").json()["total"], 2)
            self.assertEqual(client.get("/api/ops/cases?state=open").json()["total"], 1)
            book.assert_not_called()
