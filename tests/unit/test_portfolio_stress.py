"""Hand-calculated stress benchmarks for credit, pricing, borrower and exposure transmission."""

from datetime import date
from decimal import Decimal, localcontext

import pytest
from pydantic import ValidationError
from test_forecast import inputs as shared_forecast_inputs
from test_portfolio_risk import (
    AS_OF,
    YEAR_END,
    assumption,
    credit,
    limit,
    loan,
    priced,
    request,
)

from backend.app.analysis.credit import ExistingDebtSchedule
from backend.app.analysis.credit_risk import CollateralInput
from backend.app.analysis.portfolio_risk import RiskHorizon
from backend.app.analysis.portfolio_stress import (
    BorrowerForecastInput,
    Covenants,
    Repricing,
    SensitivityAxis,
    Shock,
    StressRequest,
    StressScenario,
    StressTerms,
    Utilization,
    compare_stress,
    illustrative_scenarios,
    stress_sensitivity,
)

D = Decimal
inputs = shared_forecast_inputs


def point(parameter, change):
    return Shock(parameter=parameter, operation="percentage_points", change=change)


def custom(name="Adverse", shocks=(), **overrides):
    return StressScenario(
        name=name,
        methodology="Inferrable only within the independent test",
        portfolio=shocks,
        **overrides,
    )


def stress(*facilities, **kwargs):
    return StressRequest(portfolio=request(*facilities), **kwargs)


def test_hand_calculated_credit_loss_and_portfolio_limit_transition():
    facility = loan(
        "A", 1000, risk=credit([".01"], [".4"]), advisory_ref="hypothetical-source"
    )
    task = StressRequest(
        portfolio=request(facility, limits=(limit("EL", "expected_loss", ".01"),))
    )
    output = compare_stress(
        task, (custom(shocks=(point("pd", ".02"), point("lgd", ".2"))),)
    )
    metric = output.scenarios[0].comparisons[0].metrics["expected_loss"]
    assert (metric.baseline, metric.stressed, metric.absolute, metric.relative) == (
        4,
        18,
        14,
        D("3.50"),
    )
    assert output.scenarios[0].portfolio.native[0].risk.loss_to_ead == D(".018")
    assert output.scenarios[0].comparisons[0].policies[0].outcome == "newly_breached"
    assert output.scenarios[0].comparisons[0].material_facility_losses == ("A",)
    assert output.scenarios[0].facilities[0].advisory_ref == "hypothetical-source"
    assert output.rankings[0].worst == "Adverse"


def test_heterogeneous_loss_rollup_keeps_missing_and_incompatible_exposure_visible():
    task = stress(
        loan("A", 400, group_id="G", risk=credit([".01"], [".5"])),
        loan("B", 300, group_id="G", risk=credit([".02"], [".4"])),
        loan("C", 200, risk=credit([], [".3"])),
        loan(
            "D",
            100,
            risk=credit([".01", ".01"], [".4", ".4"], RiskHorizon(years=2), (100,)),
        ),
    )
    output = compare_stress(task, (custom(shocks=(point("pd", ".01"),)),))
    baseline = output.baseline.portfolio.native[0].risk
    scenario = output.scenarios[0]
    stressed = scenario.portfolio.native[0].risk
    assert baseline.known_loss == D("4.4")
    assert stressed.known_loss == D("7.6")
    assert stressed.known_exposure == 700
    assert stressed.missing_risk_exposure == 300
    assert stressed.expected_loss is None
    assert stressed.uncovered_facility_ids == ("C", "D")
    assert scenario.status == "incomplete"
    assert scenario.comparisons[0].metrics["known_loss"].absolute == D("3.2")
    group = next(
        item for item in scenario.comparisons[0].losses["group"] if item.category == "G"
    )
    assert group.complete_loss.absolute == D("3.2")
    assert output.rankings[0].ranked_best_first == ()
    assert output.rankings[0].unavailable == ("Adverse",)


