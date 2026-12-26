"""Checks for the 28 hand labels converted into a structured dataset."""

import json
import unittest
from collections import Counter
from pathlib import Path

from error_taxonomy import ERROR_TYPE_CODES, VALID_NO_REPAIR


DATASET_PATH = Path(__file__).resolve().parent / "manual_repair_label_dataset.json"
REQUIRED_FIELDS = (
    "case_id",
    "source",
    "benchmark_id",
    "trace_validity",
    "first_error_step",
    "first_error_location",
    "error_type",
    "repair_correctness",
    "acceptance_decision",
    "evidence",
)
ALLOWED_ERROR_TYPES = set(ERROR_TYPE_CODES) | {VALID_NO_REPAIR}


def load_dataset():
    return json.loads(DATASET_PATH.read_text(encoding="utf-8"))


class ManualRepairLabelDatasetTest(unittest.TestCase):
    def setUp(self):
        self.dataset = load_dataset()
        self.examples = self.dataset["examples"]

    def test_dataset_has_the_twenty_eight_saved_pairs(self):
        self.assertEqual(len(self.examples), 28)
        self.assertEqual(len({item["case_id"] for item in self.examples}), 28)
        self.assertFalse(self.dataset["reference_answer_used_as_label"])
        self.assertFalse(self.dataset["gate_changed"])
        self.assertFalse(self.dataset["math500_rerun"])

    def test_every_record_has_the_requested_fields(self):
        for item in self.examples:
            for field in REQUIRED_FIELDS:
                self.assertIn(field, item)
            self.assertNotIn("reference_answer", item)
            self.assertIn(item["trace_validity"], {"valid", "invalid"})
            self.assertIn(item["repair_correctness"], {"complete", "partial", "incorrect"})
            self.assertIn(item["acceptance_decision"], {"accepted", "rejected"})
            self.assertIn(item["error_type"], ALLOWED_ERROR_TYPES)
            self.assertTrue(item["evidence"].strip())

    def test_valid_traces_have_no_error_and_invalid_traces_have_one(self):
        for item in self.examples:
            if item["trace_validity"] == "valid":
                self.assertEqual(item["error_type"], VALID_NO_REPAIR)
                self.assertIsNone(item["first_error_step"])
                self.assertIsNone(item["first_error_location"])
            else:
                self.assertNotEqual(item["error_type"], VALID_NO_REPAIR)
                self.assertGreaterEqual(item["first_error_step"], 1)
                self.assertEqual(
                    item["first_error_location"],
                    f"n{item['first_error_step'] + 1}",
                )

    def test_no_repair_is_a_complete_success(self):
        self.assertEqual(
            Counter(item["repair_correctness"] for item in self.examples),
            Counter({"incorrect": 26, "partial": 2, "complete": 0}),
        )

    def test_the_only_accepted_repairs_are_partial_copies_of_one_problem(self):
        accepted = [
            item for item in self.examples if item["acceptance_decision"] == "accepted"
        ]
        self.assertEqual(
            [item["case_id"] for item in accepted],
            [
                "clean:test/counting_and_probability/1014.json",
                "guarded:test/counting_and_probability/1014.json",
            ],
        )
        self.assertTrue(all(item["repair_correctness"] == "partial" for item in accepted))
        self.assertEqual(len({item["benchmark_id"] for item in accepted}), 1)

    def test_repeated_problems_are_visible_for_the_independence_check(self):
        groups = Counter(item["benchmark_id"] for item in self.examples)
        self.assertEqual(len(groups), 22)
        self.assertEqual(groups["test/counting_and_probability/119.json"], 3)
        self.assertEqual(groups["test/counting_and_probability/1014.json"], 2)
        self.assertEqual(
            sum(1 for item in self.examples if item["trace_validity"] == "valid"),
            4,
        )


if __name__ == "__main__":
    unittest.main()
