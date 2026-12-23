"""Synthetic examples only. No company reports are read or written."""

from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.app.schemas.catalog import CATALOG, load_catalog
from backend.app.schemas.financial import Company, Observation, Statement

SOURCE = {"format": "pdf", "document_name": "synthetic.pdf", "page": 1}
VALUE = {
    "code": "total_assets",
    "original_label": "Assets",
    "raw_text": "0",
    "reported_value": "0",
    "origin": "extracted",
    "unit": "crores",
    "source": SOURCE,
}
BASE = {
    "company_id": uuid4(),
    "document_id": uuid4(),
    "statement_type": "balance_sheet",
    "reporting_scope": "consolidated",
    "period_type": "annual",
    "fiscal_year": "FY2025",
    "period_end": "2025-03-31",
    "currency": "INR",
    "reporting_unit": "crores",
}


def test_catalog():
    assert len(CATALOG) == 70
    assert {key for key, item in CATALOG.items() if item.measure == "per_share"} == {
        "basic_eps",
        "diluted_eps",
    }
    assert all(code == item.code for code, item in CATALOG.items())


@pytest.mark.parametrize("count", [0, 2])
def test_invalid_catalog(tmp_path, count):
    path = tmp_path / "fields.yaml"
    row = "- {code: test, statement: balance_sheet, measure: money, definition: Test}\n"
    path.write_text(row * count or "[]")
    with pytest.raises(ValueError, match="unique"):
        load_catalog(path)


def test_company():
    assert Company(legal_name=" Synthetic ").legal_name == "Synthetic"
    with pytest.raises(ValidationError):
        Company(legal_name=" ")


def test_exact_json_roundtrip():
    amount = "-12345678901234567890123456789.0012300"
    obs = VALUE | {"raw_text": amount, "reported_value": amount}
    statement = Statement(**BASE, metrics=[obs])
    result = Statement.model_validate_json(statement.model_dump_json())
    assert result == statement
    assert str(result.metrics[0].reported_value) == amount
    assert result.metrics[0].normalized_value is None
    assert result.validation_status == "pending"
    assert result.verification_status == "unreviewed"


def test_absent_is_not_zero():
    missing = Observation(
        code="total_assets",
        unit="crores",
        origin="extracted",
        missing_reason="Not disclosed",
    )
    assert missing.reported_value is missing.normalized_value is None
    assert Observation(**VALUE).reported_value == Decimal(0)


@pytest.mark.parametrize(
    "change",
    [
        {"reported_value": 0.1},
        {"reported_value": True},
        {"reported_value": "NaN"},
        {"normalized_value": "Infinity"},
        {"code": "unknown"},
        {"confidence": "1.1"},
        {"unit": "arbitrary"},
        {"source": None},
        {"source": SOURCE | {"page": 0}},
        {"raw_text": ""},
        {"reported_value": None},
        {"missing_reason": "unavailable"},
        {"reported_value": None, "missing_reason": "missing", "normalized_value": 0},
        {
            "reported_value": None,
            "missing_reason": "missing",
            "verification_status": "verified",
        },
        {"code": "basic_eps"},
        {"origin": "manually_corrected"},
        {"origin": "calculated"},
        {
            "origin": "estimated",
            "method": "test",
            "input_ids": [uuid4()],
            "verification_status": "verified",
        },
        {"extra_field": 1},
    ],
)
def test_bad_observation(change):
    with pytest.raises(ValidationError):
        Observation(**(VALUE | change))


@pytest.mark.parametrize(
    "change",
    [
        {"currency": "BAD"},
        {"reporting_scope": "group"},
        {"period_start": "2024-04-01"},
        {"statement_type": "income_statement"},
        {"period_end": "2025-02-29"},
        {"statement_type": "cash_flow", "period_start": "2025-04-01"},
        {"version": 0},
        {"metrics": [VALUE, VALUE]},
        {"verification_status": "verified"},
        {"metrics": [VALUE], "verification_status": "verified"},
        {"metrics": [VALUE | {"code": "total_income"}]},
    ],
)
def test_bad_statement(change):
    with pytest.raises(ValidationError):
        Statement(**(BASE | change))


@pytest.mark.parametrize(
    "kind,code", [("income_statement", "basic_eps"), ("cash_flow", "opening_cash")]
)
def test_period_statement(kind, code):
    source = {
        "format": "xlsx",
        "document_name": "synthetic.xlsx",
        "sheet": "Test",
        "cell": "B12",
    }
    obs = VALUE | {
        "code": code,
        "unit": "units",
        "source": source,
        "verification_status": "verified",
    }
    data = BASE | {
        "statement_type": kind,
        "period_start": "2024-04-01",
        "metrics": [obs],
        "verification_status": "verified",
        "reporting_scope": "standalone",
    }
    statement = Statement(**data)
    assert statement.metrics[0].source.cell == "B12"
    assert statement.validation_status == "pending"


def test_correction_retains_original():
    old = Observation(**VALUE)
    new = Observation(
        **(
            VALUE
            | {
                "origin": "manually_corrected",
                "reported_value": "2",
                "supersedes": old.metric_id,
                "method": "Read original cell",
            }
        )
    )
    assert old.reported_value == 0 and new.reported_value == 2
    assert new.supersedes == old.metric_id != new.metric_id
    with pytest.raises(ValidationError):
        old.reported_value = Decimal(2)
