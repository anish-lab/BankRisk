from datetime import date
from decimal import Decimal

import pytest

from backend.app.analysis.forecast import HistoricalInputs, Input, forecast
from backend.app.analysis.forecast_readiness import readiness
from backend.app.analysis.forecast_scenarios import (
    Scenario,
    SensitivityAxis,
    compare_scenarios,
    funding_requirements,
    illustrative_scenarios,
    rank_impacts,
    sensitivity,
)
from backend.app.schemas.analysis import Basis


def manual(value):
    return Input(
        value=value,
        source="manual",
        status="user_supplied",
        methodology="Synthetic benchmark",
    )


@pytest.fixture
def case():
    history = HistoricalInputs(
        basis=Basis(
            company="Synthetic", scope="standalone", currency="INR", standard="IND AS"
        ),
        end=date(2025, 3, 31),
        opening={},
        suggestions={},
        unavailable={},
    )
    opening = {
        "revenue": 100,
        "cash": 10,
        "receivables": 0,
        "inventory": 0,
        "fixed_assets": 50,
        "payables": 0,
        "debt": 10,
        "retained_earnings": 5,
        "total_assets": 60,
        "total_liabilities": 10,
        "total_equity": 50,
    }
    assumptions = {
        "revenue_growth": 0,
        "operating_margin_before_depreciation": ".20",
        "cost_of_sales_share": ".4",
        "tax_rate": 0,
        "capex_share": ".3",
        "depreciation_rate": ".1",
        "receivable_days": 0,
        "inventory_days": 0,
        "payable_days": 0,
        "closing_debt": 10,
        "interest_rate": ".1",
        "dividend_payout": 0,
    }
    base = Scenario(
        name="Base",
        kind="base",
        annual=tuple({k: manual(v) for k, v in assumptions.items()} for _ in range(3)),
    )
    return history, {k: manual(v) for k, v in opening.items()}, base


def changed(base, name, kind, **inputs):
    return Scenario(
        name=name,
        kind=kind,
        annual=(
            base.annual[0] | {k: manual(v) for k, v in inputs.items()},
            *base.annual[1:],
        ),
    )


def test_scenario_benchmark_and_isolation(case):
    history, opening, base = case
    saved = base.model_dump_json()
    cases = [
        base,
        changed(base, "Optimistic", "optimistic", revenue_growth=".1"),
        changed(base, "Pessimistic", "pessimistic", revenue_growth="-.1"),
        changed(base, "Loss", "custom", operating_margin_before_depreciation="-.1"),
    ]
    outcomes = compare_scenarios(history, cases, opening_overrides=opening)
    # At opening PPE 50, depreciation is 5; interest is 1 and tax is zero.
    # With zero WC change and dividends, CFO is operating income + 5 - 1.
    for row, expected in zip(
        outcomes,
        [
            (100, 15, 14, 19, -30, -1, 10, 1),
            (110, 17, 16, 21, -33, -2, 10, 2),
            (90, 13, 12, 17, -27, 0, 10, 0),
            (100, -15, -16, -11, -30, -31, 10, 31),
        ],
        strict=True,
    ):
        assert (
            tuple(
                row.comparison[0].values[key]
                for key in (
                    "revenue",
                    "operating_profit",
                    "net_income",
                    "operating_cash_flow",
                    "investing_cash_flow",
                    "closing_cash",
                    "debt",
                    "funding_gap",
                )
            )
            == expected
        )
        assert row.forecast == forecast(
            history, row.scenario.annual, opening_overrides=opening
        )
        assert row.readiness.complete
    presets = illustrative_scenarios(base)
    assert [p.kind for p in presets] == ["base", "optimistic", "pessimistic", "custom"]
    assert presets[1].annual[0]["revenue_growth"].value == Decimal(".05")
    assert presets[2].annual[0]["interest_rate"].value == Decimal(".11")
    presets[3].annual[0].clear()
    assert base.model_dump_json() == saved


def test_funding_floor_growth_and_recovery(case):
    history, opening, base = case
    model = forecast(history, base.annual, opening_overrides=opening)
    requirements = funding_requirements(model, [5, 5, 5])
    assert [y.closing_cash_before_additional_funding for y in requirements.years] == [
        -1,
        -12,
        -23,
    ]
    assert [y.annual_gap for y in requirements.years] == [6, 17, 28]
    assert [y.incremental_funding for y in requirements.years] == [6, 11, 11]
    assert [y.cfads_proxy for y in requirements.years] == [-10, -10, -10]
    recovery = forecast(
        history,
        [
            base.annual[0],
            base.annual[1] | {"capex_share": manual(0)},
            base.annual[2] | {"capex_share": manual(".4")},
        ],
        opening_overrides=opening,
    )
    funded = funding_requirements(recovery, [5, 5, 5])
    assert [y.surplus_or_shortfall for y in funded.years] == [-6, 13, -8]
    assert [y.incremental_funding for y in funded.years] == [6, 0, 2]
    assert [y.cumulative_funding for y in funded.years] == [6, 6, 8]
    assert funded.peak_requirement == 8 and funded.first_shortfall == date(2026, 3, 31)
    assert all(y.balance_sheet["debt"] == 10 for y in recovery.years)
    with pytest.raises(ValueError, match="nonnegative"):
        funding_requirements(model, [-1, 0, 0])


