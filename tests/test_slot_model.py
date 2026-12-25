import json
import unittest
from datetime import date
from unittest.mock import Mock, patch

import httpx

from app.agent import parser
from app.agent.llm import GeminiError, GeminiSlotModel, GroqSlotModel, SlotModel, SlotModelError, configured_slot_model, parse_output


class SlotModelTest(unittest.TestCase):
    def test_groq_routes_only_scheduling_words_and_counts_completion_tokens_once(self):
        settings = {"LLM_PROVIDER": "groq", "GEMINI_API_KEY": "fake-google", "GROQ_API_KEY": "fake-groq"}
        model = configured_slot_model(settings)
        self.assertIsInstance(model, GroqSlotModel)
        response = httpx.Response(
            200, request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
            json={"choices": [
                {"finish_reason": "stop", "message": {"content": '{"day_offset":1,"slot":"evening","unclear":false,"time_preference":null}'}},
            ], "usage": {
                "prompt_tokens": 32, "completion_tokens": 119, "total_tokens": 151,
                "prompt_tokens_details": {"cached_tokens": 8}, "completion_tokens_details": {"reasoning_tokens": 110},
            }},
        )
        recorded = Mock()
        with patch("app.agent.llm.httpx.post", return_value=response) as post:
            slot = parser.parse_slot("Call 9876543210. Tomorrow evening.", date(2026, 12, 23), model, record_usage=recorded)
        self.assertEqual(slot, ("2026-12-24", "evening"))
        self.assertEqual(post.call_args.args[0], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer fake-groq")
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["messages"][1], {"role": "user", "content": "tomorrow evening"})
        self.assertTrue(body["response_format"]["json_schema"]["strict"])
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertEqual(recorded.call_args.args[:5], ("groq", "openai/gpt-oss-20b", 32, 119, 110))
        self.assertTrue(recorded.call_args.args[-1])
        self.assertEqual(recorded.call_args.kwargs, {"cached_input_tokens": 8})
        with self.assertRaisesRegex(ValueError, "GROQ_API_KEY"):
            configured_slot_model({"LLM_PROVIDER": "groq", "GEMINI_API_KEY": "fake-google"})

    def test_gemini_request_uses_only_the_scheduling_projection(self):
        model = configured_slot_model({"GEMINI_API_KEY": "fake", "OPENAI_API_KEY": "other"})
        self.assertIsInstance(model, GeminiSlotModel)
        response = httpx.Response(200, json={"candidates": [{
            "finishReason": "STOP",
            "content": {"parts": [
                {"thought": True, "text": "ignore this"},
                {"text": '{"day_offset":1,"slot":"evening"}'},
            ]},
        }]})
        with patch("app.agent.llm.httpx.post", return_value=response) as request:
            parsed = parser.parse_slot("Flat 12 Rose Lane, Kal shaam", date(2026, 12, 23), model)
        self.assertEqual(parsed, ("2026-12-24", "evening"))
        self.assertEqual(request.call_args.kwargs["json"]["contents"][0]["parts"], [{"text": "kal shaam"}])
        self.assertEqual(request.call_args.args[0].split("/")[-1], "gemini-3.1-flash-lite:generateContent")

    def test_gemini_quota_failure_leaves_slot_unset(self):
        model = GeminiSlotModel("fake", "fake-model")
        with patch("app.agent.llm.httpx.post", return_value=httpx.Response(429)):
            with self.assertRaisesRegex(GeminiError, "HTTP 429"):
                model.extract("kal shaam")
            with self.assertRaisesRegex(GeminiError, "HTTP 429"):
                model.request_slot("kal shaam")

    def test_provider_receives_only_scheduling_words(self):
        private = "Call 9876543210 at Flat 12, Rose Lane. Ritu: kal shaam, me@example.com"
        result = httpx.Response(
            200,
            request=httpx.Request("POST", "https://api.openai.com/v1/responses"),
            json={"status": "completed", "output": [
                {"type": "reasoning"},
                {"type": "message", "content": [
                    {"type": "output_text", "text": json.dumps({"day_offset": 1, "slot": "evening"})},
                ]},
            ]},
        )
        with patch("app.agent.llm.httpx.post", return_value=result) as request:
            parsed = parser.parse_slot(private, date(2026, 12, 23), SlotModel("fake", "fake-model"))
        self.assertEqual(parsed, ("2026-12-24", "evening"))
        payload = request.call_args.kwargs["json"]
        self.assertEqual(payload["input"], "kal shaam")
        self.assertFalse(payload["store"])
        self.assertTrue(payload["text"]["format"]["strict"])

    def test_localized_fixture_phrases_keep_their_scheduling_words(self):
        self.assertEqual(parser.scheduling_projection("हाँ, परसों शाम में आ जाइए।"), "परसों शाम")
        self.assertEqual(parser.scheduling_projection("நாளை மறுநாள் மதியம் வாருங்கள்"), "நாளை மறுநாள் மதியம்")

    def test_gemini_interprets_relative_days_and_plural_slots(self):
        provider = GeminiSlotModel("fake", "fake-model")
        reply = "2 days later evenings is fine im out of town. Call 9876543210 at Flat 12."
        with patch.object(provider, "extract", return_value=(2, "evening")) as extract:
            self.assertEqual(parser.parse_slot(reply, date(2026, 12, 23), provider), ("2026-12-25", "evening"))
            extract.assert_called_once_with("2 days later evenings", today=date(2026, 12, 23))
        self.assertEqual(parser.scheduling_projection("in two days, mornings"), "in two days mornings")
        self.assertEqual(parser.scheduling_projection("1.2 days later evening"), "")
        self.assertEqual(parser.scheduling_projection("like day after tomorrow evening"), "day after tomorrow evening")

    def test_confirmation_requires_yes_by_itself(self):
        self.assertTrue(parser.is_confirmation(" Yes "))
        for reply in ("Haan sahi hai", "ஆம், சரி", "yes sounds great for me ", "yes, but not tomorrow", "yes, 25"):
            self.assertFalse(parser.is_confirmation(reply), reply)

    def test_model_can_return_one_field_but_not_an_unclear_proposal(self):
        self.assertEqual(parse_output('{"day_offset":1,"slot":null,"unclear":false}'), (1, None))
        self.assertEqual(parse_output('{"day_offset":null,"slot":"evening","unclear":false}'), (None, "evening"))
        self.assertIsNone(parse_output('{"day_offset":1,"slot":"evening","unclear":true}'))

    def test_clock_preferences_reach_gemini_without_arbitrary_numbers(self):
        self.assertEqual(parser.scheduling_projection("noon"), "noon")
        self.assertEqual(
            parser.scheduling_projection("tomorrow evening after 6; phone 9876543210"),
            "tomorrow evening after 6",
        )
        self.assertEqual(parser.scheduling_projection("tomorrow evening after six"), "tomorrow evening after six")
        decoded = parse_output('{"day_offset":1,"slot":"evening","unclear":false,"time_preference":"after 18:00"}')
        self.assertEqual(decoded, (1, "evening", "after 18:00"))
        model = GeminiSlotModel("fake", "fake-model")
        with patch.object(model, "extract", return_value=decoded):
            self.assertEqual(
                parser.parse_slot("tomorrow evening after 6", date(2026, 12, 23), model),
                ("2026-12-24", "evening", "after 18:00"),
            )
        with patch.object(model, "extract", return_value=(1, "evening")):
            self.assertIsNone(parser.parse_slot("tomorrow evening after 6", date(2026, 12, 23), model))

    def test_sunday_does_not_propose_a_slot_and_provider_failure_is_distinct(self):
        with patch.object(SlotModel, "extract", return_value=(1, "evening")) as extract:
            model = SlotModel("fake", "fake-model")
            self.assertIsNone(parser.parse_slot("Kal shaam", date(2026, 12, 26), model))
            self.assertIsNone(parser.parse_slot("STOP, Kal shaam", date(2026, 12, 23), model))
            self.assertEqual(extract.call_count, 1)
        with patch("app.agent.llm.httpx.post", side_effect=httpx.ConnectError("unavailable")):
            with self.assertRaisesRegex(SlotModelError, "OpenAI could not be reached"):
                parser.parse_slot("Kal shaam", date(2026, 12, 23), model)