def test_interest_shock_keeps_fixed_coupon_and_transmits_supported_floating_reset():
    fixed = priced(
        "fixed",
        100,
        ".10",
        0,
        ".02",
        1,
        ".01",
        ".4",
        ".1",
        kind="contractual",
        contract_ref="fixed-contract",
    )
    floating = priced(
        "floating",
        100,
        ".10",
        0,
        ".02",
        1,
        ".01",
        ".4",
        ".1",
        kind="contractual",
        contract_ref="floating-contract",
    )
    task = stress(
        fixed,
        floating,
        facility_terms={
            "fixed": StressTerms(
                capital_treatment="hold_ratio",
                provenance="Illustrative capital convention",
            ),
            "floating": StressTerms(
                repricing=Repricing(
                    mechanism="floating",
                    effective_date=AS_OF,
                    pass_through=1,
                    provenance="Test reset clause",
                ),
                capital_treatment="hold_ratio",
                provenance="Illustrative capital convention",
            ),
        },
    )
    scenario = compare_stress(
        task,
        (
            custom(
                shocks=(
                    point("facility_coupon", ".02"),
                    point("funding_cost_rate", ".02"),
                )
            ),
        ),
    ).scenarios[0]
    assert [item.stressed_coupon for item in scenario.facilities] == [
        D(".10"),
        D(".12"),
    ]
    assert scenario.facilities[0].contract_ref == "fixed-contract"
    m = scenario.comparisons[0].metrics
    assert (
        m["interest"].baseline,
        m["interest"].stressed,
        m["funding_cost"].stressed,
    ) == (20, 22, 8)
    assert m["pricing_expected_loss"].stressed == D(".8")
    assert m["risk_adjusted_profit"].stressed == D("11.2")
    assert m["economic_profit"].stressed == D("9.2")
    assert m["raroc"].absolute == D("-.10")


def test_capital_is_unavailable_without_explicit_stress_treatment():
    facility = priced(
        "A", 100, ".10", 0, ".02", 1, ".01", ".4", ".1", economic_capital=10
    )
    scenario = compare_stress(
        stress(facility), (custom(shocks=(point("funding_cost_rate", ".02"),)),)
    ).scenarios[0]
    output = scenario.portfolio.native[0].profitability
    assert output.risk_adjusted_profit == D("4.6")
    assert output.economic_capital is None
    assert output.allocated_capital_years is None
    assert output.raroc is None
    assert scenario.status == "incomplete"
    recession = compare_stress(
        stress(facility), (custom(shocks=(point("revenue_growth", "-.02"),)),)
    ).scenarios[0]
    assert recession.portfolio.native[0].profitability.allocated_capital_years is None
    assert recession.portfolio.native[0].profitability.raroc is None


def test_floating_facility_without_reset_assumptions_withholds_pricing():
    facility = priced("A", 100, ".10", 0, ".02", 1, ".01", ".4", ".1")
    terms = StressTerms(
        coupon_type="floating", provenance="Floating coupon; reset terms missing"
    )
    task = stress(facility, facility_terms={"A": terms})
    scenario = compare_stress(
        task, (custom(shocks=(point("facility_coupon", ".02"),)),)
    ).scenarios[0]
    assert scenario.facilities[0].stressed_coupon is None
    assert scenario.portfolio.native[0].profitability.interest is None
    assert scenario.portfolio.native[0].risk.expected_loss == D(".4")


def test_unknown_collateral_transmission_cannot_rank_known_baseline_loss_as_stressed():
    task = stress(loan("A", 100, security="secured", risk=credit([".01"], [".4"])))
    shock = Shock(parameter="collateral_value", operation="relative", change="-.25")
    output = compare_stress(task, (custom(shocks=(shock,)),))
    assert output.baseline.portfolio.native[0].risk.expected_loss == D(".4")
    assert output.scenarios[0].portfolio.native[0].risk.expected_loss is None
    assert output.rankings[0].worst is None


def test_collateral_haircut_recovery_bounds_and_exclusive_lgd_method():
    collateral = CollateralInput(
        market_value=assumption(150),
        haircut=assumption(".2"),
        recovery_costs=assumption(0),
    )
    facility = loan(
        "A",
        100,
        collateral=collateral,
        collateral_ref="A-property",
        security="secured",
        risk=credit([".1"], []),
    )
    output = compare_stress(
        stress(facility),
        (
            custom(
                shocks=(
                    Shock(
                        parameter="collateral_value", operation="relative", change="-.5"
                    ),
                    Shock(parameter="recovery_costs", operation="absolute", change=10),
                    point("lgd", ".2"),
                )
            ),
        ),
    )
    orig = output.baseline.portfolio.native[0].facilities[0]
    now = output.scenarios[0].portfolio.native[0].facilities[0]
    assert (orig.collateral_recovery, orig.lgd, orig.expected_loss) == (100, 0, 0)
    assert (now.collateral_recovery, now.lgd, now.expected_loss) == (50, D(".5"), 5)
    assert "sole LGD" in output.scenarios[0].facilities[0].treatments[0]
    assert output.scenarios[0].comparisons[0].metrics["expected_loss"].relative is None


