import inspect
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from acceptance_development import DEVELOPMENT_CASES
from natural_repair_acceptance import pairs_from_records, recount_saved_scores
from learned_verifier import load_examples, train_verifier
from math500_system_ablation import run_arm
from math_answer_scoring import answers_equivalent, extract_final_answer
from repair_acceptance import (
    tool_check_contradicts,
    ACCEPT_REPAIR,
    KEEP_ORIGINAL,
    AcceptanceSignals,
    LlmPairwiseJudge,
    LlmRepairQualityScorer,
    QualityGateSignals,
    SymbolicConsistencyJudge,
    accept_on_reliable_signals,
    compare_repair_states,
    conservative_accept,
    decide_repair,
    pairwise_prompt,
    parse_quality_score,
    prefers_repaired_trace,
    quality_prompt,
)


class RepairAcceptanceTests(unittest.TestCase):
    def test_gate_does_not_take_a_reference_answer(self):
        parameters = inspect.signature(compare_repair_states).parameters

        self.assertNotIn("answer", parameters)
        self.assertNotIn("reference_answer", parameters)
        self.assertNotIn("correct_answer", compare_repair_states.__code__.co_names)

    def test_text_repair_is_rejected_even_when_it_matches_a_known_answer(self):
        decision = compare_repair_states(
            "How many divisors does 196 have?",
            ["Compute", "Answer: 8"],
            ["Compute", "Answer: 9"],
        )

        self.assertFalse(decision.accepted)
        self.assertEqual(decision.original_verification_mode, "text_unverified")
        self.assertEqual(decision.repaired_verification_mode, "text_unverified")

    def test_verified_equation_repair_replaces_a_broken_chain(self):
        decision = compare_repair_states(
            "2(x + 3) = 14",
            ["2x + 3 = 14", "2x = 11", "x = 5.5"],
            ["2x + 6 = 14", "x = 4"],
        )

        self.assertTrue(decision.accepted)

    def test_still_wrong_equation_repair_is_rejected(self):
        decision = compare_repair_states(
            "2(x + 3) = 14",
            ["2x + 3 = 14", "x = 5.5"],
            ["2x + 6 = 14", "x = 5"],
        )

        self.assertFalse(decision.accepted)
        self.assertIn("symbolic error", decision.reason)

    def test_verified_original_is_kept(self):
        decision = compare_repair_states(
            "2(x + 3) = 14",
            ["2x + 6 = 14", "x = 4"],
            ["2(x + 3) = 14", "x = 4"],
        )

        self.assertFalse(decision.accepted)
        self.assertIn("already symbolically verified", decision.reason)

    def test_ablation_accepts_a_repair_the_reference_answer_contradicts(self):
        examples = load_examples(Path(__file__).with_name("typed_verifier_pilot.json"))
        full, _ = train_verifier(examples, seed=42, include_graph=True)
        no_graph, _ = train_verifier(examples, seed=42, include_graph=False)
        problem = {
            "benchmark_id": "algebra/local.json",
            "problem": "2(x + 3) = 14",
            "answer": "999",
            "subject": "Algebra",
            "level": 4,
        }
        baseline = {
            **problem,
            "status": "completed",
            "initial_steps": ["2x + 3 = 14", "2x = 11", "x = 5.5"],
            "raw_response": "",
        }

        class AlgebraRepair:
            def __init__(self, seed, completion_cap):
                self.last_repair_raw_response = ""
                self.last_repair_metadata = {"prompt_eval_count": 2, "eval_count": 2}

            def repair_text(self, problem, valid_prefix, bad_step, error_type, attempt_index):
                return ["2x + 6 = 14", "x = 4"]

        with TemporaryDirectory() as directory:
            arm = run_arm(
                "full_mathrepair",
                [problem],
                {problem["benchmark_id"]: baseline},
                full,
                no_graph,
                "fake",
                Path(directory) / "arm.jsonl",
                seed=42,
                temperature=0.0,
                timeout_seconds=1,
                max_output_tokens=32,
                budget=None,
                model_factory=AlgebraRepair,
            )

        result = arm["results"][0]
        self.assertTrue(result["repair_accepted"])
        self.assertEqual(result["final_answer"], "4")
        self.assertFalse(result["final_answer_correct"])


