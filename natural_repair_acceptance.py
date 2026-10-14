"""Score saved MATH-500 repair pairs with the quality gate.

The pairs come from earlier model runs. This script does not generate new
MATH-500 traces. The reference answer is used only after the gate decides.
A symbolic contradiction rejects the repair before the quality score can accept it.
"""

import json
from pathlib import Path
from urllib import error as url_error
from urllib import request as url_request

from acceptance_development import _gate_metrics, _repair_outcome, _score_trace
from frozen_outcome_comparison import load_natural_verifier
from math_answer_scoring import answers_equivalent, extract_final_answer
from repair_acceptance import (
    KEEP_ORIGINAL,
    LlmRepairQualityScorer,
    QualityGateSignals,
    SymbolicConsistencyJudge,
    accept_on_reliable_signals,
    parse_quality_score,
    reliability_score,
    tool_check_contradicts,
)


PROJECT_DIR = Path(__file__).resolve().parent
VERIFIER_PATH = PROJECT_DIR / "natural_verifier_tfidf_grouped.joblib"
REPORT_PATH = PROJECT_DIR / "natural_repair_acceptance_short_report.json"
SOURCE_FILES = (
    "math500_system_ablation_clean_full_mathrepair.jsonl",
    "math500_system_ablation_fallback_full_mathrepair.jsonl",
    "math500_system_ablation_guarded_full_mathrepair.jsonl",
    "math500_system_ablation_ungarded_full_mathrepair.jsonl",
)


def pairs_from_records(records: list[dict[str, object]], source: str) -> list[dict[str, object]]:
    """Keep model traces whose saved repair differs from the original trace."""
    pairs = []
    for record in records:
        original_steps = [str(step) for step in record.get("initial_steps") or []]
        repaired_steps = [str(step) for step in record.get("final_steps") or []]
        problem = record.get("problem")
        reference = record.get("reference_answer")
        benchmark_id = record.get("benchmark_id")
        if (
            not original_steps
            or not repaired_steps
            or original_steps == repaired_steps
            or not problem
            or reference is None
            or not benchmark_id
        ):
            continue
        pairs.append(
            {
                "case_id": f"{source}:{benchmark_id}",
                "source": source,
                "benchmark_id": str(benchmark_id),
                "problem": str(problem),
                "original_steps": original_steps,
                "repaired_steps": repaired_steps,
                "reference_answer": str(reference),
            }
        )
    return pairs


