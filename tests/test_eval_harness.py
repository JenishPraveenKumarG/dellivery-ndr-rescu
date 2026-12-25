import json
import unittest

from scripts.eval_harness import DATA, evaluate


class ReplayTest(unittest.TestCase):
    def test_replay_all_outcomes_and_detect_wrong_slot(self):
        examples = {}
        with DATA.open(encoding="utf-8") as source:
            for row in map(json.loads, source):
                examples.setdefault(row["gold"]["action"], row)
        schedule = examples["reattempt"]
        wrong = dict(schedule, conversation_id="NEGATIVE", gold=dict(schedule["gold"], slot="invalid"))
        result = evaluate([*examples.values(), wrong])
        self.assertEqual(result["overall"]["all"]["total"], 10)
        address_id = examples["address_update"]["conversation_id"]
        self.assertEqual(result["address_reviews"], [address_id])
        self.assertCountEqual(result["failures"], [address_id, "NEGATIVE"])
        self.assertEqual(result["action"]["address_update"]["passed"], 0)
        self.assertEqual(result["action"]["reattempt"]["accuracy"], 50)

    def test_resume_preserves_wrong_outcome_and_retries_only_incomplete(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from app.agent.llm import SlotModelError
        from app.agent.orchestrator import ConversationError

        with DATA.open() as source:
            rows = [json.loads(next(source)) for _ in range(3)]

        def unavailable(*args):
            raise ConversationError(503, "Unavailable") from SlotModelError("busy", 90)

        with TemporaryDirectory() as folder, patch("scripts.eval_harness.run_case") as run:
            checkpoint = Path(folder) / "progress.json"
            run.side_effect = [True, False, ConversationError(503, "Unavailable")]
            report = evaluate(rows, checkpoint=checkpoint)
            self.assertEqual(report["incomplete"], [rows[2]["conversation_id"]])
            self.assertEqual(report["overall"]["all"]["accuracy"], 50)
            run.side_effect = unavailable
            self.assertEqual(evaluate(rows, checkpoint=checkpoint)["resumed"], 2)
            run.side_effect = [True]
            result = evaluate(rows, checkpoint=checkpoint)
            self.assertEqual(result["failures"], [rows[1]["conversation_id"]])
            self.assertEqual(run.call_count, 5)
