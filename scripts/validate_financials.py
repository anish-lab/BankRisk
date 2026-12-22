"""Validate local prepared records and write separate, auditable Stage 3B results."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from backend.app.analysis.preparation import digest, resolve
from backend.app.analysis.validation import validate
from backend.app.schemas.analysis import PreparedField
from backend.app.schemas.validation import Presentation


def scoped_fields(fields, document_sha256, scope=None):
    """Compare one report's independent columns without replacing corpus selections."""
    scoped = {}
    for key, field in fields.items():
        if scope and key.basis.scope != scope:
            continue
        candidates = tuple(
            e for e in field.evidence if e.document_sha256 == document_sha256
        )
        if not candidates:
            continue
        if "invalid_candidate_metadata_or_amount" in field.reasons:
            scoped[key] = field.model_copy(
                update={"evidence": candidates, "value": None, "selected_id": None}
            )
        else:
            scoped[key] = resolve(key, candidates)
    return scoped


def run(prepared_path, output, presentations=(), document_sha256=None, scope=None):
    prepared_path = Path(prepared_path)
    output = Path(output)
    if not output.resolve().is_relative_to(Path("data/analysis").resolve()):
        raise ValueError("Output must be under data/analysis")
    if output.resolve() == prepared_path.parent.resolve():
        raise ValueError("Use a separate validation output directory")
    raw_bytes = prepared_path.read_bytes()
    fields = {}
    before = {prepared_path: digest(prepared_path)}
    for row in json.loads(raw_bytes):
        field = PreparedField.model_validate(row)
        if field.key in fields:
            raise ValueError("Duplicate prepared field key")
        fields[field.key] = field
        for evidence in field.evidence:
            for name, expected in (
                (evidence.document_path, evidence.document_sha256),
                (evidence.export_path, evidence.export_sha256),
            ):
                path = Path(name)
                if path not in before:
                    before[path] = digest(path)
                if before[path] != expected:
                    raise ValueError(f"Input checksum differs: {path}")
            flags = Path(evidence.export_path).with_name("flags.txt")
            if flags.exists():
                before.setdefault(flags, digest(flags))
                if (
                    evidence.observation_id.split(":", 1)[-1]
                    in flags.read_text().split()
                    and "manual_review" not in evidence.issues
                ):
                    raise ValueError(
                        f"New manual review flag: {flags}. Prepare a fresh input snapshot first."
                    )
    if document_sha256:
        fields = scoped_fields(fields, document_sha256, scope)
        if not fields:
            raise ValueError("No evidence for selected document")
    elif scope:
        fields = {k: f for k, f in fields.items() if k.basis.scope == scope}
    results = validate(fields, presentations)
    output.mkdir(parents=True, exist_ok=True)
    report = {
        "stage": "3B",
        "prepared_sha256": before[prepared_path],
        "field_count": len(fields),
        "document_scope": document_sha256,
        "scope": scope,
        "results": len(results),
        "statuses": Counter(r.status for r in results),
        "source_data_statuses": Counter(r.source_data_status for r in results),
        "rounding_outcomes": Counter(
            r.rounding_outcome for r in results if r.rounding_outcome
        ),
        "inputs_unchanged": all(digest(path) == sha for path, sha in before.items()),
    }
    if not report["inputs_unchanged"] or prepared_path.read_bytes() != raw_bytes:
        raise RuntimeError("An input changed during validation")
    (output / "validation_results.json").write_text(
        json.dumps(
            [r.model_dump(mode="json") for r in results], indent=2, ensure_ascii=False
        ),
        encoding="utf8",
    )
    with (output / "validation_results.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "validation_id",
                "rule_id",
                "company",
                "scope",
                "standard",
                "currency",
                "start",
                "end",
                "formula",
                "formula_version",
                "status",
                "source_data_status",
                "actual",
                "expected",
                "difference",
                "tolerance",
                "rounding_outcome",
                "input_observation_ids",
                "reasons",
            ]
        )
        for r in results:
            k = r.target
            writer.writerow(
                [
                    r.validation_id,
                    r.rule_id,
                    k.basis.company,
                    k.basis.scope,
                    k.basis.standard,
                    k.basis.currency,
                    k.start,
                    k.end,
                    r.formula,
                    r.formula_version,
                    r.status,
                    r.source_data_status,
                    r.actual,
                    r.expected,
                    r.difference,
                    r.tolerance,
                    r.rounding_outcome,
                    "; ".join(r.input_observation_ids),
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
        "--presentation",
        type=Path,
        help="Reviewed report-specific presentation context JSON",
    )
    parser.add_argument("--output", type=Path, default=Path("data/analysis/stage3b"))
    parser.add_argument("--document", help="Restrict checks to a single report SHA-256")
    parser.add_argument("--scope", choices=["consolidated", "standalone"])
    args = parser.parse_args()
    contexts = (
        [
            Presentation.model_validate(r)
            for r in json.loads(args.presentation.read_text(encoding="utf8"))
        ]
        if args.presentation
        else []
    )
    run(args.prepared, args.output, contexts, args.document, args.scope)