def load_natural_repair_pairs(root: Path = PROJECT_DIR) -> list[dict[str, object]]:
    """Load unique saved repair pairs. Later copies of the same pair are dropped."""
    seen: set[tuple[str, tuple[str, ...], tuple[str, ...]]] = set()
    pairs = []
    for filename in SOURCE_FILES:
        source = filename.removeprefix("math500_system_ablation_").removesuffix(
            "_full_mathrepair.jsonl"
        )
        records = [
            json.loads(line)
            for line in (root / filename).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        for pair in pairs_from_records(records, source):
            key = (
                pair["benchmark_id"],
                tuple(pair["original_steps"]),
                tuple(pair["repaired_steps"]),
            )
            if key in seen:
                continue
            seen.add(key)
            pairs.append(pair)
    return pairs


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
        with url_request.urlopen(request, timeout=180) as response:
            body = json.loads(response.read().decode("utf-8"))
    except url_error.URLError as error:
        raise RuntimeError("The local model is not available.") from error
    if "response" not in body:
        raise RuntimeError("The model returned no text.")
    return str(body["response"])


def evaluate_natural_pairs(verifier, quality_scorer, pairs) -> dict[str, object]:
    """Run the quality gate first, then score answers for the three metrics."""
    symbolic_judge = SymbolicConsistencyJudge()
    rows = []
    for case in pairs:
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
        decision = accept_on_reliable_signals(
            QualityGateSignals(
                original_quality=original_quality,
                repaired_quality=repaired_quality,
                tool_check_contradicts=contradicts,
                verified_symbolic_correction=verified_correction,
                pairwise_prefers_repair=False,
                scorer_name=quality_scorer.name,
                judge_name="independent_llm_judge",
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
        rows.append(
            {
                "case_id": case["case_id"],
                "source": case["source"],
                "benchmark_id": case["benchmark_id"],
                "decision": decision.decision,
                "reason": decision.reason,
                "repair_outcome": _repair_outcome(initial_correct, repaired_correct),
                "original_tfidf_reliability": round(original_tfidf, 4),
                "repaired_tfidf_reliability": round(repaired_tfidf, 4),
                "original_quality": original_quality,
                "repaired_quality": repaired_quality,
                "original_quality_response": original_quality_response,
                "repaired_quality_response": repaired_quality_response,
                "tool_check_contradicts": contradicts,
                "verified_symbolic_correction": verified_correction,
                "initial_answer": initial_answer,
                "repaired_answer": repaired_answer,
                "final_answer": final_answer,
                "initial_correct": initial_correct,
                "final_correct": final_correct,
                "regression": initial_correct and not final_correct,
            }
        )
        print(f"{case['case_id']} {decision.decision}", flush=True)
        _write_report(_report(rows, quality_scorer.name, partial=True))
    return _report(rows, quality_scorer.name, partial=False)


def _write_report(report: dict[str, object]) -> None:
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def _report(rows: list[dict[str, object]], scorer_name: str, partial: bool) -> dict[str, object]:
    metrics = _gate_metrics(rows)
    return {
        "set": "saved_math500_model_repair_pairs",
        "partial": partial,
        "case_count": metrics["case_count"],
        "sources": list(SOURCE_FILES),
        "quality_scorer": scorer_name,
        "quality_model": "qwen2-math:7b",
        "tfidf_verifier": "natural_tfidf_verifier",
        "reference_answer_used_in_gate": False,
        "math500_rerun": False,
        "hand_built_pairs": False,
        "symbolic_contradiction_blocks_score": True,
        "acceptance_precision": metrics["acceptance_precision"],
        "successful_repair_recall": metrics["successful_repair_recall"],
        "regression_rate": metrics["regression_rate"],
        "regression_count": metrics["regression_count"],
        "initially_correct_count": metrics["initially_correct_count"],
        "accepted_count": metrics["accepted_count"],
        "successful_repair_count": metrics["successful_repair_count"],
        "cases": rows,
        "note": (
            "Same 28 saved MATH-500 repair pairs. The scorer must reply with two "
            "lines, ERROR or OK and then SCORE. No new MATH-500 generation was run. "
            "The qwen2-math:7b score cannot accept a repair that the symbolic "
            "checker contradicts. The reference answer is used only after the "
            "decision."
        ),
    }


def recount_saved_scores(report: dict[str, object]) -> dict[str, object]:
    """Apply the verdict rule to saved scorer replies. This does not call a model."""
    rows = []
    for case in report["cases"]:
        original_quality = parse_quality_score(str(case["original_quality_response"]))
        repaired_quality = parse_quality_score(str(case["repaired_quality_response"]))
        decision = accept_on_reliable_signals(
            QualityGateSignals(
                original_quality=original_quality,
                repaired_quality=repaired_quality,
                tool_check_contradicts=bool(case["tool_check_contradicts"]),
                verified_symbolic_correction=bool(case["verified_symbolic_correction"]),
                pairwise_prefers_repair=False,
                scorer_name=str(report["quality_scorer"]),
                judge_name="independent_llm_judge",
            )
        )
        accepted = decision.decision != KEEP_ORIGINAL
        initial_correct = bool(case["initial_correct"])
        outcome = str(case["repair_outcome"])
        if not accepted:
            final_correct = initial_correct
        elif outcome == "successful":
            final_correct = True
        elif outcome == "harmful":
            final_correct = False
        else:
            final_correct = initial_correct
        rows.append(
            {
                **case,
                "decision": decision.decision,
                "reason": decision.reason,
                "original_quality": original_quality,
                "repaired_quality": repaired_quality,
                "final_correct": final_correct,
                "regression": initial_correct and not final_correct,
            }
        )
    metrics = _gate_metrics(rows)
    return {
        **report,
        "partial": False,
        "recount_disagreements_removed": True,
        "acceptance_precision": metrics["acceptance_precision"],
        "successful_repair_recall": metrics["successful_repair_recall"],
        "regression_rate": metrics["regression_rate"],
        "regression_count": metrics["regression_count"],
        "accepted_count": metrics["accepted_count"],
        "cases": rows,
        "note": (
            "Recount of the two-line scorer replies. A reply that says OK and "
            "scores below 0.5, or ERROR and scores above 0.5, is treated as "
            "missing. No model was called again and no new MATH-500 generation "
            "was run."
        ),
    }


def write_recount() -> None:
    source = PROJECT_DIR / "natural_repair_acceptance_short_report.json"
    report = json.loads(source.read_text(encoding="utf-8"))
    recounted = recount_saved_scores(report)
    destination = PROJECT_DIR / "natural_repair_acceptance_consistent_report.json"
    destination.write_text(json.dumps(recounted, indent=2) + "\n", encoding="utf-8")
    print(
        f"precision={recounted['acceptance_precision']} "
        f"recall={recounted['successful_repair_recall']} "
        f"regression_rate={recounted['regression_rate']} "
        f"accepted={recounted['accepted_count']} "
        f"cases={recounted['case_count']}"
    )


def main() -> None:
    pairs = load_natural_repair_pairs()
    verifier = load_natural_verifier(VERIFIER_PATH)
    scorer = LlmRepairQualityScorer(
        lambda prompt: _post_ollama("qwen2-math:7b", prompt, 48)
    )
    report = evaluate_natural_pairs(verifier, scorer, pairs)
    _write_report(report)
    print(
        f"precision={report['acceptance_precision']} "
        f"recall={report['successful_repair_recall']} "
        f"regression_rate={report['regression_rate']} "
        f"accepted={report['accepted_count']} "
        f"cases={report['case_count']}"
    )


if __name__ == "__main__":
    main()