class ProviderFallbackTest(unittest.TestCase):
    def test_throttle_records_both_attempts_and_skips_cooling_primary(self):
        model = configured_slot_model({
            "LLM_PROVIDER": "groq", "LLM_FALLBACK_PROVIDER": "gemini",
            "GROQ_API_KEY": "fake", "GEMINI_API_KEY": "fake",
        })
        primary, backup = model.clients
        usage = Mock()
        response = httpx.Response(429, headers={"Retry-After": "60"},
                                  request=httpx.Request("POST", primary.endpoint))
        with patch("app.agent.llm.httpx.post", return_value=response) as post, \
                patch.object(backup, "_request_json", return_value=(1, "evening")):
            for _ in range(2):
                self.assertEqual(model.extract("tomorrow evening", record_usage=usage), (1, "evening"))
            post.assert_called_once()
            self.assertEqual([(call.args[0], call.args[6]) for call in usage.call_args_list],
                             [("groq", False), ("gemini", True), ("gemini", True)])

    def test_auth_failure_does_not_switch(self):
        model = configured_slot_model({
            "LLM_PROVIDER": "gemini", "LLM_FALLBACK_PROVIDER": "groq",
            "GROQ_API_KEY": "fake", "GEMINI_API_KEY": "fake",
        })
        with patch("app.agent.llm.httpx.post", return_value=httpx.Response(401)) as post:
            with self.assertRaises(GeminiError):
                model.extract("tomorrow")
            post.assert_called_once()
