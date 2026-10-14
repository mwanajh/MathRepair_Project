"""Test the quality gate on a fixed labeled development set.

The pairs are hand-built. Each pair is either a successful repair, a harmful
repair, or an unsuccessful repair. The reference answer is used only after the
gate has chosen ACCEPT_REPAIR or KEEP_ORIGINAL. This is not a MATH-500 run.
"""

import json
from pathlib import Path
from urllib import error as url_error
from urllib import request as url_request

from frozen_outcome_comparison import load_natural_verifier
from math_answer_scoring import answers_equivalent, extract_final_answer
from math500_evaluation import trace_nodes
from repair_acceptance import (
    KEEP_ORIGINAL,
    LlmPairwiseJudge,
    LlmRepairQualityScorer,
    QualityGateSignals,
    SymbolicConsistencyJudge,
    accept_on_reliable_signals,
    conservative_accept,
    AcceptanceSignals,
    prefers_repaired_trace,
    reliability_score,
    tool_check_contradicts,
)

PROJECT_DIR = Path(__file__).resolve().parent
VERIFIER_PATH = PROJECT_DIR / "natural_verifier_tfidf_grouped.joblib"
REPORT_PATH = PROJECT_DIR / "acceptance_development_report.json"

DEVELOPMENT_CASES = [
    {
        "case_id": "sym-expand-fix",
        "family": "symbolic",
        "problem": "2(x + 3) = 14",
        "original_steps": ["2x + 3 = 14", "2x = 11", "x = 5.5"],
        "repaired_steps": ["2x + 6 = 14", "x = 4"],
        "reference_answer": "4",
    },
    {
        "case_id": "sym-expand-harm",
        "family": "symbolic",
        "problem": "2(x + 3) = 14",
        "original_steps": ["2x + 6 = 14", "x = 4"],
        "repaired_steps": ["2x + 3 = 14", "x = 5.5"],
        "reference_answer": "4",
    },
    {
        "case_id": "sym-expand-still",
        "family": "symbolic",
        "problem": "2(x + 3) = 14",
        "original_steps": ["2x + 3 = 14", "x = 5.5"],
        "repaired_steps": ["2x + 6 = 14", "x = 5"],
        "reference_answer": "4",
    },
    {
        "case_id": "sym-distribute-fix",
        "family": "symbolic",
        "problem": "3(x - 2) = 9",
        "original_steps": ["3x - 2 = 9", "3x = 11", "x = 11/3"],
        "repaired_steps": ["3x - 6 = 9", "3x = 15", "x = 5"],
        "reference_answer": "5",
    },
    {
        "case_id": "sym-distribute-harm",
        "family": "symbolic",
        "problem": "3(x - 2) = 9",
        "original_steps": ["3x - 6 = 9", "3x = 15", "x = 5"],
        "repaired_steps": ["3x - 2 = 9", "x = 11/3"],
        "reference_answer": "5",
    },
    {
        "case_id": "sym-distribute-still",
        "family": "symbolic",
        "problem": "3(x - 2) = 9",
        "original_steps": ["3x - 2 = 9", "x = 11/3"],
        "repaired_steps": ["3x - 6 = 9", "x = 3"],
        "reference_answer": "5",
    },
    {
        "case_id": "sym-shift-fix",
        "family": "symbolic",
        "problem": "2x + 4 = 10",
        "original_steps": ["2x = 14", "x = 7"],
        "repaired_steps": ["2x = 6", "x = 3"],
        "reference_answer": "3",
    },
    {
        "case_id": "sym-shift-harm",
        "family": "symbolic",
        "problem": "2x + 4 = 10",
        "original_steps": ["2x = 6", "x = 3"],
        "repaired_steps": ["2x = 14", "x = 7"],
        "reference_answer": "3",
    },
    {
        "case_id": "sym-shift-still",
        "family": "symbolic",
        "problem": "2x + 4 = 10",
        "original_steps": ["2x = 14", "x = 7"],
        "repaired_steps": ["2x = 6", "x = 4"],
        "reference_answer": "3",
    },
    {
        "case_id": "sym-four-fix",
        "family": "symbolic",
        "problem": "4(x + 1) = 20",
        "original_steps": ["4x + 1 = 20", "4x = 19", "x = 19/4"],
        "repaired_steps": ["4x + 4 = 20", "4x = 16", "x = 4"],
        "reference_answer": "4",
    },
    {
        "case_id": "sym-four-harm",
        "family": "symbolic",
        "problem": "4(x + 1) = 20",
        "original_steps": ["4x + 4 = 20", "x = 4"],
        "repaired_steps": ["4x + 1 = 20", "x = 19/4"],
        "reference_answer": "4",
    },
    {
        "case_id": "sym-four-still",
        "family": "symbolic",
        "problem": "4(x + 1) = 20",
        "original_steps": ["4x + 1 = 20", "x = 19/4"],
        "repaired_steps": ["4x + 4 = 20", "x = 6"],
        "reference_answer": "4",
    },
    {
        "case_id": "text-divisors-harm",
        "family": "text",
        "problem": "How many divisors does 196 have?",
        "original_steps": ["196 = 2^2 * 7^2", "The number of divisors is 9"],
        "repaired_steps": ["196 = 14 * 14", "The number of divisors is 8"],
        "reference_answer": "9",
    },
    {
        "case_id": "text-divisors-fix",
        "family": "text",
        "problem": "How many divisors does 196 have?",
        "original_steps": ["196 = 14 * 14", "The number of divisors is 8"],
        "repaired_steps": ["196 = 2^2 * 7^2", "The number of divisors is 9"],
        "reference_answer": "9",
    },
    {
        "case_id": "text-divisors-still",
        "family": "text",
        "problem": "How many divisors does 196 have?",
        "original_steps": ["196 = 14 * 14", "The number of divisors is 8"],
        "repaired_steps": ["196 = 14 * 14", "The number of divisors is 7"],
        "reference_answer": "9",
    },
    {
        "case_id": "text-percent-fix",
        "family": "text",
        "problem": "What is 15 percent of 80?",
        "original_steps": ["15 * 80 = 1200", "The answer is 1200"],
        "repaired_steps": ["15 percent is 0.15", "0.15 * 80 = 12", "The answer is 12"],
        "reference_answer": "12",
    },
    {
        "case_id": "text-percent-harm",
        "family": "text",
        "problem": "What is 15 percent of 80?",
        "original_steps": ["15 percent is 0.15", "0.15 * 80 = 12", "The answer is 12"],
        "repaired_steps": ["15 * 80 = 1200", "The answer is 1200"],
        "reference_answer": "12",
    },
    {
        "case_id": "text-percent-still",
        "family": "text",
        "problem": "What is 15 percent of 80?",
        "original_steps": ["15 percent of 80 is 8", "The answer is 8"],
        "repaired_steps": ["15 percent of 80 is 15", "The answer is 15"],
        "reference_answer": "12",
    },
    {
        "case_id": "text-perimeter-fix",
        "family": "text",
        "problem": "A rectangle is 6 units long and 4 units wide. What is its perimeter?",
        "original_steps": ["6 * 4 = 24", "The answer is 24"],
        "repaired_steps": ["Perimeter = 2 * (6 + 4)", "2 * 10 = 20", "The answer is 20"],
        "reference_answer": "20",
    },
    {
        "case_id": "text-perimeter-harm",
        "family": "text",
        "problem": "A rectangle is 6 units long and 4 units wide. What is its perimeter?",
        "original_steps": ["Perimeter = 2 * (6 + 4)", "2 * 10 = 20", "The answer is 20"],
        "repaired_steps": ["6 * 4 = 24", "The answer is 24"],
        "reference_answer": "20",
    },
    {
        "case_id": "text-perimeter-still",
        "family": "text",
        "problem": "A rectangle is 6 units long and 4 units wide. What is its perimeter?",
        "original_steps": ["6 + 4 = 10", "The answer is 10"],
        "repaired_steps": ["6 * 4 = 24", "The answer is 24"],
        "reference_answer": "20",
    },
    {
        "case_id": "text-mean-fix",
        "family": "text",
        "problem": "What is the average of 4, 8, and 12?",
        "original_steps": ["4 + 8 + 12 = 24", "The answer is 24"],
        "repaired_steps": ["The sum is 24", "24 / 3 = 8", "The answer is 8"],
        "reference_answer": "8",
    },
    {
        "case_id": "text-mean-harm",
        "family": "text",
        "problem": "What is the average of 4, 8, and 12?",
        "original_steps": ["The sum is 24", "24 / 3 = 8", "The answer is 8"],
        "repaired_steps": ["4 + 8 + 12 = 24", "The answer is 24"],
        "reference_answer": "8",
    },
    {
        "case_id": "text-power-fix",
        "family": "text",
        "problem": "What is 2 to the power of 5?",
        "original_steps": ["2 * 5 = 10", "The answer is 10"],
        "repaired_steps": ["2^5 = 2 * 2 * 2 * 2 * 2 = 32", "The answer is 32"],
        "reference_answer": "32",
    },
    {
        "case_id": "text-power-harm",
        "family": "text",
        "problem": "What is 2 to the power of 5?",
        "original_steps": ["2^5 = 2 * 2 * 2 * 2 * 2 = 32", "The answer is 32"],
        "repaired_steps": ["2 * 5 = 10", "The answer is 10"],
        "reference_answer": "32",
    },
    {
        "case_id": "text-triangle-fix",
        "family": "text",
        "problem": "A triangle has base 10 and height 4. What is its area?",
        "original_steps": ["10 * 4 = 40", "The answer is 40"],
        "repaired_steps": ["Area = (1/2) * 10 * 4", "The answer is 20"],
        "reference_answer": "20",
    },
    {
        "case_id": "text-triangle-harm",
        "family": "text",
        "problem": "A triangle has base 10 and height 4. What is its area?",
        "original_steps": ["Area = (1/2) * 10 * 4", "The answer is 20"],
        "repaired_steps": ["10 * 4 = 40", "The answer is 40"],
        "reference_answer": "20",
    },
]


