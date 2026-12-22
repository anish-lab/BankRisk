"""Compare Stage 3B outcomes against independently recorded arithmetic and inputs."""

import argparse
import csv
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from backend.app.extraction import SCALE
from backend.app.schemas.validation import ValidationResult


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def parse_expected(row):
    """Parse expected amounts in explicit unit/currency, retaining legacy *_crores support."""
    generic = ("expected", "actual", "tolerance")
    legacy = ("expected_crores", "actual_crores", "tolerance_crores")
    has_generic = any(c in row for c in generic)
    has_legacy = any(c in row for c in legacy)
    if has_generic and has_legacy:
        raise ValueError("Cannot mix generic and *_crores columns in expected row")
    if not has_generic and not has_legacy:
        raise ValueError("Expected row missing amount columns")
    if has_generic:
        unit = row.get("unit")
        if not unit or unit not in SCALE:
            raise ValueError(f"Missing or unsupported expected unit: {unit!r}")
        cols = generic
    else:
        unit = row.get("unit") or "crores"
        if unit != "crores":
            raise ValueError(f"Legacy *_crores columns conflict with unit: {unit!r}")
        cols = legacy
    scale = SCALE[unit]
    amounts = tuple(Decimal(row[c]) * scale if row.get(c) else None for c in cols)
    currency = row.get("currency") or None
    return (*amounts, unit, currency)


def compare(results, expected, references):
    """Measure output correctness and source agreement as separate conditions."""
    index = {(r.rule_id, str(r.target.end)): r for r in results}
    if len(index) != len(results):
        raise ValueError("Benchmark must contain a single document and reporting basis")
    entries = []
    for ref in expected:
        k = (ref["rule_id"], ref["end"])
        r = index.get(k)
        if r is None:
            entries.append({"rule": k, "outcome": "missing_result"})
            continue

        exp, act, tol, _unit, currency = parse_expected(ref)
        currency_ok = currency is None or r.target.basis.currency == currency
        formula_ok = (
            currency_ok
            and r.status == ref["status"]
            and r.expected == exp
            and r.actual == act
            and r.tolerance == tol
            and r.difference
            == (
                act - exp
                if act is not None and exp is not None and tol is not None
                else None
            )
        )
        source_results = []
        for inp in r.inputs:
            if not inp.source_eligible:
                continue
            f = inp.field
            e = next(e for e in f.evidence if e.observation_id == f.selected_id)
            matches = [
                x
                for x in references
                if x["status"] == "confirmed"
                and x["sha256"] == e.document_sha256
                and x["company"] == f.key.basis.company
                and x["scope"] == f.key.basis.scope
                and x["statement"] == f.key.statement
                and x["code"] == f.key.code
                and x["end"] == str(f.key.end)
                and x["start"] == str(f.key.start or "")
                and x["page"] == str(e.source.page)
                and x["filename"] == e.source.document_name
                and x["currency"] == f.key.basis.currency
                and x["unit"] == e.unit
                and "".join(x["label"].split()) == "".join(e.original_label.split())
            ]
            matched = bool(matches) and all(
                Decimal(x["value"]) == e.reported_value
                and Decimal(x["value"]) * SCALE[x["unit"]] == f.value
                for x in matches
            )
            source_results.append(
                {
                    "input": f.key.code,
                    "observation_id": e.observation_id,
                    "matched": matched,
                }
            )
        source_ok = bool(source_results) and all(x["matched"] for x in source_results)
        entries.append(
            {
                "rule": k,
                "status": r.status,
                "formula_and_outcome_match": formula_ok,
                "available_source_inputs_match": source_ok,
                "source_results": source_results,
                "outcome": "match" if formula_ok and source_ok else "mismatch",
            }
        )
    extra = set(index) - {(r["rule_id"], r["end"]) for r in expected}
    return {
        "entries": entries,
        "extra_results": sorted(extra),
        "counts": Counter(e["outcome"] for e in entries),
        "status_counts": Counter(e.get("status", "missing") for e in entries),
        "completed_equations_matched": sum(
            e.get("status") in ("PASS", "FAIL") and e["outcome"] == "match"
            for e in entries
        ),
        "unavailable_outcomes_matched": sum(
            e.get("status") == "INSUFFICIENT_DATA" and e["outcome"] == "match"
            for e in entries
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--expected", type=Path, required=True)
    parser.add_argument("--reference", type=Path, action="append", required=True)
    parser.add_argument(
        "--rules", nargs="+", help="Explicit subset of rule identifiers"
    )
    parser.add_argument(
        "--standard", help="Restrict comparison to one accounting standard"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = [
        ValidationResult.model_validate(r)
        for r in json.loads(args.results.read_text(encoding="utf8"))
    ]
    if args.rules:
        results = [r for r in results if r.rule_id in args.rules]
    if args.standard:
        results = [r for r in results if r.target.basis.standard == args.standard]
    report = compare(
        results,
        read_csv(args.expected),
        [r for p in args.reference for r in read_csv(p)],
    )
    if not args.output.resolve().is_relative_to(Path("data/analysis").resolve()):
        raise ValueError("Output must be under data/analysis")
    args.output.write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps({k: v for k, v in report.items() if k != "entries"}, indent=2))
    if (
        report["extra_results"]
        or report["counts"].get("mismatch")
        or report["counts"].get("missing_result")
    ):
        raise SystemExit(1)
