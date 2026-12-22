"""Additional Stage 3B boundaries and independent source comparison."""

from decimal import Decimal

import pytest

from backend.app.analysis.preparation import prepare
from backend.app.analysis.validation import balance_rules, evaluate
from backend.app.schemas.analysis import Basis
from scripts.benchmark_validation import compare
from tests.unit.test_validation import (
    DOC,
    END,
    bs,
    cash,
    cash_fields,
    fields,
    presentation,
    record,
)


def test_inclusive_rounding_boundary():
    records = [
        record("total_assets", "100.02"),
        record("total_current_liabilities", "20.00"),
        record("total_non_current_liabilities", "30.00"),
        record("total_equity", "50.00"),
    ]
    result = bs(fields(*records))
    assert result.difference == result.tolerance == Decimal("0.02")
    assert result.status == "PASS" and result.rounding_outcome == "within_rounding"
    records[0] = record("total_assets", "100.03")
    assert bs(fields(*records)).status == "FAIL"


def test_other_adjustment_included_in_net():
    f = cash_fields(net="23", closing="33", other_cash_adjustments="5")
    p = [presentation(cash_movement_basis="after_fx_with_adjustments")]
    assert cash(f, "CF-001", p).status == "PASS"
    assert cash(f, "CF-002", p).status == "PASS"
    with pytest.raises(ValueError, match="added again"):
        presentation(
            cash_movement_basis="after_fx_with_adjustments",
            other_cash_adjustments_separate=True,
        )


def test_benchmark_rejects_balanced_but_wrong_source_input():
    r = bs(
        fields(
            record("total_assets", "100"),
            record("total_liabilities", "40"),
            record("total_equity", "60"),
        )
    )
    expected = [
        {
            "rule_id": "BS-001",
            "end": "2025-03-31",
            "status": "PASS",
            "expected_crores": "0.00001",
            "actual_crores": "0.00001",
            "tolerance_crores": "0.00000015",
        }
    ]
    references = [
        {
            "status": "confirmed",
            "sha256": DOC,
            "company": "Synthetic",
            "scope": "consolidated",
            "statement": "balance_sheet",
            "code": code,
            "label": code,
            "end": "2025-03-31",
            "start": "",
            "page": "1",
            "filename": "synthetic.pdf",
            "currency": "INR",
            "unit": "units",
            "value": value,
        }
        for code, value in [
            ("total_assets", "100"),
            ("total_liabilities", "41"),
            ("total_equity", "60"),
        ]
    ]
    report = compare([r], expected, references)
    assert report["entries"][0]["formula_and_outcome_match"]
    assert not report["entries"][0]["available_source_inputs_match"]
    assert report["counts"]["mismatch"] == 1


def test_benchmark_supports_generic_currency_and_unit():
    usd_basis = Basis(
        company="Synthetic", scope="consolidated", standard="IFRS", currency="USD"
    )
    rows = [
        record("total_assets", "100.0", "millions", currency="USD", standard="IFRS"),
        record("total_liabilities", "40.0", "millions", currency="USD", standard="IFRS"),
        record("total_equity", "60.0", "millions", currency="USD", standard="IFRS"),
    ]
    prepared, _ = prepare(
        [
            (
                {"path": "synthetic.pdf", "sha256": DOC, "observations": rows},
                "synthetic.json",
                "f" * 64,
                set(),
            )
        ]
    )
    rule = next(r for r in balance_rules(prepared, usd_basis, END) if r.code == "BS-001")
    r = evaluate(prepared, rule)
    references = [
        {
            "status": "confirmed",
            "sha256": DOC,
            "company": "Synthetic",
            "scope": "consolidated",
            "statement": "balance_sheet",
            "code": code,
            "label": code,
            "end": "2025-03-31",
            "start": "",
            "page": "1",
            "filename": "synthetic.pdf",
            "currency": "USD",
            "unit": "millions",
            "value": value,
        }
        for code, value in [
            ("total_assets", "100.0"),
            ("total_liabilities", "40.0"),
            ("total_equity", "60.0"),
        ]
    ]
    expected = [
        {
            "rule_id": "BS-001",
            "end": "2025-03-31",
            "status": "PASS",
            "unit": "millions",
            "currency": "USD",
            "expected": "100.0",
            "actual": "100.0",
            "tolerance": "0.15",
        }
    ]
    report = compare([r], expected, references)
    assert report["counts"]["match"] == 1
    assert report["entries"][0]["formula_and_outcome_match"]
    assert report["entries"][0]["available_source_inputs_match"]

    wrong_currency = [expected[0] | {"currency": "EUR"}]
    mismatch = compare([r], wrong_currency, references)
    assert not mismatch["entries"][0]["formula_and_outcome_match"]
    assert mismatch["counts"]["mismatch"] == 1


def test_benchmark_rejects_invalid_unit_or_mixed_columns():
    r = bs(
        fields(
            record("total_assets", "100"),
            record("total_liabilities", "40"),
            record("total_equity", "60"),
        )
    )
    with pytest.raises(ValueError, match="unit"):
        compare(
            [r],
            [
                {
                    "rule_id": "BS-001",
                    "end": "2025-03-31",
                    "status": "PASS",
                    "unit": "zillions",
                    "expected": "100",
                    "actual": "100",
                    "tolerance": "1.5",
                }
            ],
            [],
        )
    with pytest.raises(ValueError, match="mix"):
        compare(
            [r],
            [
                {
                    "rule_id": "BS-001",
                    "end": "2025-03-31",
                    "status": "PASS",
                    "expected": "100",
                    "expected_crores": "0.00001",
                }
            ],
            [],
        )
