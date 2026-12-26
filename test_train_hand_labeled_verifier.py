import json
import unittest
from pathlib import Path

from error_taxonomy import VALID_NO_REPAIR
from problem_splits import problem_key
from score_heldout_verifier import load_heldout_examples
from train_hand_labeled_verifier import (
    load_hand_labeled_examples,
    split_hand_labeled_examples,
    steps_to_trace,
)

LABELS_PATH = Path(__file__).resolve().parent / "expansion_trace_labels.json"


class HandLabeledVerifierTests(unittest.TestCase):
    def test_step_numbers_use_the_problem_as_node_n1(self):
        trace = steps_to_trace(["first", "second"])

        self.assertEqual([node["node_id"] for node in trace], ["n2", "n3"])
        self.assertEqual(trace[1]["depends_on"], ["n2"])

    def test_loader_keeps_the_22_evaluation_problems_out(self):
        examples, summary = load_hand_labeled_examples()
        labeled_count = len(json.loads(LABELS_PATH.read_text(encoding="utf-8"))["examples"])

        self.assertEqual(summary["example_count"], labeled_count)
        self.assertEqual(summary["evaluation_problems_held_out"], 22)
        self.assertEqual(len({problem_key(item["problem"]) for item in examples}), labeled_count)
        self.assertIn(VALID_NO_REPAIR, summary["error_type_counts"])
        self.assertIn("missing_assumption", summary["error_type_counts"])
        self.assertIn("dependency_error", summary["error_type_counts"])
        self.assertEqual(summary["absent_error_types"], [])

    def test_problem_split_is_disjoint_and_keeps_each_present_class(self):
        examples, _ = load_hand_labeled_examples()
        split = split_hand_labeled_examples(examples, seed=42)
        keys = [
            {problem_key(item["problem"]) for item in rows}
            for rows in split.values()
        ]

        self.assertEqual(len(keys[0] & keys[1]), 0)
        self.assertEqual(len(keys[0] & keys[2]), 0)
        self.assertEqual(len(keys[1] & keys[2]), 0)
        self.assertEqual(sum(len(rows) for rows in split.values()), len(examples))
        present = {item["error_type"] for item in examples}
        for rows in split.values():
            self.assertEqual({item["error_type"] for item in rows}, present)

    def test_heldout_examples_stay_outside_the_training_labels(self):
        training, _ = load_hand_labeled_examples()
        heldout = load_heldout_examples()
        training_keys = {problem_key(item["problem"]) for item in training}

        self.assertEqual(len(heldout), 22)
        self.assertEqual(len(training_keys & {problem_key(item["problem"]) for item in heldout}), 0)
        self.assertTrue(all(item["error_location"] for item in heldout))


if __name__ == "__main__":
    unittest.main()