def _signals(**overrides):
    values = {
        "original_verifier_score": 0.40,
        "repaired_verifier_score": 0.70,
        "tool_check_contradicts": False,
        "pairwise_prefers_repair": True,
        "trigger_verifier_name": "process_verifier",
        "judge_name": "pairwise_judge",
    }
    values.update(overrides)
    return AcceptanceSignals(**values)


class ConservativeGateTests(unittest.TestCase):
    def test_gate_does_not_take_a_reference_answer(self):
        parameters = inspect.signature(conservative_accept).parameters

        self.assertNotIn("reference_answer", parameters)
        self.assertNotIn("correct_answer", conservative_accept.__code__.co_names)

    def test_three_clear_signals_accept_the_repair(self):
        decision = conservative_accept(_signals())

        self.assertEqual(decision.decision, ACCEPT_REPAIR)
        self.assertTrue(decision.accepted)

    def test_a_small_score_gain_keeps_the_original(self):
        decision = conservative_accept(_signals(repaired_verifier_score=0.45))

        self.assertEqual(decision.decision, KEEP_ORIGINAL)
        self.assertIn("does not improve clearly", decision.reason)

    def test_a_tool_contradiction_keeps_the_original(self):
        decision = conservative_accept(_signals(tool_check_contradicts=True))

        self.assertEqual(decision.decision, KEEP_ORIGINAL)
        self.assertIn("contradicts", decision.reason)

    def test_a_judge_that_does_not_prefer_the_repair_keeps_the_original(self):
        decision = conservative_accept(_signals(pairwise_prefers_repair=False))

        self.assertEqual(decision.decision, KEEP_ORIGINAL)

    def test_the_trigger_verifier_cannot_approve_its_own_repair(self):
        decision = conservative_accept(
            _signals(trigger_verifier_name="tfidf", judge_name="tfidf")
        )

        self.assertEqual(decision.decision, KEEP_ORIGINAL)
        self.assertIn("cannot approve", decision.reason)


def _quality(**overrides) -> QualityGateSignals:
    values = {
        "original_quality": 0.40,
        "repaired_quality": 0.70,
        "tool_check_contradicts": False,
        "verified_symbolic_correction": False,
        "pairwise_prefers_repair": False,
        "scorer_name": "llm_repair_quality_verifier",
        "judge_name": "independent_llm_judge",
    }
    values.update(overrides)
    return QualityGateSignals(**values)


