"""Collect saved real-model traces for the next labeling stage.

The 22 problems already labeled stay in the evaluation group. Each unseen
problem contributes one saved trace to the training pool. Labels stay empty.
The reference answer is not copied into either group.
"""

from __future__ import annotations

import json
from pathlib import Path

from natural_repair_acceptance import load_natural_repair_pairs


PROJECT_DIR = Path(__file__).resolve().parent
OUTPUT_PATH = PROJECT_DIR / "expansion_trace_pool.json"
TARGET_MIN = 200
TARGET_MAX = 300


def normalize_problem(text: str) -> str:
    return " ".join(text.split())


def _steps(record: dict[str, object]) -> list[str]:
    for key in ("initial_steps", "steps"):
        value = record.get(key)
        if isinstance(value, list) and value and all(isinstance(step, str) for step in value):
            return [step for step in value if step.strip()]
    return []


def _is_real_model_trace(record: dict[str, object]) -> bool:
    provider = str(record.get("provider") or "")
    if provider == "mock":
        return False
    metadata = record.get("generation_metadata")
    if isinstance(metadata, dict) and metadata.get("offline") is True:
        return False
    model = str(record.get("model") or "")
    if provider != "ollama" and not model:
        return False
    status = str(record.get("status") or "completed")
    return status == "completed" and bool(_steps(record)) and bool(record.get("problem"))


def labeled_problem_texts(root: Path = PROJECT_DIR) -> dict[str, str]:
    """Map normalized problem text to one labeled benchmark id."""
    grouped: dict[str, str] = {}
    for pair in load_natural_repair_pairs(root):
        grouped.setdefault(normalize_problem(str(pair["problem"])), str(pair["benchmark_id"]))
    return grouped


def build_expansion_pool(root: Path = PROJECT_DIR) -> dict[str, object]:
    labeled = labeled_problem_texts(root)
    seen: dict[str, dict[str, object]] = {}
    real_records = 0
    excluded_mock = 0
    for path in sorted(root.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            provider = str(record.get("provider") or "")
            if provider == "mock" or (
                isinstance(record.get("generation_metadata"), dict)
                and record["generation_metadata"].get("offline") is True
            ):
                excluded_mock += 1
                continue
            if not _is_real_model_trace(record):
                continue
            real_records += 1
            problem = normalize_problem(str(record["problem"]))
            if problem in seen:
                continue
            benchmark_id = record.get("benchmark_id") or labeled.get(problem)
            seen[problem] = {
                "problem": problem,
                "benchmark_id": str(benchmark_id) if benchmark_id else None,
                "source_file": path.name,
                "model": str(record.get("model") or ""),
                "steps": _steps(record),
                "label_status": "unreviewed",
                "trace_validity": None,
                "first_error_location": None,
                "error_type": None,
                "repair_correctness": None,
                "acceptance_decision": None,
            }
    evaluation = []
    training_candidates = []
    for problem, item in seen.items():
        if problem in labeled:
            item["split"] = "evaluation"
            item["benchmark_id"] = labeled[problem]
            evaluation.append(item)
        else:
            item["split"] = "training_candidate"
            training_candidates.append(item)
    return {
        "target_carefully_labeled_examples": [TARGET_MIN, TARGET_MAX],
        "reference_answer_copied": False,
        "labels_assigned": False,
        "math500_rerun": False,
        "real_model_records_seen": real_records,
        "excluded_mock_or_offline_records": excluded_mock,
        "unique_real_problems": len(seen),
        "evaluation_problems": len(evaluation),
        "unlabeled_training_candidates": len(training_candidates),
        "shortfall_to_target_min": max(0, TARGET_MIN - len(seen)),
        "evaluation": evaluation,
        "training_candidates": training_candidates,
    }


def main() -> None:
    pool = build_expansion_pool()
    OUTPUT_PATH.write_text(json.dumps(pool, indent=2), encoding="utf-8")
    print(
        f"unique={pool['unique_real_problems']} "
        f"evaluation={pool['evaluation_problems']} "
        f"candidates={pool['unlabeled_training_candidates']} "
        f"shortfall={pool['shortfall_to_target_min']}"
    )


if __name__ == "__main__":
    main()
