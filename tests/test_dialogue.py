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
                self.fail("Opt-out already has a verified reply")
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
            self.assertEqual(len(requests), 3)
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
            self.assertNotIn("response", content)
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
            self.assertIn("Can we deliver on Friday, 25 December in the afternoon?", proposal)
            write.assert_not_called()
            confirmed = client.post(path, json={"text": "yes"}).json()["messages"][0]["text"]
            self.assertEqual(confirmed, "Your delivery is booked for Friday, 25 December in the afternoon.")
            self.assertEqual(client.post(path, json={"text": "yes"}).json()["messages"][0]["text"], confirmed)
            write.assert_called_once()

    def test_sunday_alternatives_require_unambiguous_date_then_slot_then_confirmation(self):
        event = {"awb": "TEST", "ndr_id": "TEST-NDR", "reason_code": "FUTURE_DELIVERY_REQUESTED"}
        shipment = {"awb": "TEST", "status": "NDR"}
        settings = {"ENABLE_EVAL_API": "1", "TMS_BASE_URL": "https://invalid.example", "GEMINI_API_KEY": "fake"}

        def respond(url, **kwargs):
            content = json.loads(kwargs["json"]["contents"][0]["parts"][0]["text"])
            if "response" in content:
                fields = {"reply": "[REQUEST] is a Sunday. We don't deliver on Sundays. Would [A] or [B] work?"}
            else:
                offset = {"day after tomorrow": 2, "monday": 3, "tomorrow": 1}.get(content["schedule"])
                if content["words"] == "monday":
                    self.assertEqual(content["offered_dates"], ["2026-12-26", "2026-12-28"])
                if content["schedule"] == "परसों":
                    offset = 2
                if content["schedule"] == "सोमवार":
                    offset = 3
                slot = {"evening": "evening", "दोपहर": "afternoon"}.get(content["schedule"])
                fields = {"intent": "confirm" if content["words"] == "yes" else "other",
                          "language": "en", "day_offset": offset, "slot": slot,
                          "unclear": offset is None and not slot, "time_preference": None}
            return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {
                "parts": [{"text": json.dumps(fields)}],
            }}]})

        with TemporaryDirectory() as directory, patch.object(TmsClient, "iter_ndrs", side_effect=lambda **query: iter([event])), patch.object(
            TmsClient, "shipment", side_effect=lambda awb: shipment.copy(),
        ), patch.object(TmsClient, "book") as write, patch(
            "app.agent.parser.today_in_india", return_value=date(2026, 12, 25),
        ) as today, patch("app.agent.llm.httpx.post", side_effect=respond):
            client = TestClient(create_app(settings, db_path=Path(directory) / "test.sqlite3"))
            base = "/api/eval/conversations"
            opened = client.post(base, json={"awb": "TEST", "tms_api_key": "tenant-key"}).json()
            path = f"{base}/{opened['conversation_id']}/messages"

            def reply(text):
                return client.post(path, json={"text": text}).json()["messages"][0]["text"]

            question = reply("day after tomorrow is fine for me")
            self.assertEqual(question, "The day after tomorrow is a Sunday. We don't deliver on Sundays. "
                             "Would Saturday, 26 December or Monday, 28 December work better for you?")
            self.assertIn("Monday, 28 December", question)
            dated = reply("27 December")
            self.assertTrue(dated.startswith("27 December falls on a Sunday."))
            self.assertEqual(reply("yes"), dated)
            self.assertEqual(reply("Yes it works for me"), dated)
            self.assertEqual(reply("Monday"), "For 2026-12-28, would you prefer morning, afternoon, or evening?")
            self.assertEqual(reply("evening"), "Can we deliver on Monday, 28 December in the evening? Reply yes to confirm.")
            hindi = reply("1. परसों डिलीवरी कर दीजिए।")
            self.assertIn("रविवार", hindi)
            self.assertIn("2026-12-26", hindi)
            self.assertIn("2026-12-28", hindi)
            afternoon = reply("3. दोपहर में।")
            self.assertIn("दोपहर", afternoon)
            self.assertNotIn("रविवार", afternoon)
            self.assertIn("2026-12-26 या 2026-12-28", afternoon)
            proposal = reply("2. सोमवार ठीक है।")
            self.assertIn("2026-12-28", proposal)
            self.assertIn("दोपहर", proposal)
            self.assertIn("पुष्टि", proposal)
            write.assert_not_called()
            today.return_value = date(2026, 12, 26)
            question = reply("tomorrow")
            self.assertTrue(question.startswith("Tomorrow is a Sunday."))
            self.assertNotIn("Saturday", question)
            self.assertIn("Monday, 28 December", question)
            self.assertEqual(reply("Yes it works for me"), "For 2026-12-28, would you prefer morning, afternoon, or evening?")
            self.assertIn("2026-12-28", reply("Yes it works for me"))
            self.assertEqual(reply("evening"), "Can we deliver on Monday, 28 December in the evening? Reply yes to confirm.")
            write.assert_not_called()
