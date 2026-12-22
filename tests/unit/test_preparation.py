"""Synthetic financial records. No private report dependencies."""

import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from backend.app.analysis.preparation import eligibility, make_key, prepare
from scripts.prepare_financials import run


def row(code="total_assets", value="10", **changes):
    r = {
        "code": code,
        "company": "Synthetic Limited",
        "scope": "consolidated",
        "standard": "IND AS",
        "currency": "INR",
        "statement": "balance_sheet",
        "start": None,
        "end": "2025-03-31",
        "sha256": "a" * 64,
        "filename": "r.pdf",
        "page": 1,
        "id": code,
        "source": {"format": "pdf", "document_name": "r.pdf", "page": 1},
        "label": code,
        "raw": value or "",
        "value": value,
        "normalized": str(Decimal(value) * 10000000) if value is not None else None,
        "unit": "crores",
        "status": "unreviewed",
        "issues": [],
        "origin": "extracted",
        "method": "pdf",
    }
    return r | changes


def doc(rows, digest="a" * 64, path="r.pdf", flags=()):
    return (
        {"path": path, "sha256": digest, "observations": rows},
        Path("export.json"),
        "f" * 64,
        set(flags),
    )


def second(r, **changes):
    return (
        r
        | {
            "sha256": "b" * 64,
            "filename": "s.pdf",
            "source": {"format": "pdf", "document_name": "s.pdf", "page": 1},
        }
        | changes
    )


def lookup(docs, r, **kwargs):
    fields, errors = prepare(docs, **kwargs)
    return fields[make_key(r)], fields, errors


def test_primary_and_equivalent_scales():
    a = row()
    b = second(a, unit="millions", value="100", raw="100")
    primary = {
        "a" * 64: {"end": "2025-03-31", "page": 1},
        "b" * 64: {"end": "2026-03-31", "page": 1},
    }
    p, _, _ = lookup(
        [doc([b], "b" * 64, "s.pdf"), doc([a])], a, primary_periods=primary
    )
    assert p.status == "provisional" and p.value == 100000000
    assert p.selected_id.startswith("a" * 64) and len(p.evidence) == 2
    assert p.accounting_validation == "pending"


def test_conflict_and_metric_specific_eligibility():
    a = row()
    b = second(a, value="20", raw="20", normalized="200000000")
    good = row("total_current_assets")
    p, fields, _ = lookup([doc([a, good]), doc([b], "b" * 64, "s.pdf")], a)
    assert p.value is None and p.status == "review_required"
    assert (
        eligibility(fields, [make_key(a), make_key(good)]).status == "review_required"
    )
    assert eligibility(fields, [make_key(good)]).status == "provisional"


def test_rounding_overlap_is_provisional():
    a = row()
    b = second(a, unit="millions", value="104", raw="104", normalized="104000000")
    p, _, _ = lookup([doc([a]), doc([b], "b" * 64, "s.pdf")], a)
    assert (
        p.status == "provisional"
        and "rounding_intervals_overlap_assumption" in p.reasons
    )


@pytest.mark.parametrize(
    "change",
    [
        {"normalized": "1"},
        {"raw": "11"},
        {"origin": "estimated"},
        {"method": "ocr"},
        {"status": "review_required"},
        {"source": {"format": "pdf", "document_name": "r.pdf", "page": 2}},
        {"unit": "unknown"},
        {"value": "NaN"},
        {"value": 0.1},
    ],
)
def test_invalid_observation_does_not_enter_analysis(change):
    a = row(**change)
    p, _, _ = lookup([doc([a])], a)
    assert p.status == "review_required" and p.value is None


def test_manual_flag_blocks_comparative_fallback():
    a = row()
    b = second(a)
    p, _, _ = lookup(
        [doc([a], flags=("total_assets",)), doc([b], "b" * 64, "s.pdf")], a
    )
    assert p.status == "review_required" and p.value is None


def test_missing_and_zero_are_distinct():
    a = row(value="0")
    p, fields, _ = lookup([doc([a])], a)
    assert p.value == 0
    k = make_key(row("total_equity"))
    assert fields[k].status == "insufficient_data" and fields[k].value is None
    assert eligibility(fields, [k]).status == "insufficient_data"


@pytest.mark.parametrize(
    "changes",
    [
        {"currency": "USD"},
        {"scope": "standalone"},
        {"standard": "IFRS"},
        {"company": "Different"},
    ],
)
def test_basis_mismatch(changes):
    a = row()
    b = row("total_equity", **changes)
    _, fields, _ = lookup([doc([a, b])], a)
    with pytest.raises(ValueError, match="incompatible"):
        eligibility(fields, [make_key(a), make_key(b)])


def test_history_must_be_requested():
    a = row()
    b = row(end="2024-03-31")
    _, fields, _ = lookup([doc([a, b])], a)
    with pytest.raises(ValueError, match="historical"):
        eligibility(fields, [make_key(a), make_key(b)])
    assert (
        eligibility(fields, [make_key(a), make_key(b)], historical=True).status
        == "provisional"
    )


def test_reference_mismatch_blocks_only_affected_input():
    a = row()
    reference = {
        k: str(a[k] or "")
        for k in (
            "sha256",
            "company",
            "scope",
            "statement",
            "code",
            "start",
            "end",
            "filename",
            "page",
            "currency",
            "unit",
            "label",
        )
    }
    reference.update(status="confirmed", value="11")
    p, _, _ = lookup([doc([a])], a, references=[reference])
    assert p.status == "review_required" and p.evidence[0].source_check == "mismatch"
    reference["value"] = "10"
    p, _, _ = lookup([doc([a])], a, references=[reference])
    assert p.status == "provisional" and p.evidence[0].source_check == "matched"


def test_prepare_immutable_and_deterministic():
    a = row()
    d = doc([a, row("total_equity"), row(code="bad")])
    original = deepcopy(d)
    fields, errors = prepare([d])
    assert d == original and len(errors) == 1
    other, _ = prepare([doc(list(reversed(d[0]["observations"])))])
    assert fields == other


def test_workbook_provenance():
    a = row(
        filename="r.xlsx",
        page=None,
        source={
            "format": "xlsx",
            "document_name": "r.xlsx",
            "sheet": "Balance Sheets",
            "cell": "B9",
        },
        method="xlsx",
    )
    p, _, _ = lookup([doc([a], path="r.xlsx")], a)
    assert p.evidence[0].source.cell == "B9" and p.status == "provisional"


def test_normal_entry_point_and_checksum(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from backend.app.analysis.preparation import digest

    raw = Path("r.pdf")
    raw.write_bytes(b"synthetic report")
    h = digest(raw)
    entry = Path("statements.json")
    entry.write_text(json.dumps(doc([row(sha256=h)], digest=h)[0]))
    before = entry.read_bytes()
    fields, summary = run([entry], "data/analysis/test", {}, [])
    assert summary["inputs_unchanged"] and entry.read_bytes() == before
    assert any(f.value == 100000000 for f in fields.values())
    raw.write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        run([entry], "data/analysis/test", {}, [])
