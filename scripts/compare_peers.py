"""Run Stage 3G peer comparison and analytical benchmarking read-only."""

import argparse
import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path

from backend.app.analysis.peers import compare_peers
from backend.app.analysis.preparation import digest
from backend.app.schemas.ratios import RatioResult
from backend.app.schemas.trends import TrendReport
from backend.app.schemas.working_capital import WorkingCapitalResult


def run(
    ratios_path,
    wc_path,
    trends_path,
    output,
    *,
    companies,
    scope="consolidated",
    currency="INR",
    standard="IND AS",
    period_end=date(2025, 3, 31),
    target_company=None,
    max_period_gap_days=0,
    allow_unconfirmed_standard=False,
):
    ratios_path = Path(ratios_path)
    wc_path = Path(wc_path)
    trends_path = Path(trends_path)
    output = Path(output)
    if not output.resolve().is_relative_to(Path("data/analysis").resolve()):
        raise ValueError("Output must be under data/analysis")
    if output.resolve() in (
        ratios_path.parent.resolve(),
        wc_path.parent.resolve(),
        trends_path.parent.resolve(),
    ):
        raise ValueError("Use a separate Stage 3G output directory")

    before = {p: digest(p) for p in (ratios_path, wc_path, trends_path)}
    raw_r = ratios_path.read_bytes()
    raw_w = wc_path.read_bytes()
    raw_t = trends_path.read_bytes()

    ratios = [RatioResult.model_validate(x) for x in json.loads(raw_r)]
    wc_results = [WorkingCapitalResult.model_validate(x) for x in json.loads(raw_w)]
    trends = TrendReport.model_validate_json(raw_t.decode("utf8"))

    ref_std = None if standard == "NONE" else standard
    report_obj = compare_peers(
        companies=tuple(companies),
        scope=scope,
        currency=currency,
        reference_standard=ref_std,
        period_end=period_end,
        ratios=ratios,
        wc_results=wc_results,
        trends=trends,
        target_company=target_company,
        max_period_gap_days=max_period_gap_days,
        allow_unconfirmed_standard=allow_unconfirmed_standard,
    )

    output.mkdir(parents=True, exist_ok=True)
    summary = {
        "stage": "3G",
        "scope": scope,
        "currency": currency,
        "reference_standard": ref_std,
        "period_end": str(period_end),
        "allow_unconfirmed_standard": allow_unconfirmed_standard,
        "companies": list(companies),
        "target_company": target_company,
        "metrics_compared": len(report_obj.comparisons),
        "metrics_with_3plus_peers": sum(
            1 for c in report_obj.comparisons if c.eligible_count >= 3
        ),
        "metrics_with_2_peers": sum(
            1 for c in report_obj.comparisons if c.eligible_count == 2
        ),
        "metrics_with_1_peer": sum(
            1 for c in report_obj.comparisons if c.eligible_count == 1
        ),
        "metrics_with_0_peers": sum(
            1 for c in report_obj.comparisons if c.eligible_count == 0
        ),
        "comparison_qualities": Counter(
            c.comparison_quality for c in report_obj.comparisons
        ),
        "inputs_unchanged": (
            digest(ratios_path) == before[ratios_path]
            and digest(wc_path) == before[wc_path]
            and digest(trends_path) == before[trends_path]
            and ratios_path.read_bytes() == raw_r
            and wc_path.read_bytes() == raw_w
            and trends_path.read_bytes() == raw_t
        ),
    }
    if not summary["inputs_unchanged"]:
        raise RuntimeError("An input changed during Stage 3G peer comparison")

    (output / "peers.json").write_text(
        report_obj.model_dump_json(indent=2), encoding="utf8"
    )
    with (output / "peers.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        w = csv.writer(stream)
        w.writerow(
            [
                "metric_code",
                "domain",
                "direction",
                "is_proxy",
                "scope",
                "reference_standard",
                "currency",
                "period_end",
                "eligible_count",
                "excluded_count",
                "min",
                "q1",
                "median",
                "q3",
                "max",
                "iqr",
                "target_company",
                "target_value",
                "target_rank",
                "target_percentile",
                "delta_vs_median",
                "bps_vs_median",
                "position",
                "comparison_quality",
                "unconfirmed_standard_included",
                "explanation",
            ]
        )
        for c in report_obj.comparisons:
            w.writerow(
                [
                    c.metric_code,
                    c.domain,
                    c.direction,
                    c.is_proxy,
                    c.scope,
                    c.reference_standard,
                    c.currency,
                    c.period_end,
                    c.eligible_count,
                    c.excluded_count,
                    c.min_value,
                    c.q1_value,
                    c.median_value,
                    c.q3_value,
                    c.max_value,
                    c.iqr_value,
                    c.target_company,
                    c.target_value,
                    c.target_rank,
                    c.target_percentile,
                    c.delta_vs_median,
                    c.bps_vs_median,
                    c.position,
                    c.comparison_quality,
                    c.unconfirmed_standard_included,
                    c.explanation,
                ]
            )
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf8")
    print(json.dumps(summary, indent=2))
    return report_obj, summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--ratios", type=Path, default=Path("data/analysis/stage3c/ratios.json")
    )
    parser.add_argument(
        "--wc", type=Path, default=Path("data/analysis/stage3d/working_capital.json")
    )
    parser.add_argument(
        "--trends", type=Path, default=Path("data/analysis/stage3e/trends.json")
    )
    parser.add_argument("--companies", nargs="+", required=True)
    parser.add_argument("--scope", choices=["consolidated", "standalone"], default="consolidated")
    parser.add_argument("--currency", default="INR")
    parser.add_argument("--standard", default="IND AS")
    parser.add_argument("--period-end", type=date.fromisoformat, default=date(2025, 3, 31))
    parser.add_argument("--target", default=None)
    parser.add_argument("--max-period-gap-days", type=int, default=0)
    parser.add_argument("--allow-unconfirmed-standard", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("data/analysis/stage3g"))
    args = parser.parse_args()
    run(
        args.ratios,
        args.wc,
        args.trends,
        args.output,
        companies=args.companies,
        scope=args.scope,
        currency=args.currency,
        standard=args.standard,
        period_end=args.period_end,
        target_company=args.target,
        max_period_gap_days=args.max_period_gap_days,
        allow_unconfirmed_standard=args.allow_unconfirmed_standard,
    )