def test_utilization_updates_ead_once_and_withholds_unsupported_draw_cash_flows():
    facility = loan(
        "A",
        80,
        committed=120,
        undrawn=40,
        ead=100,
        maturity=YEAR_END,
        risk=credit([".1"], [".5"]),
        kind="contractual",
        contract_ref="test-line",
    )
    task = stress(
        facility,
        facility_terms={
            "A": StressTerms(
                utilization=Utilization(
                    baseline_undrawn_ccf=".5",
                    remaining_undrawn_ccf=".5",
                    provenance="Test CCF",
                ),
                provenance="Supported draw assumption",
            )
        },
    )
    scenario = compare_stress(
        task, (custom(shocks=(point("undrawn_utilization", ".5"),)),)
    ).scenarios[0]
    view = scenario.portfolio.native[0]
    assert (
        view.exposure.outstanding,
        view.exposure.undrawn,
        view.exposure.committed,
        view.exposure.ead,
    ) == (100, 20, 120, 110)
    assert scenario.facilities[0].modeled_draw == 20
    assert view.risk.expected_loss == D("5.5")
    assert view.maturity.schedule_missing_outstanding == 100
    assert view.maturity.groups[0].exposure.outstanding == 100
    assert facility.outstanding == 80
    unknown = compare_stress(stress(facility), (scenario.scenario,)).scenarios[0]
    assert unknown.facilities[0].modeled_draw is None
    assert unknown.portfolio.native[0].exposure.ead is None
    assert unknown.comparisons[0].metrics["outstanding"].stressed is None


def test_forecast_backed_recession_reconciles_and_triggers_covenants(inputs):
    history, opening, annual = inputs
    first_end = YEAR_END
    principal = {date(year, 3, 31): assumption(100) for year in (2026, 2027, 2028)}
    source = BorrowerForecastInput(
        history=history,
        opening_overrides=opening,
        annual=(annual,) * 3,
        existing_debt=ExistingDebtSchedule(
            principal_repayments=principal, leases_already_in_principal_or_interest=True
        ),
        covenants=Covenants(min_dscr="1.25", min_cash=200),
        minimum_cash=(200,) * 3,
        source_ref="Existing borrower plan",
    )
    facility = loan(
        "A",
        100,
        money={"currency": "INR", "scale": "units"},
        risk=credit([".02"], [".4"]),
    )
    output = compare_stress(
        stress(facility, borrower_forecasts={"A": source}),
        (
            custom(
                shocks=(
                    point("revenue_growth", "-.10"),
                    point("operating_margin_before_depreciation", "-.20"),
                )
            ),
        ),
    )
    assert output.baseline.borrowers[0].years[0].dscr == 2
    scenario = output.scenarios[0]
    borrower = scenario.borrowers[0]
    row = borrower.years[0]
    assert (row.end, row.revenue, row.operating_profit, row.operating_cash) == (
        first_end,
        900,
        50,
        D("162.5"),
    )
    assert (row.cfads_proxy, row.closing_cash, row.cash_shortfall) == (
        D("92.5"),
        D("161.25"),
        D("38.75"),
    )
    with localcontext() as ctx:
        ctx.prec = 60
        assert row.dscr == D("92.5") / 120
    assert all(
        set(year.reconciliation.values()) == {0} for year in borrower.forecast.years
    )
    assert [item.outcome for item in scenario.borrower_comparisons[0].covenants] == [
        "newly_breached",
        "newly_breached",
    ]
    assert scenario.portfolio.native[0].risk.expected_loss == D(
        ".8"
    )  # No ratio-derived PD.


def test_borrower_interest_forecast_requires_explicit_pass_through(inputs):
    history, opening, annual = inputs
    source = BorrowerForecastInput(
        history=history,
        opening_overrides=opening,
        annual=(annual,) * 3,
        source_ref="Loan plan",
    )
    facility = loan("A", 100, money={"currency": "INR", "scale": "units"})
    rates = (custom(shocks=(point("borrower_interest_rate", ".02"),)),)
    missing = compare_stress(
        stress(facility, borrower_forecasts={"A": source}), rates
    ).scenarios[0]
    assert missing.borrowers[0].years[0].revenue == 1000
    assert missing.borrowers[0].years[0].cfads_proxy is None
    with_reset = source.model_copy(update={"borrower_rate_pass_through": D(".5")})
    known = compare_stress(
        stress(facility, borrower_forecasts={"A": with_reset}), rates
    ).scenarios[0]
    assert known.borrowers[0].forecast.years[0].income_statement["interest"] == 22


