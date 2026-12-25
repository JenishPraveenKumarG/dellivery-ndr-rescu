import io
import json
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.agent.llm import GeminiError
from app.db.schema import open_database
from app.main import create_app


class SlotConversationTest(unittest.TestCase):
    def test_partial_replies_and_revisions_only_book_the_latest_explicit_slot(self):
        shipment = {"awb": "TEST-AWB", "status": "NDR"}
        writes = []

        def fake_tms(request, timeout):
            if request.get_method() == "POST":
                body = json.loads(request.data)
                writes.append(body)
                shipment.update(status="REATTEMPT_SCHEDULED", next_attempt={
                    "date": body["date"], "slot": body["slot"],
                })
            result = {"data": [{
                "ndr_id": "TEST-NDR", "awb": "TEST-AWB", "reason_code": "FUTURE_DELIVERY_REQUESTED",
            }]} if "/v1/ndr" in request.full_url else shipment
            response = io.BytesIO(json.dumps(result).encode())
            response.code = 200
            return response

        extracted_slots = {
            "day after tomorrow": (2, None),
            "after noon": (None, "afternoon", "after 12:00"),
            "tomorrow": (1, None),
            "noon": (None, "afternoon"),
            "actually tomorrow morning": (1, "morning"),
            "tomorrow or friday evening?": None,
            "tomorrow afternoon": (1, "afternoon"),
            "evening instead": (None, "evening"),
            "tomorrow evening after 6": (1, "evening", "after 18:00"),
            "friday instead": (2, None),
        }
        settings = {
            "ENABLE_CUSTOMER_DEMO": "1", "CUSTOMER_DEMO_AWB": "TEST-AWB",
            "TMS_API_KEY": "fake-key", "GEMINI_API_KEY": "fake-model-key", "ENABLE_LLM_DIALOGUE": "0",
            "TMS_BASE_URL": "https://invalid.example",
        }
        base = "/api/customer/conversations"

        with TemporaryDirectory() as directory, patch("app.tms.client.urlopen", side_effect=fake_tms), patch(
            "app.agent.parser.today_in_india", return_value=date(2026, 12, 23)
        ), patch(
            "app.agent.llm.GeminiSlotModel.extract",
            side_effect=lambda projection, *, today, record_usage: extracted_slots[projection],
        ):
            db_path = Path(directory) / "chat.sqlite3"
            client = TestClient(create_app(settings, db_path=db_path))
            opened = client.post(base).json()
            path = f"{base}/{opened['conversation_id']}/messages"

            def reply(text):
                result = client.post(path, json={"text": text})
                self.assertEqual(result.status_code, 200)
                return result.json()

            partial = reply("Tomorrow works")
            self.assertEqual(partial["state"], "awaiting_reply")
            self.assertTrue(partial["needs_time"])
            self.assertIn("2026-12-24", partial["messages"][0]["text"])
            self.assertIn("morning, afternoon, or evening", partial["messages"][0]["text"])

            # Both the conversation and its partial date survive a restart.
            client = TestClient(create_app(settings, db_path=db_path))
            self.assertEqual(client.post(base).json()["conversation_id"], opened["conversation_id"])
            initial = reply("noon")
            self.assertEqual(initial["state"], "awaiting_confirmation")
            self.assertIn("Thursday, 24 December in the afternoon", initial["messages"][0]["text"])

            changed = reply("Actually, make it tomorrow morning")
            self.assertIn("Thursday, 24 December in the morning", changed["messages"][0]["text"])
            self.assertEqual(writes, [])

            with patch("app.agent.llm.GeminiSlotModel.extract", side_effect=GeminiError("Gemini returned HTTP 429.")):
                unavailable = client.post(path, json={"text": "like day after tomorrow evening"})
            self.assertEqual(unavailable.status_code, 503)
            self.assertIn("try your message again", unavailable.json()["detail"])
            self.assertEqual(reply("yes")["state"], "awaiting_reply")
            self.assertEqual(writes, [])

            reply("Actually, make it tomorrow morning")
            unclear = reply("Tomorrow or Friday evening?")
            self.assertEqual(unclear["state"], "awaiting_reply")
            self.assertEqual(reply("yes"), unclear)
            self.assertEqual(writes, [])

            with patch("app.agent.parser.today_in_india", return_value=date(2026, 12, 25)):
                self.assertIn("Sunday", reply("yes day after tomorrow")["messages"][0]["text"])
                reply("tomorrow")
                self.assertIn("Saturday, 26 December in the afternoon", reply("after noon")["messages"][0]["text"])
                self.assertEqual(writes, [])

            reply("Tomorrow afternoon")
            changed_again = reply("Evening instead")
            self.assertIn("Thursday, 24 December in the evening", changed_again["messages"][0]["text"])
            timed = reply("Tomorrow evening after 6")
            self.assertIn("Requested after 18:00 IST. The exact time is not guaranteed.", timed["messages"][0]["text"])
            revised_date = reply("Friday instead")
            self.assertIn("Friday, 25 December in the evening", revised_date["messages"][0]["text"])
            self.assertIn("after 18:00", revised_date["messages"][0]["text"])
            verified = reply("yes")
            self.assertEqual(verified["state"], "verified")
            self.assertEqual(reply("yes"), verified)
            self.assertEqual(len(writes), 1)
            self.assertEqual(writes[0]["date"], "2026-12-25")
            self.assertEqual(writes[0]["slot"], "evening")
            self.assertIn("requested time: after 18:00 IST", writes[0]["note"])

    def test_model_breakdown_combines_providers_and_preserves_old_gemini_usage(self):
        settings = {
            "ENABLE_EVAL_API": "1", "ENABLE_OPS_API": "1", "OPS_ADMIN_PASSWORD": "test-password",
            "TMS_API_KEY": "fake-key", "TMS_BASE_URL": "https://invalid.example",
            "GEMINI_API_KEY": "fake-model-key", "ENABLE_LLM_DIALOGUE": "0", "GEMINI_MODEL": "test-model",
            "GEMINI_INPUT_USD_PER_MTOK": "0.25", "GEMINI_OUTPUT_USD_PER_MTOK": "1.50", "USD_INR_RATE": "85",
        }
        event = {"awb": "USAGE-AWB", "ndr_id": "USAGE-NDR", "reason_code": "CUSTOMER_NOT_REACHABLE"}
        shipment = {"awb": event["awb"], "status": "NDR"}

        def book(awb, body, operation_key):
            proposed = json.loads(body)
            shipment.update(status="REATTEMPT_SCHEDULED", next_attempt={"date": proposed["date"], "slot": proposed["slot"]})

        success = httpx.Response(200, json={
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"day_offset":1,"slot":"evening"}'}]}}],
            "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 100, "thoughtsTokenCount": 50},
        })
        openai = httpx.Response(200, request=httpx.Request("POST", "https://api.openai.com/v1/responses"), json={
            "status": "completed",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": '{"day_offset":1,"slot":"evening"}'}]}],
            "usage": {"input_tokens": 500, "output_tokens": 60, "output_tokens_details": {"reasoning_tokens": 15}},
        })
        groq = httpx.Response(200, request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"), json={
            "choices": [{"finish_reason": "stop", "message": {"content": '{"day_offset":1,"slot":"evening","unclear":false,"time_preference":null}'}}],
            "usage": {"prompt_tokens": 200, "prompt_tokens_details": {"cached_tokens": 50}, "completion_tokens": 100},
        })
        with TemporaryDirectory() as directory, patch("app.tms.client.TmsClient.iter_ndrs", side_effect=lambda **kwargs: iter([event])), patch(
            "app.tms.client.TmsClient.shipment", side_effect=lambda awb: shipment.copy()
        ), patch("app.tms.client.TmsClient.book", side_effect=book), patch(
            "app.agent.parser.today_in_india", return_value=date(2026, 12, 23)
        ), patch("app.agent.llm.httpx.post", side_effect=[httpx.Response(429), success, openai, groq]) as provider_calls:
            path = Path(directory) / "usage.sqlite3"
            client = TestClient(create_app(settings, db_path=path))
            token = client.post("/api/eval/conversations", json={"awb": event["awb"], "tms_api_key": "fake-key"}).json()["conversation_id"]
            messages = f"/api/eval/conversations/{token}/messages"
            client.post("/api/ops/login", json={"username": "admin", "password": "test-password"})
            self.assertEqual(client.get("/api/ops/overview").json()["ai_usage"]["calls"], 0)
            self.assertEqual(client.post(messages, json={"text": "tomorrow evening"}).status_code, 503)
            self.assertEqual(client.post(messages, json={"text": "Please deliver tomorrow evening."}).status_code, 200)
            self.assertIsNone(client.get("/api/ops/overview").json()["ai_usage"]["estimated_per_resolved_inr"])
            with closing(open_database(path)) as database, database:
                database.execute(
                    """INSERT INTO gemini_calls
                       (conversation_id, model, input_tokens, output_tokens, thinking_tokens, latency_ms, succeeded)
                       SELECT conversation_id, 'test-model', 100, 30, 10, 150, 1 FROM conversation_tokens WHERE token = ?""", (token,),
                )
            settings.update(
                GEMINI_API_KEY="", OPENAI_API_KEY="test-key", OPENAI_MODEL="second-model",
                LLM_PRICING_JSON=json.dumps({
                    "openai:second-model": {"input_usd_per_mtok": 0.4, "output_usd_per_mtok": 2},
                    "groq:openai/gpt-oss-20b": {"input_usd_per_mtok": 0.17, "cached_input_usd_per_mtok": 0.09, "output_usd_per_mtok": 0.36},
                }),
            )
            client = TestClient(create_app(settings, db_path=path))
            reopened = client.post("/api/eval/conversations", json={"awb": event["awb"], "tms_api_key": "fake-key"})
            self.assertEqual(reopened.json()["conversation_id"], token)
            client.post("/api/ops/login", json={"username": "admin", "password": "test-password"})
            self.assertEqual(client.post(messages, json={"text": "Tomorrow evening works."}).status_code, 200)
            settings.update(LLM_PROVIDER="groq", GROQ_API_KEY="test-groq")
            client = TestClient(create_app(settings, db_path=path))
            reopened = client.post("/api/eval/conversations", json={"awb": event["awb"], "tms_api_key": "fake-key"})
            self.assertEqual(reopened.json()["conversation_id"], token)
            client.post("/api/ops/login", json={"username": "admin", "password": "test-password"})
            self.assertEqual(client.post(messages, json={"text": "Tomorrow evening is fine."}).status_code, 200)
            self.assertEqual(client.post(messages, json={"text": "yes"}).status_code, 200)
            self.assertEqual(provider_calls.call_count, 4)

            costs = client.get("/api/ops/costs").json()
            self.assertEqual(costs["calls"], 5)
            self.assertEqual(costs["unknown"], 1)
            self.assertEqual(costs["legacy"], 1)
            self.assertEqual(costs["resolved"], 1)
            self.assertEqual(costs["conversations"], 1)
            self.assertEqual([(row["task"], row["calls"]) for row in costs["tasks"]], [("slot", 4), (None, 1)])
            self.assertEqual(len({row["turn_id"] for row in costs["attempts"] if row["task"]}), 4)
            self.assertNotIn(token, json.dumps(costs))
            self.assertEqual(client.get("/api/ops/costs?conversation=9999").json()["calls"], 0)
            self.assertEqual(client.get("/api/ops/costs?page=2").json()["attempts"], [])
            with patch.dict(client.app.state.llm_pricing[1], {}, clear=True):
                frozen = client.get("/api/ops/costs").json()
                self.assertAlmostEqual(frozen["estimated_cost_inr"], 0.08041 - 0.007225)
                self.assertEqual(frozen["unknown"], 2)
            usage = client.get("/api/ops/overview").json()["ai_usage"]
            self.assertEqual((usage["calls"], usage["failed_calls"], usage["incomplete_usage"]), (5, 1, 1))
            self.assertEqual((usage["input_tokens"], usage["output_tokens"], usage["reasoning_tokens"]), (1800, 350, 75))
            self.assertEqual([(row["provider"], row["model"], row["calls"], row["output_tokens"]) for row in usage["models"]], [
                ("gemini", "test-model", 3, 190), ("groq", "openai/gpt-oss-20b", 1, 100), ("openai", "second-model", 1, 60),
            ])
            self.assertEqual(usage["models"][1]["cached_input_tokens"], 50)
            self.assertAlmostEqual(usage["models"][1]["estimated_cost_inr"], 0.00561)
            self.assertAlmostEqual(usage["estimated_cost_inr"], 0.08041)
            self.assertEqual(usage["estimated_per_resolved_inr"], usage["estimated_cost_inr"])
            self.assertIsNone(client.get("/api/ops/overview?source=pilot").json()["ai_usage"])
            rates_path = "/api/ops/costs/rates"
            rates = {"provider": "gemini", "model": "test-model", "exchange": "90",
                     "incoming": "1.25", "outgoing": "3", "cached": "0.10"}
            self.assertEqual(TestClient(client.app).post(rates_path, json=rates).status_code, 401)
            self.assertEqual(client.post(rates_path, json={**rates, "incoming": "-1"}).status_code, 422)
            self.assertEqual(client.post(rates_path, json=rates).status_code, 200)
            after = client.get("/api/ops/costs").json()
            self.assertEqual(after["pricing"]["rates"]["gemini:test-model"], ["1.25", "3", "0.10"])
            self.assertEqual(after["pricing"]["exchange"], "90")
            self.assertAlmostEqual(after["estimated_cost_inr"], 0.08041 - 0.007225 + 0.02205)
            with closing(open_database(path)) as database:
                rows = database.execute(
                    """SELECT t.token, g.provider, g.model, g.input_tokens, g.output_tokens, g.reasoning_tokens,
                              g.succeeded, g.latency_ms, g.created_at
                       FROM llm_calls g JOIN conversation_tokens t ON t.conversation_id = g.conversation_id
                       ORDER BY g.id""",
                ).fetchall()
            self.assertEqual([row[:7] for row in rows], [
                (token, "gemini", "test-model", None, None, None, 0),
                (token, "gemini", "test-model", 1000, 150, 50, 1),
                (token, "openai", "second-model", 500, 60, 15, 1),
                (token, "groq", "openai/gpt-oss-20b", 200, 100, None, 1),
            ])
            self.assertTrue(all(row[7] >= 0 and row[8] for row in rows))
