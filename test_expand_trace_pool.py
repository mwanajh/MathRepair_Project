"""The expansion pool keeps one real trace per problem and does not label it."""

import unittest

from expand_trace_pool import TARGET_MIN, build_expansion_pool


class ExpansionTracePoolTest(unittest.TestCase):
    def setUp(self):
        self.pool = build_expansion_pool()
        self.evaluation = self.pool["evaluation"]
        self.candidates = self.pool["training_candidates"]

    def test_pool_counts_match_the_saved_records(self):
        self.assertEqual(
            self.pool["unique_real_problems"],
            len(self.evaluation) + len(self.candidates),
        )
        self.assertEqual(self.pool["evaluation_problems"], len(self.evaluation))
        self.assertEqual(self.pool["unlabeled_training_candidates"], len(self.candidates))
        self.assertGreater(self.pool["unique_real_problems"], 0)
        self.assertGreaterEqual(
            self.pool["unique_real_problems"],
            TARGET_MIN,
            "expansion pool is below the target of 200 unique problems",
        )
        self.assertEqual(
            self.pool["shortfall_to_target_min"],
            0,
            "expansion pool still reports a shortfall to the target of 200",
        )

    def test_problem_texts_do_not_cross_the_split(self):
        evaluation_problems = {item["problem"] for item in self.evaluation}
        candidate_problems = {item["problem"] for item in self.candidates}
        self.assertFalse(evaluation_problems & candidate_problems)
        self.assertEqual(len(evaluation_problems), len(self.evaluation))
        self.assertEqual(len(candidate_problems), len(self.candidates))

    def test_candidates_are_real_unlabeled_traces_without_the_reference(self):
        self.assertFalse(self.pool["reference_answer_copied"])
        self.assertFalse(self.pool["labels_assigned"])
        self.assertFalse(self.pool["math500_rerun"])
        for item in self.candidates:
            self.assertEqual(item["split"], "training_candidate")
            self.assertEqual(item["label_status"], "unreviewed")
            self.assertIsNone(item["trace_validity"])
            self.assertTrue(item["steps"])
            self.assertNotIn("reference_answer", item)
            self.assertNotIn("correct_answer", item)
            self.assertNotIn("mock", item["model"])


if __name__ == "__main__":
    unittest.main()