def test_sensitivity_matrix_and_direct_model(case):
    history, opening, base = case
    growth = SensitivityAxis(
        assumption="revenue_growth", start=0, stop=".1", step=".1", year=1
    )
    interest = SensitivityAxis(
        assumption="interest_rate", start=0, stop=".1", step=".1", year=1
    )
    grid = sensitivity(
        history,
        base,
        [growth, interest],
        "closing_cash",
        year=1,
        opening_overrides=opening,
    )
    # Cash = 10 + 0.2R - 10i - 0.3R, with R = 100 or 110.
    assert grid.base_value == -1
    assert [cell.value for cell in grid.cells] == [0, -1, -1, -2]
    assert [cell.absolute_change for cell in grid.cells] == [1, 0, 0, -1]
    assert [cell.percentage_change for cell in grid.cells] == [100, 0, 0, -100]
    for cell in grid.cells:
        varied = base.annual[0] | dict(
            zip(
                ("revenue_growth", "interest_rate"),
                cell.applied_assumptions,
                strict=True,
            )
        )
        direct = forecast(
            history, (varied, *base.annual[1:]), opening_overrides=opening
        )
        assert cell.value == direct.years[0].balance_sheet["cash"]
    axis = growth.model_copy(update={"stop": Decimal(".2")})
    one = sensitivity(
        history, base, [axis], "closing_cash", year=1, opening_overrides=opening
    )
    two = sensitivity(
        history, base, [interest], "closing_cash", year=1, opening_overrides=opening
    )
    assert [row.max_absolute_change for row in rank_impacts([two, one])] == [2, 1]


def test_sensitivity_invalid_unavailable_and_zero_base(case):
    history, opening, base = case
    rate = SensitivityAxis(
        assumption="interest_rate", start="-.1", stop=".1", step=".1"
    )
    zero = changed(base, "Zero", "base", interest_rate=0)
    model = sensitivity(
        history, zero, [rate], "closing_cash", year=1, opening_overrides=opening
    )
    assert model.base_value == 0
    assert [cell.status for cell in model.cells] == [
        "invalid",
        "available",
        "available",
    ]
    assert model.cells[2].absolute_change == -1
    assert model.cells[2].percentage_change is None
    assert model.cells[2].percentage_unavailable_reason == "Base outcome is zero"
    opening.pop("cash")
    incomplete = sensitivity(
        history, base, [rate], "peak_funding", opening_overrides=opening
    )
    assert (
        incomplete.base_value is None and incomplete.cells[-1].status == "unavailable"
    )
    funding = funding_requirements(
        forecast(history, base.annual, opening_overrides=opening)
    )
    assert funding.peak_requirement is None and funding.shortfall_timing == "unknown"
    with pytest.raises(ValueError, match="41"):
        sensitivity(
            history, base, [rate.model_copy(update={"step": Decimal(".001")})], "debt"
        )


def test_readiness_precise_blockers_and_historical_override(case):
    history, opening, base = case
    del opening["receivables"]
    missing = {k: v for k, v in base.annual[0].items() if k != "interest_rate"}
    model = forecast(history, (missing, *base.annual[1:]), opening_overrides=opening)
    ready = readiness(history, model)
    assert not ready.complete and not ready.failed_reconciliations
    assert (
        set(ready.opening_overrides) == set(opening) and ready.historical_opening == {}
    )
    assert len(ready.requirements) == 2
    opening_gap, annual_gap = ready.requirements
    assert (opening_gap.kind, opening_gap.name) == ("opening_balance", "receivables")
    assert (annual_gap.kind, annual_gap.name) == ("annual_assumption", "interest_rate")
    assert "income_statement.revenue" not in {p.path for p in annual_gap.blocks}
    assert any(
        p.path == "balance_sheet.cash" and p.end == date(2028, 3, 31)
        for p in opening_gap.blocks
    )
    assert any(
        p.path == "income_statement.net_income" and p.end == date(2026, 3, 31)
        for p in annual_gap.blocks
    )
    assert all(
        p.end == date(2026, 3, 31)
        for p in annual_gap.blocks
        if p.path == "income_statement.net_income"
    )


def test_readiness_covers_every_individual_model_input(case):
    history, opening, base = case
    for missing in opening:
        model = forecast(
            history,
            base.annual,
            opening_overrides={k: v for k, v in opening.items() if k != missing},
        )
        report = readiness(history, model)
        assert len(report.requirements) == 1 and report.requirements[0].blocks
    for missing in base.annual[0]:
        many = tuple(
            {k: v for k, v in year.items() if k != missing} for year in base.annual
        )
        model = forecast(history, many, opening_overrides=opening)
        assert len(readiness(history, model).requirements) == 3


