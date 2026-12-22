"""Synthetic Stage 3B accounting examples. No company data."""

from datetime import date
from decimal import Decimal

import pytest

from backend.app.analysis.preparation import prepare
from backend.app.analysis.validation import (
    Rule,
    balance_rules,
    cash_rules,
    evaluate,
    field_key,
    income_rules,
    validate,
)
from backend.app.extraction import SCALE
from backend.app.schemas.analysis import Basis
from backend.app.schemas.catalog import CATALOG, StatementType
from backend.app.schemas.validation import Presentation

END = date(2025, 3, 31)
START = date(2024, 4, 1)
BASIS = Basis(
    company="Synthetic", scope="consolidated", standard="IND AS", currency="INR"
)
DOC = "a" * 64


def k(code, end=END, start=START, basis=BASIS):
    return field_key(basis, end, code, start)


def record(code, value, unit="units", **changes):
    statement = CATALOG[code].statement
    row = {
        "code": code,
        "company": BASIS.company,
        "scope": BASIS.scope,
        "standard": BASIS.standard,
        "currency": BASIS.currency,
        "statement": statement,
        "start": None if statement == StatementType.BALANCE else str(START),
        "end": str(END),
        "sha256": DOC,
        "filename": "synthetic.pdf",
        "id": code,
        "page": 1,
        "source": {"format": "pdf", "document_name": "synthetic.pdf", "page": 1},
        "label": code,
        "raw": value,
        "value": value,
        "normalized": str(Decimal(value) * SCALE[unit]) if value is not None else None,
        "unit": unit,
        "status": "unreviewed",
        "origin": "extracted",
        "method": "pdf",
        "issues": [],
    }
    return row | changes


def fields(*rows):
    f, _ = prepare(
        [
            (
                {"path": "synthetic.pdf", "sha256": DOC, "observations": list(rows)},
                "synthetic.json",
                "f" * 64,
                set(),
            )
        ]
    )
    return f


def presentation(**changes):
    return Presentation.model_validate(
        {
            "document_sha256": DOC,
            "basis": BASIS,
            "start": START,
            "end": END,
            "pages": [1],
            "notes": "Synthetic presentation",
            "income_components_complete": True,
            "pretax_bridge": "included",
            "tax_components_complete": True,
            "profit_after_tax_bridge_complete": True,
            "equity_components_complete": True,
            "cash_movement_basis": "before_fx",
            "closing_cash_bridge_complete": True,
            "other_cash_adjustments_separate": False,
            "cash_balance_comparable": True,
        }
        | changes
    )


def bs(f, code="BS-001", p=()):
    rule = next(r for r in balance_rules(f, BASIS, END) if r.code == code)
    return evaluate(f, rule, p)


def income(f, code, p=()):
    rule = next(r for r in income_rules(f, BASIS, START, END, p) if r.code == code)
    return evaluate(f, rule, p)


def cash(f, code, p=()):
    rule = next(r for r in cash_rules(f, BASIS, START, END, p) if r.code == code)
    return evaluate(f, rule, p)


@pytest.mark.parametrize(
    ("assets", "liabilities", "equity", "status"),
    [
        ("100", "40", "60", "PASS"),
        ("100", "40", "50", "FAIL"),
        ("0", "0", "0", "PASS"),
        ("10", "20", "-10", "PASS"),
    ],
)
def test_accounting_equation(assets, liabilities, equity, status):
    f = fields(
        record("total_assets", assets),
        record("total_liabilities", liabilities),
        record("total_equity", equity),
    )
    r = bs(f)
    assert r.status == status and r.difference == Decimal(assets) - Decimal(
        liabilities
    ) - Decimal(equity)
    assert len(r.input_observation_ids) == 3 and r.source_data_status == "provisional"
    assert r.inputs[0].field.evidence[0].source.page == 1


@pytest.mark.parametrize(
    ("actual", "status", "rounding"),
    [
        ("10.00", "PASS", "exact"),
        ("10.01", "PASS", "within_rounding"),
        ("10.02", "FAIL", "outside_rounding"),
    ],
)
def test_rounding_precision(actual, status, rounding):
    f = fields(
        record("total_assets", actual),
        record("total_current_assets", "5.00"),
        record("total_non_current_assets", "5.00"),
    )
    r = bs(f, "BS-002")
    assert r.status == status and r.rounding_outcome == rounding
    assert r.tolerance == Decimal("0.015")


