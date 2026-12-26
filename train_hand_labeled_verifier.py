"""Train classical verifiers on the hand-labeled expansion traces.

The 22 evaluation problems stay out of training, development, and scoring.
Repair acceptance is not trained: those fields are null on this set. The frozen
gate and the MATH-500 verifier file are not changed.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import joblib

from error_taxonomy import ERROR_TYPE_CODES, VALID_NO_REPAIR
from learned_verifier import current_rule_baseline
from natural_verifier import (
    NaturalErrorVerifier,
    _location_rows,
    _pipeline,
    _predicted_type,
    _type_rows,
    score_predictions,
    select_location_threshold,
)
from problem_splits import problem_key, record_problem_provenance
from sklearn.metrics import f1_score


PROJECT_DIR = Path(__file__).resolve().parent
LABELS_PATH = PROJECT_DIR / "expansion_trace_labels.json"
POOL_PATH = PROJECT_DIR / "expansion_trace_pool.json"
DEFAULT_MODEL = PROJECT_DIR / "hand_labeled_verifier_tfidf.joblib"
DEFAULT_SVD_MODEL = PROJECT_DIR / "hand_labeled_verifier_tfidf_svd.joblib"
DEFAULT_REPORT = PROJECT_DIR / "hand_labeled_verifier_report.json"
VALID_HOLDOUT = 18
SEED = 42


def steps_to_trace(steps: list[str]) -> list[dict[str, object]]:
    """Map written step k to node n(k+1). The problem itself remains node n1."""
    trace = []
    for index, step in enumerate(steps):
        node_id = f"n{index + 2}"
        depends_on = [f"n{index + 1}"]
        trace.append(
            {
                "node_id": node_id,
                "state": str(step),
                "depends_on": depends_on,
                "subgoal": "",
                "assumptions": [],
            }
        )
    return trace


def load_hand_labeled_examples(
    labels_path: Path = LABELS_PATH,
    pool_path: Path = POOL_PATH,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    """Join reviewed labels to their original steps and drop the evaluation problems."""
    labels = json.loads(labels_path.read_text(encoding="utf-8"))["examples"]
    pool = json.loads(pool_path.read_text(encoding="utf-8"))
    steps_by_problem = {
        item["problem"]: item["steps"] for item in pool["training_candidates"]
    }
    evaluation_keys = {problem_key(item["problem"]) for item in pool["evaluation"]}
    examples = []
    for label in sorted(labels, key=lambda item: str(item["problem"])):
        problem = str(label["problem"])
        key = problem_key(problem)
        if key in evaluation_keys:
            raise ValueError("A hand-labeled training problem is also an evaluation problem.")
        steps = steps_by_problem.get(problem)
        if not isinstance(steps, list) or not steps:
            raise ValueError(f"No original steps for {problem!r}.")
        trace = steps_to_trace(steps)
        error_type = str(label["error_type"])
        location = label["first_error_location"]
        step = label["first_error_step"]
        if error_type == VALID_NO_REPAIR:
            if location is not None or step is not None or label["trace_validity"] != "valid":
                raise ValueError(f"Valid trace has an error location: {problem!r}.")
        else:
            if error_type not in ERROR_TYPE_CODES:
                raise ValueError(f"Unknown error type on {problem!r}.")
            if step is None or location != f"n{int(step) + 1}":
                raise ValueError(f"Error location does not match the step number: {problem!r}.")
            if not any(node["node_id"] == location for node in trace):
                raise ValueError(f"Error location is outside the trace: {problem!r}.")
        if label["repair_correctness"] is not None or label["acceptance_decision"] is not None:
            raise ValueError(f"Repair label was not expected on {problem!r}.")
        examples.append(
            {
                "example_id": f"hand:{len(examples):04d}",
                "problem": problem,
                "trace": trace,
                "error_location": location,
                "error_type": error_type,
            }
        )
    summary = {
        "example_count": len(examples),
        "evaluation_problems_held_out": len(evaluation_keys),
        "error_type_counts": dict(Counter(item["error_type"] for item in examples)),
        "absent_error_types": [
            code for code in ERROR_TYPE_CODES if code not in {item["error_type"] for item in examples}
        ],
    }
    return examples, summary


def split_hand_labeled_examples(
    examples: list[dict[str, object]], seed: int = SEED
) -> dict[str, list[dict[str, object]]]:
    """Hold out whole problems. Every present class with at least three problems is in each split."""
    grouped: dict[str, list[dict[str, object]]] = {}
    for example in examples:
        grouped.setdefault(str(example["error_type"]), []).append(example)
    rng = random.Random(seed)
    split: dict[str, list[dict[str, object]]] = {"train": [], "dev": [], "test": []}
    for error_type in sorted(grouped):
        group = sorted(grouped[error_type], key=lambda item: str(item["example_id"]))
        rng.shuffle(group)
        if error_type == VALID_NO_REPAIR:
            test_count = dev_count = VALID_HOLDOUT
        elif len(group) >= 3:
            test_count = dev_count = 1
        else:
            raise ValueError(f"{error_type} needs at least three problems.")
        if test_count + dev_count >= len(group):
            raise ValueError(f"{error_type} does not leave a training problem.")
        split["test"].extend(group[:test_count])
        split["dev"].extend(group[test_count:test_count + dev_count])
        split["train"].extend(group[test_count + dev_count:])
    keys = {
        name: {problem_key(item["problem"]) for item in rows}
        for name, rows in split.items()
    }
    if keys["train"] & keys["dev"] or keys["train"] & keys["test"] or keys["dev"] & keys["test"]:
        raise ValueError("A problem appears in more than one split.")
    return split


def fit_hand_labeled_verifier(
    train: list[dict[str, object]],
    dev: list[dict[str, object]],
    seed: int,
    representation: str,
) -> NaturalErrorVerifier:
    """Fit TF-IDF logistic regression and choose the repair threshold on development problems."""
    location_texts, location_labels = _location_rows(train)
    type_texts, type_labels = _type_rows(train)
    if set(location_labels) != {0, 1}:
        raise ValueError("Location training needs both valid nodes and an error node.")
    if len(set(type_labels)) < 2:
        raise ValueError("Type training needs at least two error classes.")
    verifier = NaturalErrorVerifier(
        location_model=_pipeline(seed, representation, "balanced").fit(
            location_texts, location_labels
        ),
        type_model=_pipeline(seed, representation, None).fit(type_texts, type_labels),
        location_threshold=0.5,
        seed=seed,
        representation=representation,
    )
    verifier.location_threshold = select_location_threshold(verifier, dev)
    record_problem_provenance(verifier, {"train": train, "dev": dev, "test": []})
    verifier.seen_problem_keys = sorted(
        {problem_key(item["problem"]) for item in train + dev}
    )
    return verifier


def _present_type_f1(
    examples: list[dict[str, object]],
    predictions: list[dict[str, object]],
    present_labels: list[str],
) -> float:
    expected = [str(item["error_type"]) for item in examples]
    predicted = [_predicted_type(item) for item in predictions]
    return float(
        f1_score(
            expected,
            predicted,
            labels=present_labels,
            average="macro",
            zero_division=0,
        )
    )


def _symbolic_predictions(examples: list[dict[str, object]]) -> list[dict[str, object]]:
    predictions = []
    for example in examples:
        baseline = current_rule_baseline(
            {"problem": example["problem"], "corrupted_trace": example["trace"]}
        )
        predictions.append(
            {
                "error_location": baseline["error_location"],
                "error_type": baseline["error_type"] or "",
                "location_confidence": None,
            }
        )
    return predictions


def _split_counts(split: dict[str, list[dict[str, object]]]) -> dict[str, object]:
    return {
        name: {
            "count": len(rows),
            "problem_keys": sorted(problem_key(item["problem"]) for item in rows),
            "error_type_counts": dict(Counter(item["error_type"] for item in rows)),
        }
        for name, rows in split.items()
    }


def train_and_report(
    examples: list[dict[str, object]],
    summary: dict[str, object],
    seed: int = SEED,
) -> tuple[dict[str, object], dict[str, NaturalErrorVerifier]]:
    split = split_hand_labeled_examples(examples, seed)
    present_labels = sorted({item["error_type"] for item in examples})
    models = {}
    results = {}
    for representation, family in (
        ("tfidf", "tfidf_logistic_regression"),
        ("tfidf_svd", "tfidf_svd_logistic_regression"),
    ):
        verifier = fit_hand_labeled_verifier(
            split["train"], split["dev"], seed, representation
        )
        dev_predictions = [
            verifier.predict(item["problem"], item["trace"]) for item in split["dev"]
        ]
        test_predictions = [
            verifier.predict(item["problem"], item["trace"]) for item in split["test"]
        ]
        dev_metrics = score_predictions(split["dev"], dev_predictions)
        test_metrics = score_predictions(split["test"], test_predictions)
        dev_metrics["error_type_macro_f1_present_classes"] = _present_type_f1(
            split["dev"], dev_predictions, present_labels
        )
        test_metrics["error_type_macro_f1_present_classes"] = _present_type_f1(
            split["test"], test_predictions, present_labels
        )
        models[family] = verifier
        results[family] = {
            "location_threshold_selected_on_dev": verifier.location_threshold,
            "dev_metrics": dev_metrics,
            "test_metrics": test_metrics,
            "test_predictions": [
                {
                    "example_id": example["example_id"],
                    "problem": example["problem"],
                    "expected_location": example["error_location"],
                    "predicted_location": prediction["error_location"],
                    "expected_type": example["error_type"],
                    "predicted_type": _predicted_type(prediction),
                }
                for example, prediction in zip(split["test"], test_predictions)
            ],
        }
    symbolic = _symbolic_predictions(split["test"])
    symbolic_metrics = score_predictions(split["test"], symbolic)
    symbolic_metrics["error_type_macro_f1_present_classes"] = _present_type_f1(
        split["test"], symbolic, present_labels
    )
    report = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "experiment": "hand_labeled_classical_verifier",
        "seed": seed,
        "dataset": summary,
        "split": _split_counts(split),
        "models": results,
        "symbolic_baseline_test": symbolic_metrics,
        "repair_acceptance": {
            "trained": False,
            "reason": (
                "Repair correctness and acceptance are null on the hand-labeled "
                "expansion traces. The 22 evaluation problems were not used."
            ),
        },
        "seven_b_lora": {
            "trained": False,
            "reason": (
                "This computer has a 6 GB GPU and the installed PyTorch build is "
                "CPU-only, so a 7B LoRA fit was not started."
            ),
        },
        "gate_changed": False,
        "math500_rerun": False,
        "reference_answer_used_as_feature": False,
    }
    return report, models


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-output", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--svd-model-output", type=Path, default=DEFAULT_SVD_MODEL)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    examples, summary = load_hand_labeled_examples()
    report, models = train_and_report(examples, summary, args.seed)
    joblib.dump(models["tfidf_logistic_regression"], args.model_output)
    joblib.dump(models["tfidf_svd_logistic_regression"], args.svd_model_output)
    args.report.write_text(
        json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    test_metrics = report["models"]["tfidf_logistic_regression"]["test_metrics"]
    print(f"Train problems: {report['split']['train']['count']}")
    print(f"Dev problems: {report['split']['dev']['count']}")
    print(f"Test problems: {report['split']['test']['count']}")
    print(f"Detection precision: {test_metrics['repair_trigger_precision']:.3f}")
    print(f"Detection recall: {test_metrics['repair_trigger_recall']:.3f}")
    print(f"False positive rate: {test_metrics['false_positive_repair_rate']:.3f}")
    print(f"Location accuracy: {test_metrics['error_location_accuracy']:.3f}")
    print(
        "Type macro F1: "
        f"{test_metrics['error_type_macro_f1_present_classes']:.3f}"
    )
    print(f"Report: {args.report}")


if __name__ == "__main__":
    main()