class QualityGateTests(unittest.TestCase):
    def test_gate_does_not_take_a_reference_answer(self):
        parameters = inspect.signature(accept_on_reliable_signals).parameters

        self.assertNotIn("reference_answer", parameters)
        self.assertNotIn("correct_answer", accept_on_reliable_signals.__code__.co_names)

    def test_a_verified_symbolic_correction_survives_a_weak_judge(self):
        decision = accept_on_reliable_signals(
            _quality(
                original_quality=0.55,
                repaired_quality=0.56,
                verified_symbolic_correction=True,
                pairwise_prefers_repair=False,
            )
        )

        self.assertEqual(decision.decision, ACCEPT_REPAIR)

    def test_a_tool_contradiction_blocks_a_symbolic_flag(self):
        decision = accept_on_reliable_signals(
            _quality(tool_check_contradicts=True, verified_symbolic_correction=True)
        )

        self.assertEqual(decision.decision, KEEP_ORIGINAL)
        self.assertIn("contradicts", decision.reason)

    def test_a_clear_quality_gain_accepts_without_the_judge(self):
        decision = accept_on_reliable_signals(_quality(pairwise_prefers_repair=False))

        self.assertEqual(decision.decision, ACCEPT_REPAIR)

    def test_a_small_quality_gain_keeps_the_original(self):
        decision = accept_on_reliable_signals(_quality(repaired_quality=0.45))

        self.assertEqual(decision.decision, KEEP_ORIGINAL)
        self.assertIn("does not improve clearly", decision.reason)

    def test_a_missing_quality_score_keeps_the_original(self):
        decision = accept_on_reliable_signals(_quality(repaired_quality=None))

        self.assertEqual(decision.decision, KEEP_ORIGINAL)
        self.assertIn("missing", decision.reason)

    def test_the_scorer_cannot_also_be_the_judge(self):
        decision = accept_on_reliable_signals(
            _quality(scorer_name="same", judge_name="same")
        )

        self.assertEqual(decision.decision, KEEP_ORIGINAL)
        self.assertIn("cannot also be", decision.reason)

    def test_quality_parser_reads_one_score_and_refuses_prose(self):
        self.assertEqual(parse_quality_score("0.80"), 0.80)
        self.assertEqual(parse_quality_score("1"), 1.0)
        self.assertEqual(
            parse_quality_score("Step 2 adds instead of subtracting.\nSCORE: 0.25"),
            0.25,
        )
        self.assertIsNone(parse_quality_score("0.2 and also 0.9"))
        self.assertIsNone(parse_quality_score("SCORE: 0.2\nSCORE: 0.9"))
        self.assertIsNone(parse_quality_score("ACCEPT_REPAIR"))
        self.assertIsNone(parse_quality_score("1.4"))
        self.assertIsNone(parse_quality_score("SCORE: 1.4"))
        self.assertIsNone(parse_quality_score("OK\nScore: 0.00"))
        self.assertEqual(parse_quality_score("OK\nScore: 1.00"), 1.0)
        self.assertEqual(parse_quality_score("ERROR\nScore: 0.00"), 0.0)
        self.assertIsNone(parse_quality_score("ERROR\nScore: 1"))

    def test_quality_prompt_has_no_reference_slot(self):
        prompt = quality_prompt("2(x + 3) = 14", ["x = 5.5"])
        seen = []

        def complete(text: str) -> str:
            seen.append(text)
            return "0.25"

        scorer = LlmRepairQualityScorer(complete)

        self.assertEqual(scorer.score("2(x + 3) = 14", ["x = 5.5"]), 0.25)
        self.assertEqual(scorer.score("2(x + 3) = 14", ["x = 5.5"]), 0.25)
        self.assertEqual(len(seen), 1)
        self.assertNotIn("reference", prompt.lower())
        self.assertNotIn("999", seen[0])


def _score(problem: str, steps: list[str]) -> dict[str, object]:
    last = steps[-1] if steps else ""
    confidence = 0.20 if last.strip() == "x = 4" else 0.80
    return {"location_confidence": confidence}


class ConnectedGateTests(unittest.TestCase):
    def test_decision_does_not_read_a_reference_answer(self):
        parameters = inspect.signature(decide_repair).parameters
        judge_parameters = inspect.signature(
            SymbolicConsistencyJudge.prefers_repair
        ).parameters

        self.assertNotIn("reference_answer", parameters)
        self.assertNotIn("reference_answer", judge_parameters)

    def test_a_symbolic_repair_with_a_clear_score_gain_is_accepted(self):
        decision = decide_repair(
            "2(x + 3) = 14",
            ["2x + 3 = 14", "2x = 11", "x = 5.5"],
            ["2x + 6 = 14", "x = 4"],
            _score,
            SymbolicConsistencyJudge(),
        )

        self.assertEqual(decision.decision, ACCEPT_REPAIR)

    def test_a_wrong_symbolic_repair_of_a_correct_trace_is_kept(self):
        decision = decide_repair(
            "2(x + 3) = 14",
            ["2x + 6 = 14", "x = 4"],
            ["2x + 3 = 14", "x = 5.5"],
            _score,
            SymbolicConsistencyJudge(),
        )

        self.assertEqual(decision.decision, KEEP_ORIGINAL)

    def test_an_unclear_judge_does_not_prefer_the_repair(self):
        self.assertFalse(prefers_repaired_trace("I think the new one is better"))
        self.assertFalse(prefers_repaired_trace("ACCEPT_REPAIR but also KEEP_ORIGINAL"))
        self.assertTrue(prefers_repaired_trace("ACCEPT_REPAIR"))

    def test_llm_judge_prompt_has_no_reference_slot(self):
        prompt = pairwise_prompt("2(x + 3) = 14", ["x = 5.5"], ["x = 4"])

        self.assertNotIn("reference", prompt.lower())
        self.assertNotIn("999", prompt)
        decision = decide_repair(
            "2(x + 3) = 14",
            ["2x + 3 = 14", "2x = 11", "x = 5.5"],
            ["2x + 6 = 14", "x = 4"],
            _score,
            LlmPairwiseJudge(lambda prompt: "ACCEPT_REPAIR"),
        )
        self.assertEqual(decision.decision, ACCEPT_REPAIR)

    def test_an_open_ended_text_repair_is_kept(self):
        decision = decide_repair(
            "How many divisors does 196 have?",
            ["The number of divisors is 9"],
            ["The number of divisors is 8"],
            _score,
            SymbolicConsistencyJudge(),
        )

        self.assertEqual(decision.decision, KEEP_ORIGINAL)