def test_mixed_unit_exact_and_boundary():
    f = fields(
        record("total_assets", "10.0", "crores"),
        record("total_current_assets", "40.0", "millions"),
        record("total_non_current_assets", "59.5", "millions"),
    )
    r = bs(f, "BS-002")
    assert r.tolerance == 600000 and r.difference == 500000 and r.status == "PASS"


def test_missing_liabilities_independent_subtotals():
    f = fields(
        record("total_assets", "100"),
        record("total_current_liabilities", "15"),
        record("total_non_current_liabilities", "25"),
        record("total_equity", "60"),
    )
    r = bs(f)
    assert r.status == "PASS" and r.expected == 100
    subtotal = bs(f, "BS-003")
    assert (
        subtotal.status == "INSUFFICIENT_DATA"
        and subtotal.expected == 40
        and subtotal.actual is None
    )


def test_zero_is_not_missing_and_missing_is_not_zero():
    f = fields(record("total_assets", "10"), record("total_current_assets", "0"))
    r = bs(f, "BS-002")
    assert r.status == "INSUFFICIENT_DATA" and r.expected is None and r.actual == 10


def test_unrelated_statement_failure_does_not_block():
    f = fields(
        record("total_assets", "100"),
        record("total_liabilities", "50"),
        record("total_equity", "10"),
        record("total_income", "100"),
        record("revenue_operations", "90"),
        record("other_income", "10"),
    )
    assert bs(f).status == "FAIL"
    assert income(f, "IS-001", [presentation()]).status == "PASS"


def test_equity_subtotals_independent():
    f = fields(
        record("total_equity", "100"),
        record("equity_attributable_owners", "90"),
        record("non_controlling_interests", "10"),
        record("equity_share_capital", "20"),
        record("other_equity", "70"),
    )
    assert bs(f, "BS-004").status == "PASS"
    assert bs(f, "BS-006", [presentation()]).status == "PASS"
    assert bs(f, "BS-007", [presentation()]).status == "PASS"
    assert bs(f, "BS-006").status == "REVIEW_REQUIRED"


def test_expense_and_exceptional_effects():
    f = fields(
        record("profit_before_tax", "20"),
        record("total_income", "100"),
        record("total_expenses", "75"),
        record("exceptional_items", "5"),
    )
    assert (
        income(
            f, "IS-002", [presentation(pretax_bridge="subtract_exceptional_expense")]
        ).status
        == "PASS"
    )
    assert income(f, "IS-002", [presentation()]).status == "FAIL"
    assert income(f, "IS-002").status == "REVIEW_REQUIRED"


def test_income_requires_complete_presentation():
    f = fields(
        record("total_income", "90"),
        record("revenue_operations", "70"),
        record("other_income", "20"),
    )
    assert income(f, "IS-001").status == "REVIEW_REQUIRED"
    assert income(f, "IS-001", [presentation()]).status == "PASS"


def test_tax_benefit_and_missing_subtotal():
    f = fields(
        record("profit_before_tax", "100"),
        record("current_tax", "30"),
        record("deferred_tax", "-5"),
        record("profit_after_tax", "75"),
    )
    derived = income(f, "IS-003", [presentation()])
    assert (
        derived.status == "INSUFFICIENT_DATA"
        and derived.expected == 25
        and derived.actual is None
    )
    pat = income(f, "IS-004", [presentation()])
    assert pat.status == "PASS" and pat.expected == 75
    assert (
        income(f, "IS-004", [presentation(tax_components_complete=False)]).status
        == "REVIEW_REQUIRED"
    )


def test_reported_tax_subtotal_and_wrong_pat():
    f = fields(
        record("profit_before_tax", "100"),
        record("current_tax", "30"),
        record("deferred_tax", "-5"),
        record("tax_expense", "25"),
        record("profit_after_tax", "80"),
    )
    assert income(f, "IS-003", [presentation()]).status == "PASS"
    assert income(f, "IS-004", [presentation()]).status == "FAIL"


def test_review_required_tax_not_bypassed():
    f = fields(
        record("profit_before_tax", "100"),
        record("profit_after_tax", "75"),
        record("tax_expense", "25", status="review_required", issues=["manual_review"]),
        record("current_tax", "30"),
        record("deferred_tax", "-5"),
    )
    assert income(f, "IS-004", [presentation()]).status == "REVIEW_REQUIRED"


