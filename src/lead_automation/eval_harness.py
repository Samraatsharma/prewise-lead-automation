"""Reproducible evaluation harness comparing v1 baseline vs v2 calibrated rubric."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List

from .storage import LeadCRMStore
from .workflow import LeadAutomationWorkflow

CLASSES = ("Hot", "Warm", "Cold")


def _compute_confusion_and_metrics(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    matrix: Dict[str, Dict[str, int]] = {
        exp: {pred: 0 for pred in CLASSES} for exp in CLASSES
    }
    for r in records:
        matrix[r["expected_score"]][r["predicted_score"]] += 1

    total = len(records)
    correct = sum(1 for r in records if r["expected_score"] == r["predicted_score"])
    accuracy = round(correct / total, 4) if total else 0.0

    per_class: Dict[str, Dict[str, Any]] = {}
    for cls in CLASSES:
        tp = matrix[cls][cls]
        fp = sum(matrix[other][cls] for other in CLASSES if other != cls)
        fn = sum(matrix[cls][other] for other in CLASSES if other != cls)
        precision = round(tp / (tp + fp), 4) if (tp + fp) else 0.0
        recall = round(tp / (tp + fn), 4) if (tp + fn) else 0.0
        f1 = round((2 * precision * recall) / (precision + recall), 4) if (precision + recall) else 0.0
        per_class[cls] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }

    # Field extraction accuracy across 4 boolean expectations
    field_checks = 0
    field_hits = 0
    for r in records:
        exp_f = r["expected_fields"]
        got_f = r["extracted_fields"]
        for key in ("has_need", "has_budget", "has_timeline", "decision_maker"):
            if key in exp_f:
                field_checks += 1
                if exp_f[key] == got_f[key]:
                    field_hits += 1

    route_hits = sum(1 for r in records if r["expected_route"] == r["actual_route"])
    dup_hits = sum(1 for r in records if r["expected_duplicate"] == r["actual_duplicate"])
    latencies = [r["latency_ms"] for r in records]
    costs = [r["cost_usd"] for r in records]

    return {
        "total_cases": total,
        "score_accuracy": accuracy,
        "confusion_matrix": matrix,
        "per_class": per_class,
        "hot_recall": per_class["Hot"]["recall"],
        "field_extraction_accuracy": round(field_hits / field_checks, 4) if field_checks else 0.0,
        "routing_correctness": round(route_hits / total, 4) if total else 0.0,
        "duplicate_handling_correctness": round(dup_hits / total, 4) if total else 0.0,
        "mean_latency_ms": round(statistics.mean(latencies), 3) if latencies else 0.0,
        "p95_latency_ms": round(sorted(latencies)[int(0.95 * (len(latencies) - 1))], 3) if latencies else 0.0,
        "mean_cost_usd": round(statistics.mean(costs), 6) if costs else 0.0,
    }


def evaluate_variant(dataset: List[Dict[str, Any]], prompt_version: str) -> Dict[str, Any]:
    store = LeadCRMStore(":memory:")
    wf = LeadAutomationWorkflow(store=store, prompt_version=prompt_version)
    records: List[Dict[str, Any]] = []
    failures: List[Dict[str, Any]] = []

    try:
        for item in dataset:
            res = wf.process_payload(item["payload"])
            if res["status"] == "idempotent_duplicate":
                lead_row = res["lead"] or {}
                pred_score = lead_row.get("score") or "Cold"
                actual_route = "idempotent_duplicate"
                actual_dup = True
                extracted_fields = {
                    "has_need": bool(lead_row.get("need")),
                    "has_budget": bool(lead_row.get("budget")),
                    "has_timeline": bool(lead_row.get("timeline")),
                    "decision_maker": True if lead_row.get("decision_maker") == 1 else (False if lead_row.get("decision_maker") == 0 else None),
                }
            else:
                pred_score = res["score"]["score"]
                actual_route = res["action"]["action_type"]
                actual_dup = bool(res["is_duplicate"])
                q = res["qualification"]
                extracted_fields = {
                    "has_need": bool(q.get("need")),
                    "has_budget": bool(q.get("budget")),
                    "has_timeline": bool(q.get("timeline")),
                    "decision_maker": q.get("decision_maker"),
                }

            rec = {
                "id": item["id"],
                "category": item["category"],
                "expected_score": item["expected_score"],
                "predicted_score": pred_score,
                "expected_route": item["expected_route"],
                "actual_route": actual_route,
                "expected_duplicate": item["expected_duplicate"],
                "actual_duplicate": actual_dup,
                "expected_fields": item["expected_fields"],
                "extracted_fields": extracted_fields,
                "latency_ms": res.get("latency_ms", 0.0),
                "cost_usd": res.get("cost_usd", 0.0),
            }
            records.append(rec)
            if pred_score != item["expected_score"] or actual_route != item["expected_route"]:
                failures.append(rec)
    finally:
        store.close()

    metrics = _compute_confusion_and_metrics(records)
    return {"prompt_version": prompt_version, "metrics": metrics, "failures": failures, "records": records}


def run_evaluation(
    dataset_path: Path = Path("data/synthetic_leads.json"),
    output_json: Path = Path("eval/results.json"),
) -> Dict[str, Any]:
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    v1_res = evaluate_variant(dataset, "v1")
    v2_res = evaluate_variant(dataset, "v2")

    summary = {
        "dataset_path": str(dataset_path),
        "dataset_size": len(dataset),
        "variants": {
            "v1": {"metrics": v1_res["metrics"], "failures": v1_res["failures"]},
            "v2": {"metrics": v2_res["metrics"], "failures": v2_res["failures"]},
        },
    }
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Prewise Lead Automation Evaluation Harness")
    parser.add_argument("--dataset", default="data/synthetic_leads.json")
    parser.add_argument("--out", default="eval/results.json")
    args = parser.parse_args(argv)

    summary = run_evaluation(Path(args.dataset), Path(args.out))
    for ver in ("v1", "v2"):
        m = summary["variants"][ver]["metrics"]
        print(f"\n=== Variant {ver} (n={m['total_cases']}) ===")
        print(
            f"Accuracy={m['score_accuracy']:.2%} | Hot Recall={m['hot_recall']:.2%} | "
            f"Field Acc={m['field_extraction_accuracy']:.2%} | Routing={m['routing_correctness']:.2%} | "
            f"Dupes={m['duplicate_handling_correctness']:.2%} | Mean Latency={m['mean_latency_ms']}ms"
        )
        print("Confusion Matrix (rows=expected, cols=predicted):", m["confusion_matrix"])
        print("Failures:", len(summary["variants"][ver]["failures"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
