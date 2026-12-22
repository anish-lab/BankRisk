"""Run Stage 3F financial warnings and risk signals detection read-only."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from backend.app.analysis.preparation import digest
from backend.app.analysis.warnings import detect_warnings
from backend.app.schemas.ratios import RatioResult
from backend.app.schemas.trends import TrendReport
from backend.app.schemas.validation import ValidationResult
from backend.app.schemas.warnings import load_thresholds
from backend.app.schemas.working_capital import WorkingCapitalResult


def run(
    validation_path,
    ratios_path,
    wc_path,
    trends_path,
    output,
    thresholds_path=None,
    scope=None,
):
    validation_path = Path(validation_path)
    ratios_path = Path(ratios_path)
    wc_path = Path(wc_path)
    trends_path = Path(trends_path)
    output = Path(output)
    if not output.resolve().is_relative_to(Path("data/analysis").resolve()):
        raise ValueError("Output must be under data/analysis")
    if output.resolve() in (
        validation_path.parent.resolve(),
        ratios_path.parent.resolve(),
        wc_path.parent.resolve(),
        trends_path.parent.resolve(),
    ):
        raise ValueError("Use a separate Stage 3F output directory")

    before = {
        p: digest(p) for p in (validation_path, ratios_path, wc_path, trends_path)
    }
    raw_v = validation_path.read_bytes()
    raw_r = ratios_path.read_bytes()
    raw_w = wc_path.read_bytes()
    raw_t = trends_path.read_bytes()

    validations = [
        ValidationResult.model_validate(x)
        for x in json.loads(raw_v)
        if not scope or x["target"]["basis"]["scope"] == scope
    ]
    ratios = [
        RatioResult.model_validate(x)
        for x in json.loads(raw_r)
        if not scope or x["basis"]["scope"] == scope
    ]
    wc_results = [
        WorkingCapitalResult.model_validate(x)
        for x in json.loads(raw_w)
        if not scope or x["basis"]["scope"] == scope
    ]
    trends = TrendReport.model_validate_json(raw_t.decode("utf8"))
    if scope:
        trends = trends.model_copy(
            update={
                "series": tuple(s for s in trends.series if s.basis.scope == scope),
                "yoy_changes": tuple(y for y in trends.yoy_changes if y.basis.scope == scope),
                "profit_vs_cash": tuple(p for p in trends.profit_vs_cash if p.basis.scope == scope),
            }
        )

    cfg = load_thresholds(thresholds_path)
    report_obj = detect_warnings(
        validations=validations,
        ratios=ratios,
        wc_results=wc_results,
        trends=trends,
        thresholds=cfg,
    )

    output.mkdir(parents=True, exist_ok=True)
    triggered = [w for w in report_obj.warnings if w.status == "TRIGGERED"]
    summary = {
        "stage": "3F",
        "threshold_version": cfg.version,
        "scope": scope,
        "total_signals": len(report_obj.warnings),
        "suppressed_duplicates": report_obj.suppressed_duplicates,
        "statuses": Counter(w.status for w in report_obj.warnings),
        "triggered_by_kind": Counter(w.signal_kind for w in triggered),
        "triggered_by_severity": Counter(w.severity for w in triggered),
        "triggered_by_category": Counter(w.category for w in triggered),
        "inputs_unchanged": (
            digest(validation_path) == before[validation_path]
            and digest(ratios_path) == before[ratios_path]
            and digest(wc_path) == before[wc_path]
            and digest(trends_path) == before[trends_path]
            and validation_path.read_bytes() == raw_v
            and ratios_path.read_bytes() == raw_r
            and wc_path.read_bytes() == raw_w
            and trends_path.read_bytes() == raw_t
        ),
    }
    if not summary["inputs_unchanged"]:
        raise RuntimeError("An input changed during Stage 3F warning detection")

    (output / "warnings.json").write_text(
        report_obj.model_dump_json(indent=2), encoding="utf8"
    )
    with (output / "warnings.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as stream:
        w = csv.writer(stream)
        w.writerow(
            [
                "warning_id",
                "rule_id",
                "category",
                "signal_kind",
                "company",
                "scope",
                "standard",
                "currency",
                "period_end",
                "status",
                "severity",
                "persistence",
                "observed_value",
                "threshold_value",
                "data_quality",
                "explanation",
                "limitations",
                "input_observation_ids",
            ]
        )
        for s in report_obj.warnings:
            w.writerow(
                [
                    s.warning_id,
                    s.rule_id,
                    s.category,
                    s.signal_kind,
                    s.basis.company,
                    s.basis.scope,
                    s.basis.standard,
                    s.basis.currency,
                    s.period_end,
                    s.status,
                    s.severity,
                    s.persistence,
                    s.observed_value,
                    s.threshold_value,
                    s.data_quality,
                    s.explanation,
                    "; ".join(s.limitations),
                    "; ".join(s.input_observation_ids),
                ]
            )
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf8")
    print(json.dumps(summary, indent=2))
    return report_obj, summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--validation",
        type=Path,
        default=Path("data/analysis/stage3b/validation_results.json"),
    )
    parser.add_argument(
        "--ratios", type=Path, default=Path("data/analysis/stage3c/ratios.json")
    )
    parser.add_argument(
        "--wc", type=Path, default=Path("data/analysis/stage3d/working_capital.json")
    )
    parser.add_argument(
        "--trends", type=Path, default=Path("data/analysis/stage3e/trends.json")
    )
    parser.add_argument("--thresholds", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=Path("data/analysis/stage3f"))
    parser.add_argument("--scope", choices=["consolidated", "standalone"])
    args = parser.parse_args()
    run(
        args.validation,
        args.ratios,
        args.wc,
        args.trends,
        args.output,
        args.thresholds,
        args.scope,
    )
