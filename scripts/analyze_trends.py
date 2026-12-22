"""Run Stage 3E multi-period trends and growth analysis read-only."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from backend.app.analysis.preparation import digest
from backend.app.analysis.trends import analyze_trends
from backend.app.schemas.analysis import PreparedField
from backend.app.schemas.ratios import RatioResult
from backend.app.schemas.working_capital import WorkingCapitalResult


def run(prepared_path, ratios_path, wc_path, output, scope=None):
    prepared_path = Path(prepared_path)
    ratios_path = Path(ratios_path)
    wc_path = Path(wc_path)
    output = Path(output)
    if not output.resolve().is_relative_to(Path("data/analysis").resolve()):
        raise ValueError("Output must be under data/analysis")
    if output.resolve() in (
        prepared_path.parent.resolve(),
        ratios_path.parent.resolve(),
        wc_path.parent.resolve(),
    ):
        raise ValueError("Use a separate Stage 3E output directory")

    before = {
        prepared_path: digest(prepared_path),
        ratios_path: digest(ratios_path),
        wc_path: digest(wc_path),
    }
    raw_p = prepared_path.read_bytes()
    raw_r = ratios_path.read_bytes()
    raw_w = wc_path.read_bytes()

    fields = {}
    for row in json.loads(raw_p):
        f = PreparedField.model_validate(row)
        if scope and f.key.basis.scope != scope:
            continue
        fields[f.key] = f

    ratios = [
        RatioResult.model_validate(r)
        for r in json.loads(raw_r)
        if not scope or r["basis"]["scope"] == scope
    ]
    wc_results = [
        WorkingCapitalResult.model_validate(w)
        for w in json.loads(raw_w)
        if not scope or w["basis"]["scope"] == scope
    ]

    report_obj = analyze_trends(fields, ratios=ratios, wc_results=wc_results)
    output.mkdir(parents=True, exist_ok=True)

    summary = {
        "stage": "3E",
        "prepared_sha256": before[prepared_path],
        "ratios_sha256": before[ratios_path],
        "wc_sha256": before[wc_path],
        "scope": scope,
        "series_count": len(report_obj.series),
        "yoy_count": len(report_obj.yoy_changes),
        "yoy_statuses": Counter(y.status for y in report_obj.yoy_changes),
        "cagr_count": len(report_obj.cagrs),
        "cagr_statuses": Counter(c.status for c in report_obj.cagrs),
        "profit_vs_cash_count": len(report_obj.profit_vs_cash),
        "profit_vs_cash_flags": Counter(p.divergence_flag for p in report_obj.profit_vs_cash),
        "consistency_issue_counts": Counter(i.issue_type for i in report_obj.consistency_issues),
        "inputs_unchanged": (
            digest(prepared_path) == before[prepared_path]
            and digest(ratios_path) == before[ratios_path]
            and digest(wc_path) == before[wc_path]
            and prepared_path.read_bytes() == raw_p
            and ratios_path.read_bytes() == raw_r
            and wc_path.read_bytes() == raw_w
        ),
    }
    if not summary["inputs_unchanged"]:
        raise RuntimeError("An input changed during Stage 3E trend analysis")

    (output / "trends.json").write_text(
        report_obj.model_dump_json(indent=2), encoding="utf8"
    )
    with (output / "yoy_changes.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as stream:
        w = csv.writer(stream)
        w.writerow(
            [
                "company",
                "scope",
                "standard",
                "currency",
                "metric_code",
                "category",
                "origin",
                "prior_end",
                "current_end",
                "prior_days",
                "current_days",
                "prior_value",
                "current_value",
                "absolute_change",
                "percent_change",
                "bps_change",
                "loss_outcome",
                "status",
                "percent_status",
                "data_quality",
                "deterioration_flags",
                "consistency_flags",
                "reasons",
            ]
        )
        for y in report_obj.yoy_changes:
            w.writerow(
                [
                    y.basis.company,
                    y.basis.scope,
                    y.basis.standard,
                    y.basis.currency,
                    y.metric_code,
                    y.category,
                    y.origin,
                    y.prior_end,
                    y.current_end,
                    y.prior_days,
                    y.current_days,
                    y.prior_value,
                    y.current_value,
                    y.absolute_change,
                    y.percent_change,
                    y.bps_change,
                    y.loss_outcome,
                    y.status,
                    y.percent_status,
                    y.data_quality,
                    "; ".join(y.deterioration_flags),
                    "; ".join(y.consistency_flags),
                    "; ".join(y.reasons),
                ]
            )
    with (output / "cagrs.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        w = csv.writer(stream)
        w.writerow(
            [
                "company",
                "scope",
                "standard",
                "currency",
                "metric_code",
                "origin",
                "start_end",
                "end_end",
                "years",
                "is_five_year_window",
                "start_value",
                "end_value",
                "cagr",
                "status",
                "data_quality",
                "reasons",
            ]
        )
        for c in report_obj.cagrs:
            w.writerow(
                [
                    c.basis.company,
                    c.basis.scope,
                    c.basis.standard,
                    c.basis.currency,
                    c.metric_code,
                    c.origin,
                    c.start_end,
                    c.end_end,
                    c.years,
                    c.is_five_year_window,
                    c.start_value,
                    c.end_value,
                    c.value,
                    c.status,
                    c.data_quality,
                    "; ".join(c.reasons),
                ]
            )
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf8")
    print(json.dumps(summary, indent=2))
    return report_obj, summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--prepared", type=Path, default=Path("data/analysis/stage3a/prepared_fields.json")
    )
    parser.add_argument(
        "--ratios", type=Path, default=Path("data/analysis/stage3c/ratios.json")
    )
    parser.add_argument(
        "--wc", type=Path, default=Path("data/analysis/stage3d/working_capital.json")
    )
    parser.add_argument("--output", type=Path, default=Path("data/analysis/stage3e"))
    parser.add_argument("--scope", choices=["consolidated", "standalone"])
    args = parser.parse_args()
    run(args.prepared, args.ratios, args.wc, args.output, args.scope)
