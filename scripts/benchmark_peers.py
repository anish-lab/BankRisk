"""Compare Stage 3G peer statistics against independently calculated benchmarks."""

import argparse
import csv
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from backend.app.schemas.peers import PeerComparisonReport


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def compare_peer_benchmark(report: PeerComparisonReport, expected, tolerance=Decimal("1e-8")):
    index = {c.metric_code: c for c in report.comparisons}
    entries = []
    for ref in expected:
        code = ref["metric_code"]
        item = index.get(code)
        if item is None:
            entries.append({"metric_code": code, "outcome": "missing_result"})
            continue
        count_ok = item.eligible_count == int(ref["eligible_count"])
        field_checks = {}
        for col in ("median_value", "q1_value", "q3_value", "target_percentile"):
            if not ref.get(col):
                continue
            exp_v = Decimal(ref[col])
            act_v = getattr(item, col)
            field_checks[col] = act_v is not None and abs(act_v - exp_v) <= tolerance
        rank_ok = (not ref.get("target_rank")) or item.target_rank == int(ref["target_rank"])
        all_ok = count_ok and rank_ok and all(field_checks.values())
        entries.append(
            {
                "metric_code": code,
                "eligible_count": item.eligible_count,
                "expected_count": int(ref["eligible_count"]),
                "median": str(item.median_value),
                "rank": item.target_rank,
                "percentile": str(item.target_percentile),
                "checks": field_checks,
                "outcome": "match" if all_ok else "mismatch",
            }
        )
    return {"entries": entries, "counts": Counter(e["outcome"] for e in entries)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--peers", type=Path, required=True)
    parser.add_argument("--expected", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = PeerComparisonReport.model_validate_json(args.peers.read_text(encoding="utf8"))
    result = compare_peer_benchmark(report, read_csv(args.expected))
    if not args.output.resolve().is_relative_to(Path("data/analysis").resolve()):
        raise ValueError("Output must be under data/analysis")
    args.output.write_text(json.dumps(result, indent=2), encoding="utf8")
    print(json.dumps({k: v for k, v in result.items() if k != "entries"}, indent=2))
    if result["counts"].get("mismatch") or result["counts"].get("missing_result"):
        raise SystemExit(1)
