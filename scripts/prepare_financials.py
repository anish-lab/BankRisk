"""Generate a read-only Stage 3A preparation report from existing exports."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from backend.app.analysis.preparation import digest, prepare
from backend.app.schemas.catalog import CATALOG, StatementType


def run(export_paths, output, primary_periods, reference_paths):
    references = []
    for path in reference_paths:
        with Path(path).open(encoding="utf-8-sig") as stream:
            references.extend(csv.DictReader(stream))
    documents = []
    before = {}
    for path in sorted(export_paths):
        path = Path(path)
        doc = json.loads(path.read_text(encoding="utf8"))
        raw = Path(doc["path"])
        flags = path.with_name("flags.txt")
        for original in (path, raw, flags):
            if original.exists():
                before[original] = digest(original)
        if before.get(raw) != doc["sha256"]:
            raise ValueError(f"Source missing or checksum differs for {path}")
        documents.append(
            (
                doc,
                path,
                before[path],
                set(flags.read_text().split()) if flags.exists() else set(),
            )
        )
    fields, rejected = prepare(documents, primary_periods, references)
    counts = Counter(f.status for f in fields.values())
    contexts = defaultdict(set)
    for key, field in fields.items():
        if field.value is not None:
            contexts[key.basis, key.end].add(key.statement)
    coverage = []
    for basis, end in sorted(
        {(k.basis, k.end) for k in fields}, key=lambda x: (str(x[0]), x[1])
    ):
        coverage.append(
            {
                "basis": basis.model_dump(mode="json"),
                "end": str(end),
                "missing_or_unusable_statements": sorted(
                    set(StatementType) - contexts[basis, end]
                ),
            }
        )
    source_checks = Counter(e.source_check for f in fields.values() for e in f.evidence)
    ref_results = []
    for ref in references:
        ref_id = f"{ref['sha256']}:{ref['page']}:{ref['code']}:{ref['end']}"
        matches = [
            e for f in fields.values() for e in f.evidence if ref_id in e.reference_ids
        ]
        outcome = (
            "reference_unavailable"
            if ref["status"] != "confirmed"
            else "mismatch"
            if any(e.source_check == "mismatch" for e in matches)
            else "matched"
            if any(e.source_check == "matched" and not e.issues for e in matches)
            else "missing_or_review"
        )
        ref_results.append(
            {
                "reference": ref,
                "outcome": outcome,
                "observation_ids": [e.observation_id for e in matches],
            }
        )
    report = {
        "stage": "3A",
        "documents": len(documents),
        "catalogue_fields": len(CATALOG),
        "field_statuses": counts,
        "source_checks": source_checks,
        "rejected_count": len(rejected),
        "statement_coverage": coverage,
        "reference_outcomes": Counter(r["outcome"] for r in ref_results),
        "quarantine_categories": Counter(
            "unmapped_or_unrecognized_field"
            if not r["code"] or r["code"] not in CATALOG
            else "known_field_with_unusable_context_or_evidence"
            for r in rejected
        ),
    }
    report["primary_document_coverage"] = []
    for document, _, _, _ in documents:
        primary = primary_periods.get(document["sha256"])
        if primary is None:
            continue
        statements = {
            field.key.statement
            for field in fields.values()
            if str(field.key.end) == primary["end"]
            and field.key.basis.scope == "consolidated"
            and field.value is not None
            and any(
                e.document_sha256 == document["sha256"]
                and e.observation_id == field.selected_id
                for e in field.evidence
            )
        }
        report["primary_document_coverage"].append(
            {
                "document": document["path"],
                "end": primary["end"],
                "source_page": primary["page"],
                "statements_with_selected_primary_inputs": sorted(statements),
                "statements_without_selected_primary_inputs": sorted(
                    set(StatementType) - statements
                ),
            }
        )
    output = Path(output)
    # Reject paths inside source/reference directories.
    if not output.resolve().is_relative_to(Path("data/analysis").resolve()):
        raise ValueError("Output must be under data/analysis")
    output.mkdir(parents=True, exist_ok=True)
    (output / "prepared_fields.json").write_text(
        json.dumps(
            [
                f.model_dump(mode="json")
                for f in sorted(fields.values(), key=lambda f: f.key.model_dump_json())
            ],
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf8",
    )
    (output / "quarantine.json").write_text(
        json.dumps(rejected, indent=2, ensure_ascii=False), encoding="utf8"
    )
    (output / "reference_comparison.json").write_text(
        json.dumps(ref_results, indent=2, ensure_ascii=False), encoding="utf8"
    )
    with (output / "field_status.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "company",
                "scope",
                "standard",
                "currency",
                "statement",
                "code",
                "start",
                "end",
                "status",
                "normalized_value",
                "selected_id",
                "reasons",
                "source_count",
            ]
        )
        for field in sorted(fields.values(), key=lambda f: f.key.model_dump_json()):
            k = field.key
            writer.writerow(
                [
                    k.basis.company,
                    k.basis.scope,
                    k.basis.standard,
                    k.basis.currency,
                    k.statement,
                    k.code,
                    k.start,
                    k.end,
                    field.status,
                    field.value,
                    field.selected_id,
                    "; ".join(field.reasons),
                    len(field.evidence),
                ]
            )
    report["inputs_unchanged"] = all(digest(p) == h for p, h in before.items())
    if not report["inputs_unchanged"]:
        raise RuntimeError("An input changed during preparation")
    (output / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(
        json.dumps(
            {
                k: v
                for k, v in report.items()
                if k not in ("statement_coverage", "primary_document_coverage")
            },
            indent=2,
        )
    )
    return fields, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="Hash-keyed reviewed primary periods",
    )
    parser.add_argument("--reference", type=Path, action="append", default=[])
    parser.add_argument("--exports", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, default=Path("data/analysis/stage3a"))
    args = parser.parse_args()
    paths = args.exports or list(Path("data/processed").glob("*/FY*/*/statements.json"))
    if not paths:
        parser.error("No extraction exports found")
    run(
        paths,
        args.output,
        json.loads(args.manifest.read_text(encoding="utf8")),
        args.reference,
    )