def cash_fields(net="20", closing="28", **extra):
    return fields(
        record("cash_flow_operations", "40"),
        record("cash_flow_investing", "-10"),
        record("cash_flow_financing", "-10"),
        record("net_cash_movement", net),
        record("exchange_rate_effect", "-2"),
        record("opening_cash", "10"),
        record("closing_cash", closing),
        *(record(c, v) for c, v in extra.items()),
    )


def test_cash_before_fx_and_cross_statement():
    f = cash_fields(cash_cash_equivalents="28")
    p = [presentation()]
    assert cash(f, "CF-001", p).status == "PASS"
    assert cash(f, "CF-002", p).status == "PASS"
    assert cash(f, "CF-004", p).status == "PASS"
    assert cash(f, "CF-004").status == "REVIEW_REQUIRED"


def test_cash_after_fx_no_double_counting():
    f = cash_fields(net="18")
    p = [presentation(cash_movement_basis="after_fx")]
    assert cash(f, "CF-001", p).expected == 18
    assert cash(f, "CF-002", p).expected == 28
    assert cash(f, "CF-002", p).status == "PASS"


def test_cash_adjustment_disclosed_must_exist():
    f = cash_fields(closing="33")
    p = [presentation(other_cash_adjustments_separate=True)]
    assert cash(f, "CF-002", p).status == "INSUFFICIENT_DATA"
    f = cash_fields(closing="33", other_cash_adjustments="5")
    assert cash(f, "CF-002", p).status == "PASS"
    assert (
        cash(f, "CF-002", [presentation(other_cash_adjustments_separate=None)]).status
        == "REVIEW_REQUIRED"
    )


def test_missing_fx_and_unknown_basis():
    f = cash_fields()
    assert cash(f, "CF-002").status == "REVIEW_REQUIRED"
    del f[k("exchange_rate_effect")]
    assert cash(f, "CF-002", [presentation()]).status == "INSUFFICIENT_DATA"


def test_cash_failure_and_independence():
    f = cash_fields(closing="100", cash_cash_equivalents="28")
    assert cash(f, "CF-002", [presentation()]).status == "FAIL"
    assert cash(f, "CF-004", [presentation()]).status == "FAIL"
    assert cash(f, "CF-001", [presentation()]).status == "PASS"


def test_circular_rule_and_repeated_inputs():
    f = fields(record("total_assets", "100"))
    with pytest.raises(ValueError, match="Circular"):
        evaluate(f, Rule("bad", k("total_assets"), ((k("total_assets"), 1),)))
    with pytest.raises(ValueError, match="Circular"):
        evaluate(
            f,
            Rule(
                "bad",
                k("total_assets"),
                ((k("total_equity"), 1), (k("total_equity"), -1)),
            ),
        )


def test_derived_input_rejected_even_when_value_present():
    f = fields(
        record("total_assets", "100"),
        record("total_liabilities", "40"),
        record("total_equity", "60"),
    )
    key = k("total_liabilities")
    original = f[key]
    f[key] = original.model_copy(
        update={
            "evidence": tuple(
                e.model_copy(update={"origin": "calculated"}) for e in original.evidence
            )
        }
    )
    assert bs(f).status == "REVIEW_REQUIRED"


def test_wrong_source_amount_rejected():
    f = fields(
        record("total_assets", "100"),
        record("total_liabilities", "40"),
        record("total_equity", "60"),
    )
    key = k("total_liabilities")
    f[key] = f[key].model_copy(update={"value": Decimal(80)})
    assert bs(f).status == "REVIEW_REQUIRED"


def test_mixed_reporting_basis_and_period_rejected():
    f = fields(record("total_assets", "100"))
    alternate = BASIS.model_copy(update={"scope": "standalone"})
    with pytest.raises(ValueError, match="basis"):
        evaluate(
            f,
            Rule("bad", k("total_assets"), ((k("total_equity", basis=alternate), 1),)),
        )
    with pytest.raises(ValueError, match="dates"):
        evaluate(
            f,
            Rule(
                "bad",
                k("total_assets"),
                ((k("total_equity", end=date(2024, 3, 31)), 1),),
            ),
        )


def test_immutable_inputs_repeatable_output():
    f = fields(
        record("total_assets", "100"),
        record("total_liabilities", "40"),
        record("total_equity", "60"),
    )
    before = {k: v.model_dump_json() for k, v in f.items()}
    assert validate(f) == validate(dict(reversed(list(f.items()))))
    assert before == {k: v.model_dump_json() for k, v in f.items()}