def test_scheduled_financing_is_distinct_from_cash_floor_gap(case):
    history, opening, base = case
    with_debt = changed(base, "Explicit debt", "custom", closing_debt=20)
    result = compare_scenarios(
        history, [base, with_debt], opening_overrides=opening, minimum_cash=[5, 5, 5]
    )
    unfunded, explicit = result
    assert unfunded.funding.borrowing_treatment == "no_positive_net_borrowing"
    assert explicit.funding.borrowing_treatment == "scheduled_net_borrowing"
    year = explicit.funding.years[0]
    assert year.scheduled_net_borrowing == 10
    assert year.closing_cash_before_additional_funding == Decimal("8.5")
    assert year.surplus_or_shortfall == Decimal("3.5") and year.incremental_funding == 0
    assert explicit.forecast.years[0].balance_sheet["debt"] == 20


def test_working_capital_and_capex_axes_change_cash_through_schedules(case):
    history, opening, base = case
    days = SensitivityAxis(
        assumption="receivable_days", start=0, stop=365, step=365, year=1
    )
    capex = SensitivityAxis(
        assumption="capex_share", start=".3", stop=".4", step=".1", year=1
    )
    result = sensitivity(
        history, base, [days, capex], "closing_cash", year=1, opening_overrides=opening
    )
    # One year of receivables ties up all 100 of revenue, and another 10% capex costs 10.
    assert [cell.value for cell in result.cells] == [-1, -11, -101, -111]


def test_illustrative_scenarios_clamp_to_valid_bounds_and_disclose(case):
    history, opening, base = case
    edged = Scenario(
        name="Base",
        kind="base",
        annual=tuple(
            year
            | {
                "revenue_growth": manual("-.98"),
                "operating_margin_before_depreciation": manual(".99"),
                "cost_of_sales_share": manual(0),
                "interest_rate": manual(".005"),
            }
            for year in base.annual
        ),
    )
    presets = illustrative_scenarios(edged)
    opt, pess = presets[1], presets[2]
    assert opt.annual[0]["interest_rate"].value == 0
    assert "clamped" in opt.annual[0]["interest_rate"].methodology
    assert opt.annual[0]["operating_margin_before_depreciation"].value == 1
    assert "clamped" in opt.annual[0]["operating_margin_before_depreciation"].methodology
    assert pess.annual[0]["revenue_growth"].value == -1
    assert "clamped" in pess.annual[0]["revenue_growth"].methodology
    outcomes = compare_scenarios(history, presets, opening_overrides=opening)
    assert all(row.readiness.complete for row in outcomes)


def test_peak_funding_sensitivity_and_negative_earnings_tax_floor(case):
    history, opening, base = case
    taxed_loss = Scenario(
        name="TaxedBase",
        kind="base",
        annual=tuple(year | {"tax_rate": manual(".25")} for year in base.annual),
    )
    capex = SensitivityAxis(
        assumption="capex_share", start=".2", stop=".4", step=".1", year=1
    )
    sens = sensitivity(
        history,
        taxed_loss,
        [capex],
        "peak_funding",
        opening_overrides=opening,
        minimum_cash=[5, 5, 5],
    )
    # Linked 3-year half-even benchmark (dep = 10% opening PPE, tax = 25% of positive PBT):
    # Y1 capex 20/30/40 -> Y1 cash 5.5/-4.5/-14.5, PPE 65/75/85
    # Y2 dep 6.5/7.5/8.5, tax 3.12/2.88/2.62, cash -8.62/-18.38/-28.12, PPE 88.5/97.5/106.5
    # Y3 dep 8.85/9.75/10.65, tax 2.54/2.31/2.09, cash -22.16/-31.69/-41.21
    # Peak funding gap vs floor 5 = 27.16/36.69/46.21 (tax shield reduces delta from +/-10).
    assert sens.base_value == Decimal("36.69")
    assert [c.value for c in sens.cells] == [
        Decimal("27.16"),
        Decimal("36.69"),
        Decimal("46.21"),
    ]
    assert [c.absolute_change for c in sens.cells] == [
        Decimal("-9.53"),
        Decimal(0),
        Decimal("9.52"),
    ]
    loss = changed(taxed_loss, "Loss", "custom", operating_margin_before_depreciation="-.1")
    loss_res = compare_scenarios(history, [loss], opening_overrides=opening)[0]
    assert loss_res.forecast.years[0].income_statement["taxes"] == 0
    assert loss_res.forecast.years[0].income_statement["net_income"] == -16
    assert loss_res.funding.years[0].cfads_proxy == -40


def test_readiness_distinguishes_suggestion_availability(case):
    history, opening, base = case
    missing_y1 = {k: v for k, v in base.annual[0].items() if k != "revenue_growth"}
    model = forecast(history, (missing_y1, *base.annual[1:]), opening_overrides=opening)
    report = readiness(history, model)
    assert len(report.requirements) == 1
    req = report.requirements[0]
    assert req.kind == "annual_assumption" and req.name == "revenue_growth"
    assert "historical suggestion" not in req.reason.lower()
