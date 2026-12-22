"""Compare Stage 3E trends & CAGRs against independently calculated benchmarks."""

import argparse
import csv
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from backend.app.schemas.trends import TrendReport


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def compare_trends(report: TrendReport, expected, tolerance=Decimal("1e-8")):
    yoy_index = {
        (y.basis.company, y.basis.scope, y.metric_code, str(y.prior_end), str(y.current_end)): y
        for y in report.yoy_changes
    }
    cagr_index = {
        (c.basis.company, c.basis.scope, c.metric_code, str(c.start_end), str(c.end_end)): c
        for c in report.cagrs
    }
    entries = []
    for ref in expected:
        kind = ref["kind"]
        key = (ref["company"], ref["scope"], ref["metric_code"], ref["start_end"], ref["end_end"])
        if kind == "yoy":
            item = yoy_index.get(key)
            if item is None:
                entries.append({"key": key, "kind": kind, "outcome": "missing_result"})
                continue
            status_ok = item.status == ref["status"]
            exp_val = Decimal(ref["expected_value"]) if ref.get("expected_value") else None
            field_name = ref.get("field", "percent_change")
            actual_val = getattr(item, field_name)
            if exp_val is None:
                val_ok = actual_val is None
                diff = None
            elif actual_val is None:
                val_ok = False
                diff = None
            else:
                diff = actual_val - exp_val
                val_ok = abs(diff) <= tolerance
            outcome = "match" if status_ok and val_ok else "mismatch"
            entries.append(
                {
                    "key": key,
                    "kind": kind,
                    "field": field_name,
                    "status": item.status,
                    "actual": str(actual_val) if actual_val is not None else None,
                    "expected": str(exp_val) if exp_val is not None else None,
                    "difference": str(diff) if diff is not None else None,
                    "outcome": outcome,
                }
            )
        elif kind == "cagr":
            item = cagr_index.get(key)
            if item is None:
                entries.append({"key": key, "kind": kind, "outcome": "missing_result"})
                continue
            status_ok = item.status == ref["status"]
            exp_val = Decimal(ref["expected_value"]) if ref.get("expected_value") else None
            if exp_val is None:
                val_ok = item.value is None
                diff = None
            elif item.value is None:
                val_ok = False
                diff = None
            else:
                diff = item.value - exp_val
                val_ok = abs(diff) <= tolerance
            outcome = "match" if status_ok and val_ok else "mismatch"
            entries.append(
                {
                    "key": key,
                    "kind": kind,
                    "status": item.status,
                    "actual": str(item.value) if item.value is not None else None,
                    "expected": str(exp_val) if exp_val is not None else None,
                    "difference": str(diff) if diff is not None else None,
                    "outcome": outcome,
                }
            )
        else:
            raise ValueError(f"Unknown benchmark kind: {kind!r}")
    return {
        "entries": entries,
        "counts": Counter(e["outcome"] for e in entries),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--trends", type=Path, required=True)
    parser.add_argument("--expected", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = TrendReport.model_validate_json(args.trends.read_text(encoding="utf8"))
    result = compare_trends(report, read_csv(args.expected))
    if not args.output.resolve().is_relative_to(Path("data/analysis").resolve()):
        raise ValueError("Output must be under data/analysis")
    args.output.write_text(json.dumps(result, indent=2), encoding="utf8")
    print(json.dumps({k: v for k, v in result.items() if k != "entries"}, indent=2))
    if result["counts"].get("mismatch") or result["counts"].get("missing_result"):
        raise SystemExit(1)
