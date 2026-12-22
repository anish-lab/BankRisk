"""Compute Stage 3C financial ratios from read-only Stage 3A/3B snapshots."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from backend.app.analysis.preparation import digest
from backend.app.analysis.ratios import compute_ratios
from backend.app.schemas.analysis import PreparedField
from backend.app.schemas.ratios import RatioPresentation
from backend.app.schemas.validation import ValidationResult
from scripts.validate_financials import scoped_fields


def run(
    prepared_path,
    validation_path,
    output,
    presentations=(),
    document_sha256=None,
    scope=None,
    balance_mode="average_balance",
):
    prepared_path = Path(prepared_path)
    validation_path = Path(validation_path)
    output = Path(output)
    if not output.resolve().is_relative_to(Path("data/analysis").resolve()):
        raise ValueError("Output must be under data/analysis")
    if output.resolve() in (
        prepared_path.parent.resolve(),
        validation_path.parent.resolve(),
    ):
        raise ValueError("Use a separate Stage 3C output directory")

    before = {
        prepared_path: digest(prepared_path),
        validation_path: digest(validation_path),
    }
    raw_prepared = prepared_path.read_bytes()
    raw_validation = validation_path.read_bytes()

    fields = {}
    for row in json.loads(raw_prepared):
        field = PreparedField.model_validate(row)
        if field.key in fields:
            raise ValueError("Duplicate prepared field key")
        fields[field.key] = field
        for ev in field.evidence:
            for name, expected in (
                (ev.document_path, ev.document_sha256),
                (ev.export_path, ev.export_sha256),
            ):
                path = Path(name)
                if path not in before:
                    before[path] = digest(path)
                if before[path] != expected:
                    raise ValueError(f"Input checksum differs: {path}")

    validations = [
        ValidationResult.model_validate(r) for r in json.loads(raw_validation)
    ]

    if document_sha256:
        fields = scoped_fields(fields, document_sha256, scope)
        if not fields:
            raise ValueError("No evidence for selected document")
    elif scope:
        fields = {k: f for k, f in fields.items() if k.basis.scope == scope}

    results = compute_ratios(
        fields,
        validations=validations,
        presentations=presentations,
        balance_mode=balance_mode,
    )

    output.mkdir(parents=True, exist_ok=True)
    report = {
        "stage": "3C",
        "prepared_sha256": before[prepared_path],
        "validation_sha256": before[validation_path],
        "balance_mode": balance_mode,
        "document_scope": document_sha256,
        "scope": scope,
        "results": len(results),
        "statuses": Counter(r.status for r in results),
        "data_qualities": Counter(r.data_quality for r in results),
        "categories": Counter(r.category for r in results),
        "inputs_unchanged": all(digest(p) == sha for p, sha in before.items()),
    }
    if (
        not report["inputs_unchanged"]
        or prepared_path.read_bytes() != raw_prepared
        or validation_path.read_bytes() != raw_validation
    ):
        raise RuntimeError("An input changed during ratio calculation")

    (output / "ratios.json").write_text(
        json.dumps(
            [r.model_dump(mode="json") for r in results], indent=2, ensure_ascii=False
        ),
        encoding="utf8",
    )
    with (output / "ratios.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "ratio_id",
                "metric_code",
                "category",
                "company",
                "scope",
                "standard",
                "currency",
                "start",
                "end",
                "is_proxy",
                "formula",
                "formula_version",
                "unit",
                "balance_basis",
                "status",
                "data_quality",
                "value",
                "numerator",
                "denominator",
                "input_observation_ids",
                "validation_ids",
                "assumptions",
                "reasons",
            ]
        )
        for r in results:
            writer.writerow(
                [
                    r.ratio_id,
                    r.metric_code,
                    r.category,
                    r.basis.company,
                    r.basis.scope,
                    r.basis.standard,
                    r.basis.currency,
                    r.start,
                    r.end,
                    r.is_proxy,
                    r.formula,
                    r.formula_version,
                    r.unit,
                    r.balance_basis,
                    r.status,
                    r.data_quality,
                    r.value,
                    r.numerator,
                    r.denominator,
                    "; ".join(r.input_observation_ids),
                    "; ".join(r.validation_ids),
                    "; ".join(r.assumptions),
                    "; ".join(r.reasons),
                ]
            )
    (output / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report, indent=2))
    return results, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--prepared",
        type=Path,
        default=Path("data/analysis/stage3a/prepared_fields.json"),
    )
    parser.add_argument(
        "--validation",
        type=Path,
        default=Path("data/analysis/stage3b/validation_results.json"),
    )
    parser.add_argument(
        "--presentation",
        type=Path,
        help="Reviewed report-specific RatioPresentation JSON",
    )
    parser.add_argument("--output", type=Path, default=Path("data/analysis/stage3c"))
    parser.add_argument("--document", help="Restrict ratios to a single report SHA-256")
    parser.add_argument("--scope", choices=["consolidated", "standalone"])
    parser.add_argument(
        "--balance-mode",
        choices=["average_balance", "ending_balance"],
        default="average_balance",
    )
    args = parser.parse_args()
    contexts = (
        [
            RatioPresentation.model_validate(r)
            for r in json.loads(args.presentation.read_text(encoding="utf8"))
        ]
        if args.presentation
        else []
    )
    run(
        args.prepared,
        args.validation,
        args.output,
        contexts,
        args.document,
        args.scope,
        args.balance_mode,
    )