def test_precedence_determinism_baseline_immutability_and_presets():
    task = stress(
        loan("A", 100, risk=credit([".01"], [".4"])),
        loan("B", 100, risk=credit([".01"], [".4"])),
        loan("C", 100, sector="Retail", risk=credit([".01"], [".4"])),
    )
    case = custom(
        shocks=(point("pd", ".01"),),
        sectors={"Technology": (point("pd", ".03"),)},
        borrowers={"A": (point("pd", ".02"),)},
    )
    snapshot = task.model_dump_json()
    result = compare_stress(task, (case,))
    assert result == compare_stress(task, (case,))
    assert task.model_dump_json() == snapshot
    scenario = result.scenarios[0]
    assert [item.pd for item in scenario.portfolio.native[0].facilities] == list(
        map(D, [".03", ".04", ".02"])
    )
    assert [item.resolved_shocks[0].scope for item in scenario.facilities] == [
        "borrower",
        "sector",
        "portfolio",
    ]
    assert len(illustrative_scenarios("Technology")) == 8


def test_invalid_domain_and_coverage_change_cannot_appear_as_improvement():
    task = stress(
        loan("A", 100, committed=120, undrawn=20, risk=credit([".95"], [".4"]))
    )
    result = compare_stress(
        task,
        (
            custom("invalid", (point("pd", ".10"),)),
            custom("unknown draw", (point("undrawn_utilization", ".5"),)),
            custom("supported", (point("pd", "-.10"),)),
        ),
    )
    assert [item.status for item in result.scenarios] == [
        "invalid",
        "incomplete",
        "complete",
    ]
    assert result.scenarios[0].portfolio is None
    assert result.scenarios[1].comparisons[0].metrics["known_loss"].absolute is None
    assert result.rankings[0].worst == "supported"


def test_policy_worsening_and_resolution_keep_exact_headroom():
    facility = loan("A", 100, risk=credit([".05"], [".5"]))
    task = StressRequest(
        portfolio=request(facility, limits=(limit("EL", "expected_loss", ".02"),))
    )
    output = compare_stress(
        task,
        (
            custom("Worse", (point("pd", ".02"),)),
            custom("Better", (point("pd", "-.02"),)),
        ),
    )
    worse, better = [item.comparisons[0].policies[0] for item in output.scenarios]
    assert worse.outcome == "worsened" and worse.stressed.headroom == D("-.015")
    assert better.outcome == "resolved" and better.stressed.headroom == D(".005")


def test_one_and_two_axis_grids_rerun_engine_and_keep_invalid_cells():
    task = stress(loan("A", 1000, risk=credit([".01"], [".4"])))
    pd_axis = SensitivityAxis(
        parameter="pd",
        operation="percentage_points",
        start="-.02",
        stop=".02",
        step=".02",
    )
    lgd = SensitivityAxis(
        parameter="lgd", operation="percentage_points", start=0, stop=".2", step=".2"
    )
    one = stress_sensitivity(task, custom("One"), (pd_axis,))
    assert (one.evaluated, one.invalid, one.coverage) == (3, 1, 1)
    richer = stress_sensitivity(task, custom("Matrix"), (pd_axis, lgd))
    assert (
        richer.total_cells,
        richer.evaluated,
        richer.invalid,
        richer.incomplete,
    ) == (6, 6, 2, 0)
    losses = [
        cell.result.portfolio.native[0].risk.expected_loss
        if cell.result.portfolio
        else None
        for cell in richer.cells
    ]
    assert losses == [None, None, 4, 6, 12, 18]
    assert richer.rankings[0].worst == "Matrix · 6"
    broad = SensitivityAxis(
        parameter="pd", operation="percentage_points", start=0, stop=1, step=".01"
    )
    with pytest.raises(ValueError, match="limited"):
        stress_sensitivity(task, custom("Too broad"), (broad,))
    with pytest.raises(ValidationError, match="absolute changes"):
        Shock(parameter="pd", operation="absolute", change=1)
