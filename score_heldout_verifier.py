"""Score the saved classical verifiers on the 22 reviewed evaluation problems.

The problems stay out of training. This script does not fit a model.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import joblib

from natural_verifier import _predicted_type, score_predictions
from problem_splits import problem_key, require_unseen_problems
from train_hand_labeled_verifier import (
    DEFAULT_MODEL,
    DEFAULT_SVD_MODEL,
    _present_type_f1,
    _symbolic_predictions,
    steps_to_trace,
)


PROJECT_DIR = Path(__file__).resolve().parent
POOL_PATH = PROJECT_DIR / "expansion_trace_pool.json"
TRAIN_LABELS_PATH = PROJECT_DIR / "expansion_trace_labels.json"
DEFAULT_REPORT = PROJECT_DIR / "hand_labeled_verifier_heldout_report.json"


def load_heldout_examples(
    pool_path: Path = POOL_PATH,
    train_labels_path: Path = TRAIN_LABELS_PATH,
) -> list[dict[str, object]]:
    """Load the reviewed evaluation traces and reject any training problem."""
    pool = json.loads(pool_path.read_text(encoding="utf-8"))
    train_problems = {
        item["problem"]
        for item in json.loads(train_labels_path.read_text(encoding="utf-8"))["examples"]
    }
    examples = []
    for item in pool["evaluation"]:
        if item.get("label_status") != "reviewed":
            raise ValueError("An evaluation problem has no hand label.")
        if item["problem"] in train_problems:
            raise ValueError("An evaluation problem is also a training problem.")
        if item["repair_correctness"] is not None or item["acceptance_decision"] is not None:
            raise ValueError("A held-out trace has a repair label.")
        examples.append(
            {
                "example_id": item["benchmark_id"],
                "problem": item["problem"],
                "trace": steps_to_trace(item["steps"]),
                "error_location": item["first_error_location"],
                "error_type": item["error_type"],
            }
        )
    if len(examples) != 22:
        raise ValueError(f"Expected 22 evaluation problems, found {len(examples)}.")
    return examples


def _metrics(
    examples: list[dict[str, object]],
    predictions: list[dict[str, object]],
    present_labels: list[str],
) -> dict[str, object]:
    metrics = score_predictions(examples, predictions)
    metrics["error_type_macro_f1_present_classes"] = _present_type_f1(
        examples, predictions, present_labels
    )
    return metrics


def score_heldout(
    examples: list[dict[str, object]],
    tfidf_path: Path = DEFAULT_MODEL,
    svd_path: Path = DEFAULT_SVD_MODEL,
) -> dict[str, object]:
    """Score saved verifiers without fitting them on the held-out problems."""
    present_labels = sorted({str(item["error_type"]) for item in examples})
    models = {
        "tfidf_logistic_regression": joblib.load(tfidf_path),
        "tfidf_svd_logistic_regression": joblib.load(svd_path),
    }
    results = {}
    for name, verifier in models.items():
        require_unseen_problems(verifier, examples)
        predictions = [
            verifier.predict(str(item["problem"]), list(item["trace"])) for item in examples
        ]
        results[name] = {
            "metrics": _metrics(examples, predictions, present_labels),
            "predictions": [
                {
                    "example_id": example["example_id"],
                    "expected_location": example["error_location"],
                    "predicted_location": prediction["error_location"],
                    "expected_type": example["error_type"],
                    "predicted_type": _predicted_type(prediction),
                }
                for example, prediction in zip(examples, predictions)
            ],
        }
    symbolic = _symbolic_predictions(examples)
    return {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "experiment": "hand_labeled_verifier_heldout_22",
        "trained_on_heldout_problems": False,
        "example_count": len(examples),
        "valid_count": sum(item["error_type"] == "VALID_NO_REPAIR" for item in examples),
        "error_type_counts": dict(Counter(str(item["error_type"]) for item in examples)),
        "problem_keys": sorted(problem_key(item["problem"]) for item in examples),
        "models": results,
        "symbolic_baseline": {
            "metrics": _metrics(examples, symbolic, present_labels),
        },
        "false_positive_rate_note": (
            "All 22 held-out traces are invalid, so the false-positive rate "
            "on valid traces cannot be measured here."
        ),
        "repair_acceptance_scored": False,
        "gate_changed": False,
        "math500_rerun": False,
    }


def main() -> None:
    examples = load_heldout_examples()
    report = score_heldout(examples)
    DEFAULT_REPORT.write_text(
        json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    for name in ("tfidf_logistic_regression", "tfidf_svd_logistic_regression"):
        metrics = report["models"][name]["metrics"]
        print(name)
        print(f"  precision {metrics['repair_trigger_precision']:.3f}")
        print(f"  recall {metrics['repair_trigger_recall']:.3f}")
        print(f"  location {metrics['error_location_accuracy']:.3f}")
        print(f"  type {metrics['error_type_macro_f1_present_classes']:.3f}")
    symbolic = report["symbolic_baseline"]["metrics"]
    print("symbolic")
    print(f"  precision {symbolic['repair_trigger_precision']:.3f}")
    print(f"  recall {symbolic['repair_trigger_recall']:.3f}")
    print(f"  location {symbolic['error_location_accuracy']:.3f}")
    print(f"  type {symbolic['error_type_macro_f1_present_classes']:.3f}")
    print(f"Report: {DEFAULT_REPORT}")


if __name__ == "__main__":
    main()
