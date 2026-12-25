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
        self.assertEqual(result["failures"], ["NEGATIVE"])
        self.assertEqual(result["action"]["reattempt"]["accuracy"], 50)
