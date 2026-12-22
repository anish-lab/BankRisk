"""Compare Stage 3C ratios against independently calculated expected benchmarks."""

import argparse
import csv
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from backend.app.schemas.ratios import RatioResult


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def compare_ratios(results, expected, tolerance=Decimal("1e-10")):
    """Match status, expected value (within tolerance) and data_quality flag."""
    index = {(r.metric_code, str(r.end)): r for r in results}
    if len(index) != len(results):
        raise ValueError("Benchmark must contain a single company/basis per metric and period")
    entries = []
    for ref in expected:
        key = (ref["metric_code"], ref["end"])
        r = index.get(key)
        if r is None:
            entries.append({"metric": key, "outcome": "missing_result"})
            continue
        status_ok = r.status == ref["status"]
        exp_val = Decimal(ref["expected_value"]) if ref.get("expected_value") else None
        tol = Decimal(ref["tolerance"]) if ref.get("tolerance") else tolerance
        if exp_val is None:
            value_ok = r.value is None
            diff = None
        elif r.value is None:
            value_ok = False
            diff = None
        else:
            diff = r.value - exp_val
            value_ok = abs(diff) <= tol
        dq_ok = (not ref.get("data_quality")) or r.data_quality == ref["data_quality"]
        outcome = "match" if status_ok and value_ok and dq_ok else "mismatch"
        entries.append(
            {
                "metric": key,
                "status": r.status,
                "expected_status": ref["status"],
                "data_quality": r.data_quality,
                "value": str(r.value) if r.value is not None else None,
                "expected_value": str(exp_val) if exp_val is not None else None,
                "difference": str(diff) if diff is not None else None,
                "status_match": status_ok,
                "value_match": value_ok,
                "data_quality_match": dq_ok,
                "outcome": outcome,
            }
        )
    return {
        "entries": entries,
        "counts": Counter(e["outcome"] for e in entries),
        "status_counts": Counter(e.get("status", "missing") for e in entries),
        "computed_matched": sum(
            e.get("status") == "COMPUTED" and e["outcome"] == "match" for e in entries
        ),
        "unavailable_matched": sum(
            e.get("status") in ("INSUFFICIENT_DATA", "REVIEW_REQUIRED", "NOT_APPLICABLE")
            and e["outcome"] == "match"
            for e in entries
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--expected", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = [
        RatioResult.model_validate(r)
        for r in json.loads(args.results.read_text(encoding="utf8"))
    ]
    report = compare_ratios(results, read_csv(args.expected))
    if not args.output.resolve().is_relative_to(Path("data/analysis").resolve()):
        raise ValueError("Output must be under data/analysis")
    args.output.write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps({k: v for k, v in report.items() if k != "entries"}, indent=2))
    if report["counts"].get("mismatch") or report["counts"].get("missing_result"):
        raise SystemExit(1)