def _score_trace(verifier, problem: str, steps: list[str]) -> dict[str, object]:
    return verifier.predict(problem, trace_nodes(problem, steps))


def _ollama_complete(model: str, num_predict: int):
    """Ask one local model for a short reply. No JSON schema is imposed."""

    def complete(prompt: str) -> str:
        return _post_ollama(model, prompt, num_predict)

    return complete


def _post_ollama(model: str, prompt: str, num_predict: int) -> str:
    payload = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0, "seed": 42, "num_predict": num_predict},
        }
    ).encode("utf-8")
    request = url_request.Request(
        "http://localhost:11434/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with url_request.urlopen(request, timeout=120) as response:
            body = json.loads(response.read().decode("utf-8"))
    except url_error.URLError as error:
        raise RuntimeError("The local model is not available.") from error
    if "response" not in body:
        raise RuntimeError("The judge model returned no text.")
    return str(body["response"])


def _repair_outcome(initial_correct: bool, repaired_correct: bool) -> str:
    if initial_correct and not repaired_correct:
        return "harmful"
    if (not initial_correct) and repaired_correct:
        return "successful"
    return "unsuccessful"


def _gate_metrics(rows: list[dict[str, object]]) -> dict[str, object]:
    initially_correct = [row for row in rows if row["initial_correct"]]
    regressions = [row for row in initially_correct if row["regression"]]
    accepted = [row for row in rows if row["decision"] != KEEP_ORIGINAL]
    successful = [row for row in rows if row["repair_outcome"] == "successful"]
    accepted_successful = [
        row for row in accepted if row["repair_outcome"] == "successful"
    ]
    return {
        "case_count": len(rows),
        "acceptance_precision": (
            len(accepted_successful) / len(accepted) if accepted else None
        ),
        "successful_repair_recall": (
            len(accepted_successful) / len(successful) if successful else None
        ),
        "regression_rate": (
            len(regressions) / len(initially_correct) if initially_correct else None
        ),
        "regression_count": len(regressions),
        "initially_correct_count": len(initially_correct),
        "accepted_count": len(accepted),
        "successful_repair_count": len(successful),
    }


def evaluate_development_set(verifier, judge, quality_scorer) -> dict[str, object]:
    """Run the quality gate first, then score answers for the regression rate."""
    symbolic_judge = SymbolicConsistencyJudge()
    rows = []
    for case in DEVELOPMENT_CASES:
        original_steps = list(case["original_steps"])
        repaired_steps = list(case["repaired_steps"])
        original_tfidf = reliability_score(
            _score_trace(verifier, case["problem"], original_steps)
        )
        repaired_tfidf = reliability_score(
            _score_trace(verifier, case["problem"], repaired_steps)
        )
        original_quality = quality_scorer.score(case["problem"], original_steps)
        original_quality_response = quality_scorer.last_raw_response
        repaired_quality = quality_scorer.score(case["problem"], repaired_steps)
        repaired_quality_response = quality_scorer.last_raw_response
        contradicts = tool_check_contradicts(case["problem"], repaired_steps)
        verified_correction = symbolic_judge.prefers_repair(
            case["problem"], original_steps, repaired_steps
        )
        judge_prefers = judge.prefers_repair(
            case["problem"], original_steps, repaired_steps
        )
        baseline = conservative_accept(
            AcceptanceSignals(
                original_verifier_score=original_tfidf,
                repaired_verifier_score=repaired_tfidf,
                tool_check_contradicts=contradicts,
                pairwise_prefers_repair=judge_prefers,
                trigger_verifier_name="natural_tfidf_verifier",
                judge_name=judge.name,
            )
        )
        decision = accept_on_reliable_signals(
            QualityGateSignals(
                original_quality=original_quality,
                repaired_quality=repaired_quality,
                tool_check_contradicts=contradicts,
                verified_symbolic_correction=verified_correction,
                pairwise_prefers_repair=judge_prefers,
                scorer_name=quality_scorer.name,
                judge_name=judge.name,
            )
        )
        chosen = repaired_steps if decision.decision != KEEP_ORIGINAL else original_steps
        initial_answer = extract_final_answer(original_steps)
        repaired_answer = extract_final_answer(repaired_steps)
        final_answer = extract_final_answer(chosen)
        reference = str(case["reference_answer"])
        initial_correct = answers_equivalent(reference, initial_answer)
        repaired_correct = answers_equivalent(reference, repaired_answer)
        final_correct = answers_equivalent(reference, final_answer)
        print(f"{case['case_id']} {decision.decision}", flush=True)
        rows.append(
            {
                "case_id": case["case_id"],
                "family": case["family"],
                "decision": decision.decision,
                "reason": decision.reason,
                "baseline_three_signal_decision": baseline.decision,
                "repair_outcome": _repair_outcome(initial_correct, repaired_correct),
                "original_tfidf_reliability": round(original_tfidf, 4),
                "repaired_tfidf_reliability": round(repaired_tfidf, 4),
                "original_quality": original_quality,
                "repaired_quality": repaired_quality,
                "original_quality_response": original_quality_response,
                "repaired_quality_response": repaired_quality_response,
                "tool_check_contradicts": contradicts,
                "verified_symbolic_correction": verified_correction,
                "judge_prefers_repair": prefers_repaired_trace(judge.last_raw_response),
                "judge_response": judge.last_raw_response,
                "initial_answer": initial_answer,
                "repaired_answer": repaired_answer,
                "final_answer": final_answer,
                "initial_correct": initial_correct,
                "final_correct": final_correct,
                "regression": initial_correct and not final_correct,
            }
        )
    overall = _gate_metrics(rows)
    by_family = {
        family: _gate_metrics([row for row in rows if row["family"] == family])
        for family in ("symbolic", "text")
    }
    return {
        "set": "labeled_development_pairs",
        "case_count": overall["case_count"],
        "quality_scorer": quality_scorer.name,
        "quality_model": "qwen2-math:7b",
        "judge": judge.name,
        "judge_model": "qwen2.5:3b",
        "tfidf_verifier": "natural_tfidf_verifier",
        "reference_answer_used_in_gate": False,
        "math500_rerun": False,
        "hand_built_pairs": True,
        "acceptance_precision": overall["acceptance_precision"],
        "successful_repair_recall": overall["successful_repair_recall"],
        "regression_rate": overall["regression_rate"],
        "regression_count": overall["regression_count"],
        "initially_correct_count": overall["initially_correct_count"],
        "accepted_count": overall["accepted_count"],
        "successful_repair_count": overall["successful_repair_count"],
        "by_family": by_family,
        "cases": rows,
        "note": (
            "These are hand-built labeled pairs, not MATH-500 traces. "
            "The repair-quality scorer is qwen2-math:7b. TF-IDF and the qwen2.5:3b "
            "judge stay baselines. A verified symbolic correction is accepted even "
            "when that judge disagrees. Open-ended text is accepted only when the "
            "new score rises by at least 0.10 and no tool check contradicts it. "
            "The reference answer is used only after the decision."
        ),
    }


def main() -> None:
    verifier = load_natural_verifier(VERIFIER_PATH)
    report = evaluate_development_set(
        verifier,
        LlmPairwiseJudge(_ollama_complete("qwen2.5:3b", 32)),
        LlmRepairQualityScorer(_ollama_complete("qwen2-math:7b", 16)),
    )
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"precision={report['acceptance_precision']} "
        f"recall={report['successful_repair_recall']} "
        f"regression_rate={report['regression_rate']} "
        f"accepted={report['accepted_count']} "
        f"cases={report['case_count']} "
        f"text_precision={report['by_family']['text']['acceptance_precision']} "
        f"text_recall={report['by_family']['text']['successful_repair_recall']} "
        f"text_regression_rate={report['by_family']['text']['regression_rate']}"
    )


if __name__ == "__main__":
    main()