class LabeledDevelopmentSetTests(unittest.TestCase):
    def test_pairs_contain_successful_and_harmful_repairs(self):
        judge = SymbolicConsistencyJudge()
        outcomes = {"symbolic": set(), "text": set()}

        self.assertGreaterEqual(len(DEVELOPMENT_CASES), 20)
        for case in DEVELOPMENT_CASES:
            original = list(case["original_steps"])
            repaired = list(case["repaired_steps"])
            reference = str(case["reference_answer"])
            initial_correct = answers_equivalent(reference, extract_final_answer(original))
            repaired_correct = answers_equivalent(reference, extract_final_answer(repaired))
            if initial_correct and not repaired_correct:
                outcome = "harmful"
            elif (not initial_correct) and repaired_correct:
                outcome = "successful"
            else:
                outcome = "unsuccessful"
            expected_suffix = {"successful": "fix", "harmful": "harm", "unsuccessful": "still"}
            self.assertTrue(case["case_id"].endswith(expected_suffix[outcome]))
            outcomes[case["family"]].add(outcome)
            verified = judge.prefers_repair(case["problem"], original, repaired)
            contradicts = tool_check_contradicts(case["problem"], repaired)
            if case["family"] == "symbolic" and outcome == "successful":
                self.assertTrue(verified)
                self.assertFalse(contradicts)
            if case["family"] == "symbolic" and outcome != "successful":
                self.assertFalse(verified)
                self.assertTrue(contradicts)
            if case["family"] == "text":
                self.assertFalse(verified)
                self.assertFalse(contradicts)

        self.assertEqual(outcomes["symbolic"], {"successful", "harmful", "unsuccessful"})
        self.assertEqual(outcomes["text"], {"successful", "harmful", "unsuccessful"})


class NaturalRepairPairTests(unittest.TestCase):
    def test_saved_rows_become_pairs_without_putting_the_reference_in_the_steps(self):
        pairs = pairs_from_records(
            [
                {
                    "benchmark_id": "test/algebra/1.json",
                    "problem": "Solve x.",
                    "reference_answer": "999",
                    "initial_steps": ["x = 1"],
                    "final_steps": ["x = 1"],
                },
                {
                    "benchmark_id": "test/algebra/2.json",
                    "problem": "Solve y.",
                    "reference_answer": "4",
                    "initial_steps": ["y = 3"],
                    "final_steps": ["y = 4"],
                },
            ],
            "clean",
        )

        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["case_id"], "clean:test/algebra/2.json")
        self.assertNotIn("999", pairs[0]["original_steps"])
        self.assertNotIn("999", pairs[0]["repaired_steps"])
        self.assertEqual(pairs[0]["reference_answer"], "4")

    def test_ok_with_a_zero_score_does_not_accept_the_repair(self):
        report = {
            "quality_scorer": "llm_repair_quality_verifier",
            "cases": [
                {
                    "case_id": "example",
                    "original_quality_response": "OK\nScore: 0.00",
                    "repaired_quality_response": "OK\nScore: 1.00",
                    "tool_check_contradicts": False,
                    "verified_symbolic_correction": False,
                    "initial_correct": False,
                    "repair_outcome": "unsuccessful",
                }
            ],
        }

        recounted = recount_saved_scores(report)

        self.assertEqual(recounted["accepted_count"], 0)
        self.assertIsNone(recounted["cases"][0]["original_quality"])
        self.assertEqual(recounted["cases"][0]["decision"], KEEP_ORIGINAL)


if __name__ == "__main__":
    unittest.main()
