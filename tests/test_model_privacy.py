import json
import unittest
from datetime import date
from unittest.mock import Mock, patch

from app.agent import dialogue, parser
from app.safety.model_input import redact_reply


class ModelPrivacyTest(unittest.TestCase):
    def test_spelling_variants_reach_interpreter_without_private_context(self):
        model = Mock()
        for text, expected in [
            ("tomowwor", "tomowwor"), ("tommorrow evening", "tommorrow evening"), ("tommorow evning", "tommorow evning"),
            ("yesss!", "yesss"), ("ys", "ys"), ("my name is Tomowwor", ""),
            ("yesss@example.org", ""), ("ys 9876543210", ""),
        ]:
            with self.subTest(text=text):
                dialogue.interpret(model, text, "CUSTOMER_NOT_REACHABLE", "open", date.today(), None)
                payload = json.loads(model.structured.call_args.args[0])
                self.assertEqual(payload["schedule"] or payload["words"], expected)
        for text in ("yes?", "yesss but no", "ys tomorrow", "ys 123", "no"):
            self.assertFalse(dialogue.standalone_agreement(text))

    def test_both_model_paths(self):
        text = "My name is Sunday, yes@example.org, +91 98765 43210, tomorrow evening"
        model = Mock()
        dialogue.interpret(model, text, "CUSTOMER_NOT_REACHABLE", "open", date.today(), None)
        content = json.loads(model.structured.call_args.args[0])
        self.assertEqual(content["words"], "tomorrow evening")
        self.assertEqual(content["schedule"], "tomorrow evening")
        model.extract.return_value = None
        parser.parse_slot(text, date.today(), model)
        model.extract.assert_called_once_with("tomorrow evening", today=date.today())

    def test_multilingual_scheduling_only_projects_known_words(self):
        for text, expected in [
            ("kal delivery karo please", "kal"),
            ("Haan chahiye. parso subah mein aa jao bhaiya", "parso subah"),
            ("Sorry phone band tha. kal shaam ko bhej do", "kal shaam"),
            ("माफ़ कीजिए, फ़ोन बंद था। कल शाम को भेज दीजिए।", "कल शाम"),
            ("రేపు మధ్యాహ్నం", "రేపు మధ్యాహ్నం"),
            ("ನಾಳೆ ಸಂಜೆ", "ನಾಳೆ ಸಂಜೆ"),
        ]:
            self.assertEqual(parser.scheduling_projection(redact_reply(text)), expected)

    def test_address_and_names(self):
        for value in ["address: 12 Morning Road", "600001", "मेरा नाम कल", "mera naam Kal Shaam", "address: parso subah road", "என் பெயர் இன்று",
                      "yes@example.com", "9876543210", "Barack Obama"]:
            with self.subTest(value=value):
                self.assertFalse(redact_reply(value).strip())

    @patch("app.safety.model_input.analyzer", side_effect=RuntimeError)
    def test_detector_failure(self, _):
        self.assertEqual(redact_reply("My name is Sunday"), "")
