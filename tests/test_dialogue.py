import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.main import create_app
from app.tms.client import TmsClient


class DialogueTest(unittest.TestCase):
    def test_free_text_opt_out_uses_model_and_stops_outreach(self):
        event = {"awb": "AWB-1", "ndr_id": "NDR-1", "reason_code": "CUSTOMER_NOT_REACHABLE"}
        shipment = {"awb": event["awb"], "status": "NDR", "opted_out": False}
        settings = {
            "ENABLE_EVAL_API": "1", "TMS_BASE_URL": "https://invalid.example",
            "LLM_PROVIDER": "groq", "GROQ_API_KEY": "fake-key",
        }
        requests = []

        def respond(url, **kwargs):
            body = kwargs["json"]
            content = json.loads(body["messages"][1]["content"])
            requests.append(content)
            if "response" not in content:
                intent = "opt_out" if "stop messaging" in content["words"] else "confirm"
                fields = {"intent": intent, "language": "en", "day_offset": None, "slot": None,
                          "unclear": True, "time_preference": None}
            elif content["state"] == "stopped":
                fields = {"reply": "I understand. [DETAILS]"}
            else:
                fields = {"reply": "What day and time would suit you for another delivery attempt?"}
            return httpx.Response(200, request=httpx.Request("POST", url), json={
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(fields)}}],
            })

        with TemporaryDirectory() as directory, patch.object(TmsClient, "iter_ndrs", side_effect=lambda **query: iter([event])), patch.object(
            TmsClient, "shipment", side_effect=lambda awb: shipment.copy(),
        ), patch.object(TmsClient, "opt_out", side_effect=lambda *args: shipment.update(opted_out=True)) as stop, patch.object(
            TmsClient, "book",
        ) as book, patch("app.agent.llm.httpx.post", side_effect=respond):
            client = TestClient(create_app(settings, db_path=Path(directory) / "dialogue.sqlite3"))
            base = "/api/eval/conversations"
            opened = client.post(base, json={"awb": event["awb"], "tms_api_key": "tenant-key"}).json()
            self.assertEqual(requests, [])
            path = f"{base}/{opened['conversation_id']}/messages"
            reply = client.post(path, json={"text": "yes"}).json()["messages"][0]["text"]
            self.assertEqual(reply, "What day and time would suit you for another delivery attempt?")
            book.assert_not_called()

            reply = client.post(path, json={"text": "nah stop messaging i dont like, Flat 302 Rose Lane, phone 9876543210"})
            self.assertEqual(reply.status_code, 200)
            self.assertIn("We’ll stop sending messages", reply.json()["messages"][0]["text"])
            self.assertEqual(client.post(path, json={"text": "tomorrow evening"}).json(), {"messages": []})
            self.assertEqual(len(requests), 4)
            self.assertIn("stop messaging", requests[2]["words"])
            for private in ("302", "rose", "lane", "9876543210", "AWB-1", "tenant-key"):
                self.assertNotIn(private, json.dumps(requests))
            stop.assert_called_once()
            self.assertTrue(shipment["opted_out"])

    def test_model_slot_proposal_is_verified_only_after_explicit_confirmation(self):
        event = {"awb": "AWB-1", "ndr_id": "NDR-1", "reason_code": "FUTURE_DELIVERY_REQUESTED"}
        shipment = {"awb": event["awb"], "status": "NDR"}
        settings = {"ENABLE_EVAL_API": "1", "TMS_BASE_URL": "https://invalid.example", "GEMINI_API_KEY": "fake"}

        def respond(url, **kwargs):
            content = json.loads(kwargs["json"]["contents"][0]["parts"][0]["text"])
            if "response" in content:
                fields = {"reply": "Got it. [DETAILS]"}
            else:
                fields = {"intent": "other", "language": "en", "day_offset": 1, "slot": "afternoon",
                          "unclear": False, "time_preference": None}
            return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {
                "parts": [{"text": json.dumps(fields)}],
            }}]})

        def book(awb, body, key):
            proposed = json.loads(body)
            self.assertEqual((proposed["date"], proposed["slot"]), ("2026-12-25", "afternoon"))
            shipment.update(status="REATTEMPT_SCHEDULED", next_attempt=proposed)

        with TemporaryDirectory() as directory, patch.object(TmsClient, "iter_ndrs", side_effect=lambda **query: iter([event])), patch.object(
            TmsClient, "shipment", side_effect=lambda awb: shipment.copy(),
        ), patch.object(TmsClient, "book", side_effect=book) as write, patch(
            "app.agent.parser.today_in_india", return_value=date(2026, 12, 24),
        ), patch("app.agent.llm.httpx.post", side_effect=respond):
            client = TestClient(create_app(settings, db_path=Path(directory) / "dialogue.sqlite3"))
            base = "/api/eval/conversations"
            opened = client.post(base, json={"awb": event["awb"], "tms_api_key": "tenant-key"}).json()
            path = f"{base}/{opened['conversation_id']}/messages"
            proposal = client.post(path, json={"text": "Please deliver tomorrow afternoon"}).json()["messages"][0]["text"]
            self.assertIn("Shall I book 2026-12-25 (afternoon)?", proposal)
            write.assert_not_called()
            confirmed = client.post(path, json={"text": "yes"}).json()["messages"][0]["text"]
            self.assertEqual(confirmed, "Got it. Your delivery is booked for 2026-12-25 (afternoon).")
            self.assertEqual(client.post(path, json={"text": "yes"}).json()["messages"][0]["text"], confirmed)
            write.assert_called_once()
