from datetime import date
from decimal import Decimal, localcontext

import pytest
from pydantic import ValidationError

from backend.app.analysis.forecast import (
    HistoricalInputs,
    Input,
    forecast,
    historical_inputs,
)
from backend.app.schemas.analysis import Basis, Evidence, FieldKey, PreparedField

BASIS = Basis(
    company="Synthetic", scope="consolidated", standard="IND AS", currency="INR"
)
END = date(2025, 3, 31)


def manual(value):
    return Input(
        value=value,
        source="manual",
        methodology="Hand-calculated synthetic benchmark",
        status="user_supplied",
    )


@pytest.fixture
def inputs():
    opening = {
        "revenue": 1000,
        "cash": 100,
        "receivables": 100,
        "inventory": 50,
        "fixed_assets": 400,
        "payables": 50,
        "debt": 200,
        "retained_earnings": 200,
        "total_assets": 650,
        "total_liabilities": 250,
        "total_equity": 400,
    }
    annual = {
        "revenue_growth": 0,
        "operating_margin_before_depreciation": ".3",
        "cost_of_sales_share": ".5",
        "tax_rate": ".25",
        "capex_share": ".1",
        "depreciation_rate": ".1",
        "receivable_days": 0,
        "inventory_days": 0,
        "payable_days": 0,
        "closing_debt": 200,
        "interest_rate": ".1",
        "dividend_payout": ".5",
    }
    history = HistoricalInputs(
        basis=BASIS, end=END, opening={}, suggestions={}, unavailable={}
    )
    return (
        history,
        {k: manual(v) for k, v in opening.items()},
        {k: manual(v) for k, v in annual.items()},
    )


@pytest.mark.parametrize("horizon", [3, 5])
def test_hand_reconciled_three_statement_benchmark(inputs, horizon):
    history, opening, assumptions = inputs
    result = forecast(history, [assumptions] * horizon, opening_overrides=opening)
    expected = [
        # PAT, CFO, investing, financing, cash, PPE, retained earnings, assets
        ("180", "320", "-100", "-90", "230", "460", "290", "690"),
        ("175.50", "221.50", "-100", "-87.75", "263.75", "514", "377.75", "777.75"),
        ("171.45", "222.85", "-100", "-85.72", "300.88", "562.60", "463.48", "863.48"),
        ("167.80", "224.06", "-100", "-83.90", "341.04", "606.34", "547.38", "947.38"),
        ("164.53", "225.16", "-100", "-82.26", "383.94", "645.71", "629.65", "1029.65"),
    ]
    for year, values in zip(result.years, expected[:horizon], strict=True):
        assert (
            year.income_statement["net_income"],
            year.cash_flow["operating"],
            year.cash_flow["investing"],
            year.cash_flow["financing"],
            year.balance_sheet["cash"],
            year.balance_sheet["fixed_assets"],
            year.balance_sheet["retained_earnings"],
            year.balance_sheet["total_assets"],
        ) == tuple(map(Decimal, values))
    assert len(result.years) == horizon
    assert all(
        year.status == "complete" and set(year.reconciliation.values()) == {0}
        for year in result.years
    )
    with localcontext() as ctx:
        ctx.prec = 8
        assert (
            forecast(history, [assumptions] * horizon, opening_overrides=opening)
            == result
        )


def test_growth_working_capital_financing_and_explicit_shortfall(inputs):
    history, opening, assumptions = inputs
    assumptions |= {
        "revenue_growth": manual(".1"),
        "operating_margin_before_depreciation": manual(".15"),
        "cost_of_sales_share": manual(".7"),
        "receivable_days": manual(365),
        "inventory_days": manual(365),
        "payable_days": manual(0),
        "closing_debt": manual(100),
        "interest_rate": manual("1"),
        "capex_share": manual(".2"),
    }
    year = forecast(history, [assumptions] * 3, opening_overrides=opening).years[0]
    assert year.income_statement["revenue"] == 1100
    assert year.income_statement["net_income"] == -25
    assert (
        year.income_statement["taxes"]
        == year.schedules["retained_earnings"]["dividends"]
        == 0
    )
    assert year.schedules["working_capital"]["movement"] == 1770
    assert year.schedules["debt"]["net_borrowing"] == -100
    assert year.schedules["debt"]["interest"] == 150
    assert year.funding_shortfall == 1975
    assert year.balance_sheet["debt"] == 100
    assert set(year.reconciliation.values()) == {0}


def test_missing_and_unbalanced_opening(inputs):
    history, opening, assumptions = inputs
    missing = {k: v for k, v in assumptions.items() if k != "inventory_days"}
    year = forecast(history, [missing] * 3, opening_overrides=opening).years[0]
    assert year.status == "incomplete" and year.balance_sheet["cash"] is None
    assert year.income_statement["net_income"] == 180
    assert "Missing assumption inventory_days" in year.diagnostics
    opening["total_equity"] = manual(399)
    year = forecast(history, [assumptions] * 3, opening_overrides=opening).years[0]
    assert (
        year.status == "unbalanced"
        and year.reconciliation["closing_balance_sheet"] == 1
    )
    with pytest.raises(ValueError, match="three to five"):
        forecast(history, [assumptions] * 2)
    with pytest.raises((TypeError, ValidationError)):
        manual(0.1)


def test_historical_unknown_is_not_zero(inputs):
    _, _, assumptions = inputs
    unavailable = PreparedField(
        key=FieldKey(
            basis=BASIS, statement="balance_sheet", code="inventories", end=END
        ),
        status="review_required",
    )
    history = historical_inputs([unavailable], BASIS, END)
    assert (
        "inventory" not in history.opening
        and "inventory_days" not in history.suggestions
    )
    assert all(
        y.status == "incomplete" for y in forecast(history, [assumptions] * 3).years
    )


def test_historical_suggestions_keep_basis_and_manual_precedence():
    def revenue(year, value, basis=BASIS):
        evidence = Evidence(
            observation_id=str(year),
            document_path="fixture.pdf",
            document_sha256="a" * 64,
            export_sha256="b" * 64,
            export_path="fixture.json",
            source={"format": "pdf", "document_name": "fixture.pdf", "page": 1},
            original_label="Revenue",
            raw_text=str(value),
            reported_value=value,
            normalized_value=value,
            unit="units",
            extraction_status="unreviewed",
            origin="extracted",
            source_check="matched",
        )
        return PreparedField(
            key=FieldKey(
                basis=basis,
                statement="income_statement",
                code="revenue_operations",
                start=date(year - 1, 4, 1),
                end=date(year, 3, 31),
            ),
            status="provisional",
            value=value,
            selected_id=evidence.observation_id,
            evidence=(evidence,),
        )

    older, latest = revenue(2024, 100), revenue(2025, 110)
    incompatible = revenue(2024, 500, BASIS.model_copy(update={"scope": "standalone"}))
    history = historical_inputs([older, latest, incompatible], BASIS, END)
    suggestion = history.suggestions["revenue_growth"]
    assert suggestion.value == Decimal(".1")
    assert suggestion.evidence == (latest, older)
    assert forecast(history, [{}, {}, {}]).years[0].income_statement["revenue"] is None
    result = forecast(
        history, [{"revenue_growth": manual(".2")}, {}, {}], use_suggestions=True
    )
    assert result.years[0].income_statement["revenue"] == 132
    assert result.years[1].income_statement["revenue"] == Decimal("145.20")
    assert (
        "revenue_growth"
        not in historical_inputs([latest, incompatible], BASIS, END).suggestions
    )
