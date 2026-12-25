"""Independent synthetic deal benchmarks; amounts are in a common fictional unit."""

from datetime import date
from decimal import Decimal, localcontext

import pytest
from pydantic import ValidationError

from backend.app.analysis.credit import ExistingDebtSchedule
from backend.app.analysis.credit_risk import CollateralInput
from backend.app.analysis.deal_structuring import (
    BankConstraints,
    BorrowerConstraints,
    DealGrid,
    DealSearch,
    GridRange,
    RiskCurve,
    search_deals,
)
from backend.app.analysis.forecast import HistoricalInputs, Input, anniversary
from backend.app.analysis.forecast_scenarios import Scenario, compare_scenarios
from backend.app.analysis.loan_pricing import (
    BankEconomicsInput,
    evaluate_loan_profitability,
)
from backend.app.analysis.loan_structuring import build_amortization_schedule
from backend.app.schemas.analysis import Basis

D = Decimal
ORIGIN = date(2025, 3, 31)


def assumption(value):
    return Input(
        value=value,
        source="manual",
        methodology="Independent synthetic case",
        status="user_supplied",
    )


def scenarios():
    history = HistoricalInputs(
        basis=Basis(
            company="Synthetic", scope="consolidated", standard="IND AS", currency="INR"
        ),
        end=ORIGIN,
        opening={},
        suggestions={},
        unavailable={},
    )
    opening = {
        k: assumption(v)
        for k, v in {
            "revenue": 1000,
            "cash": 100,
            "receivables": 0,
            "inventory": 0,
            "fixed_assets": 100,
            "payables": 0,
            "debt": 0,
            "retained_earnings": 0,
            "total_assets": 200,
            "total_liabilities": 0,
            "total_equity": 200,
        }.items()
    }
    annual = {
        k: assumption(v)
        for k, v in {
            "revenue_growth": 0,
            "operating_margin_before_depreciation": "0.20",
            "cost_of_sales_share": "0.40",
            "tax_rate": 0,
            "capex_share": 0,
            "depreciation_rate": 0,
            "receivable_days": 0,
            "inventory_days": 0,
            "payable_days": 0,
            "closing_debt": 0,
            "interest_rate": 0,
            "dividend_payout": 0,
        }.items()
    }
    adverse = {**annual, "operating_margin_before_depreciation": assumption("0.08")}
    return compare_scenarios(
        history,
        (
            Scenario(name="Base", kind="base", annual=(annual,) * 3),
            Scenario(name="Adverse", kind="pessimistic", annual=(adverse,) * 3),
        ),
        opening_overrides=opening,
    )


def request(**changes):
    base, _ = scenarios()
    dates = {anniversary(ORIGIN, n): assumption(0) for n in (1, 2, 3)}
    cents = ("0.02",) * 3
    loss = ("0.50",) * 3
    return DealSearch(
        **(
            {
                "grid": DealGrid(
                    principal=GridRange(start=120),
                    rate=GridRange(start=".05", stop=".15", step=".05"),
                    tenure_months=GridRange(start=12, stop=24, step=12),
                ),
                "origination_date": ORIGIN,
                "amount_unit": "synthetic units",
                "assumptions": "Fully specified synthetic borrower; all transaction assumptions illustrative.",
                "borrower": BorrowerConstraints(
                    minimum_net_funding=120,
                    maximum_requested_facility=150,
                    min_dscr="1.6",
                ),
                "bank": BankConstraints(
                    methodology="Illustrative screening",
                    min_raroc="0.10",
                    min_economic_profit=0,
                ),
                "scenarios": (base,),
                "forecast_excludes_facility": True,
                "existing_debt": ExistingDebtSchedule(
                    principal_repayments=dates,
                    interest_payments=dates,
                    lease_obligations=dates,
                ),
                "risk": RiskCurve(
                    methodology="Explicit synthetic PD/LGD",
                    provenance="illustrative",
                    pd_values=cents,
                    lgd_values=loss,
                ),
                "economics": BankEconomicsInput(
                    cost_of_funds_rate=assumption(".04"),
                    annual_operating_cost=assumption(1),
                    pd_values=cents,
                    lgd_values=loss,
                    tax_rate=assumption(0),
                    economic_capital_ratio=assumption(".10"),
                    cost_of_capital_rate=assumption(".10"),
                ),
                "weights": {"borrower_cost": D("2"), "raroc": D("1")},
            }
            | changes
        )
    )


def test_exhaustive_grid_independent_financial_benchmark():
    case = request()
    result = search_deals(case)
    assert result.total_search_space == result.evaluated == 6
    assert result.coverage == 1
    assert result.counts == {
        "feasible": 2,
        "infeasible": 4,
        "incomplete": 0,
        "invalid": 0,
    }
    assert result.frontier == (4, 6)
    assert {
        choice.purpose: choice.candidate_ordinal for choice in result.alternatives
    } == {
        "borrower_cost": 4,
        "bank_return": 6,
        "risk": 4,
        "balanced": 4,
    }
    # 10%, 1y: 200/132 < 1.6 although 12 - 4.8 - 1 - 1.2 = 5 before capital charge.
    unaffordable = result.candidates[2]
    assert unaffordable.profitability.total_risk_adjusted_profit == D("5")
    assert {c.name for c in unaffordable.checks if c.status == "fail"} == {"dscr"}
    # 5%, 2y: annual opening exposure 120 and 60, 0.02 and 0.0196 marginal PD.
    unprofitable = result.candidates[1]
    assert unprofitable.profitability.total_risk_adjusted_profit == D("-1.988")
    assert unprofitable.profitability.total_economic_profit == D("-3.788")
    assert {c.name for c in unprofitable.checks if c.status == "fail"} == {
        "min_raroc",
        "min_economic_profit",
    }
    feasible = result.candidates[3]
    assert feasible.borrower_cost == D("18")
    assert feasible.risk.total_undiscounted_el == D("1.788")
    assert feasible.profitability.total_economic_profit == D("5.212")
    with localcontext() as ctx:
        ctx.prec = 60
        assert feasible.profitability.raroc == D("7.012") / 18
    # Closing cash = baseline [300, 500] +120 draw - cumulative [72, 138] service.
    years = feasible.affordability[0].years
    assert [row.cash_after_proposed_service for row in years] == [D(348), D(482)]
    assert [row.post_loan_debt_to_ebitda_proxy for row in years] == [D(".30"), D(0)]
    assert feasible.schedule == build_amortization_schedule(feasible.terms)
    econ = BankEconomicsInput.model_validate(
        case.economics.model_dump()
        | {"pd_values": ("0.02",) * 2, "lgd_values": ("0.50",) * 2},
    )
    assert feasible.profitability == evaluate_loan_profitability(
        feasible.schedule, econ
    )


def test_borrower_cash_does_not_assume_lender_tax_savings():
    base = request()
    grid = base.grid.model_copy(
        update={
            "rate": GridRange(start=".10"),
            "tenure_months": GridRange(start=24),
            "upfront_fee": GridRange(start=2),
            "annual_commitment_fee": GridRange(start=1),
        }
    )
    bank_economics = base.economics.model_copy(update={"tax_rate": assumption(".25")})
    (candidate,) = search_deals(request(grid=grid, economics=bank_economics)).candidates
    # Cash: 118 draw, then 73 and 67 service. Lender taxable profit is 8.00 + 3.012.
    assert [
        row.cash_after_proposed_service for row in candidate.affordability[0].years
    ] == [D(345), D(478)]
    assert candidate.schedule.principal_reconciliation_diff == 0
    assert candidate.schedule.rows[-1].closing_principal == 0
    assert sum(year.tax_expense for year in candidate.profitability.years) == D("2.753")
    assert candidate.profitability.total_risk_adjusted_profit == D("8.259")


def test_binding_constraints_and_net_financing_floor():
    base = request()
    grid = base.grid.model_copy(
        update={
            "rate": GridRange(start=".10"),
            "tenure_months": GridRange(start=24),
            "upfront_fee": GridRange(start=0, stop=1, step=1),
        }
    )
    policy = base.borrower.model_copy(update={"min_operating_cash": D(348)})
    bank = base.bank.model_copy(
        update={"min_economic_profit": D("5.212"), "max_ecl": D("1.788")}
    )
    result = search_deals(request(grid=grid, borrower=policy, bank=bank))
    full, partial = result.candidates
    assert full.status == "feasible"
    assert {c.name for c in full.checks if c.headroom == 0} == {
        "minimum_funding",
        "cash_buffer",
        "min_economic_profit",
        "max_ecl",
    }
    assert partial.net_funding == 119 and partial.funding_status == "partial"
    assert partial.status == "infeasible"
    assert "minimum_funding" in result.rejection_counts


def test_missing_inputs_and_incomplete_horizon_are_excluded():
    base = request()
    grid = base.grid.model_copy(
        update={"rate": GridRange(start=".10"), "tenure_months": GridRange(start=48)}
    )
    risk = base.risk.model_copy(
        update={"pd_values": (D(".02"),) * 4, "lgd_values": (D(".5"),) * 4}
    )
    result = search_deals(request(grid=grid, existing_debt=None, risk=risk))
    (candidate,) = result.candidates
    assert candidate.status == "incomplete"
    assert candidate.profitability is not None
    assert "uncovered_loan_years:Base" in candidate.missing
    assert "existing_debt_schedule:Base:2026-03-31" in candidate.missing
    assert result.frontier == result.alternatives == ()


def test_adverse_failure_and_unknown_overlay():
    base = request()
    grid = base.grid.model_copy(
        update={"rate": GridRange(start=".10"), "tenure_months": GridRange(start=24)}
    )
    policy = base.borrower.model_copy(
        update={"require_adverse": True, "required_scenarios": ("Adverse",)}
    )
    (absent,) = search_deals(request(grid=grid, borrower=policy)).candidates
    assert (
        absent.status == "incomplete" and "required_adverse_scenario" in absent.missing
    )
    (stressed,) = search_deals(
        request(grid=grid, borrower=policy, scenarios=scenarios())
    ).candidates
    assert stressed.status == "infeasible"
    assert any(
        check.name == "dscr"
        and check.context.startswith("Adverse")
        and check.status == "fail"
        for check in stressed.checks
    )
    (guarded,) = search_deals(
        request(grid=grid, forecast_excludes_facility=False)
    ).candidates
    assert guarded.status == "incomplete" and not guarded.affordability


def test_collateral_allocation_changes_loss_and_coverage():
    base = request()
    grid = base.grid.model_copy(
        update={
            "rate": GridRange(start=".10"),
            "tenure_months": GridRange(start=24),
            "collateral_share": GridRange(start=".50", stop="1", step=".50"),
        }
    )
    collateral = CollateralInput(
        market_value=assumption(80),
        haircut=assumption(".25"),
        recovery_costs=assumption(0),
    )
    bank = base.bank.model_copy(update={"min_collateral_coverage": D(".40")})
    risk = base.risk.model_copy(update={"lgd_values": ()})
    lower, higher = search_deals(
        request(grid=grid, collateral=collateral, bank=bank, risk=risk)
    ).candidates
    # Recovery is 30/60. Loss is 2% x 90 + 1.96% x 30 vs 2% x 60 + 1.96% x 0.
    assert lower.risk.total_undiscounted_el == D("2.388")
    assert higher.risk.total_undiscounted_el == D("1.2")
    assert lower.status == "infeasible" and higher.status == "feasible"
    assert next(
        check.actual
        for check in higher.checks
        if check.name == "min_collateral_coverage"
    ) == D(".50")


def test_pareto_dominance_duplicate_objectives_and_truncation():
    base = request()
    grid = base.grid.model_copy(
        update={
            "rate": GridRange(start=".10"),
            "tenure_months": GridRange(start=24),
            "structures": ("equal_principal", "equal_payment", "interest_only_bullet"),
            "grace_periods": GridRange(start=0, stop=1, step=1),
        }
    )
    # Both bullet grace settings produce identical schedules. The earlier one represents the vector.
    borrower = base.borrower.model_copy(update={"min_dscr": D(1)})
    full = search_deals(request(grid=grid, borrower=borrower, weights=None))
    assert full.candidates[4].objectives == full.candidates[5].objectives
    assert not {5, 6}.intersection(full.frontier)
    bullet_only = grid.model_copy(update={"structures": ("interest_only_bullet",)})
    tied = search_deals(request(grid=bullet_only, borrower=borrower, weights=None))
    assert tied.frontier == (1,)
    assert all(choice.purpose != "balanced" for choice in full.alternatives)
    truncated = search_deals(request(grid=grid, borrower=borrower, evaluation_limit=2))
    assert (
        truncated.truncated
        and truncated.evaluated == 2
        and truncated.total_search_space == 6
    )
    assert truncated.candidates == full.candidates[:2]
    assert truncated == search_deals(
        request(grid=grid, borrower=borrower, evaluation_limit=2)
    )


@pytest.mark.parametrize(
    "params",
    [
        {"start": 2, "stop": 1, "step": 1},
        {"start": 1, "stop": 2, "step": ".30"},
        {"start": 1, "step": 0},
        {"start": "1e-19"},
    ],
)
def test_invalid_ranges(params):
    with pytest.raises(ValidationError):
        GridRange(**params)


def test_invalid_candidate_and_search_limit():
    base = request()
    with pytest.raises(ValidationError):
        request(evaluation_limit=1001)
    grid = base.grid.model_copy(
        update={
            "tenure_months": GridRange(start=13),
            "rate": GridRange(start=".10"),
        }
    )
    result = search_deals(request(grid=grid))
    assert result.counts["invalid"] == 1 and not result.frontier
    assert "multiple" in result.candidates[0].invalid_reason
    huge = DealGrid(
        principal=GridRange(start=1, stop="100000000000000000", step=".01"),
        rate=GridRange(start=".1"),
        tenure_months=GridRange(start=24),
    )
    sampled = search_deals(request(grid=huge, evaluation_limit=2))
    assert sampled.total_search_space == 9999999999999999901
    assert sampled.truncated and sampled.evaluated == 2


def test_subannual_grace_fees_and_stub_year_bank_limit():
    base = request()
    grid = base.grid.model_copy(
        update={
            "rate": GridRange(start=".12"),
            "tenure_months": GridRange(start=18),
            "frequencies": ("semi_annual",),
            "grace_periods": GridRange(start=1),
            "upfront_fee": GridRange(start=2),
            "annual_commitment_fee": GridRange(start=4),
        }
    )
    borrower = base.borrower.model_copy(update={"minimum_net_funding": D(118)})
    (candidate,) = search_deals(request(grid=grid, borrower=borrower)).candidates
    # Contract: 6% per half-year; grace then 60 + 60 principal, 2 fee per period.
    assert [row.principal for row in candidate.schedule.rows] == [D(0), D(60), D(60)]
    assert candidate.borrower_cost == D(26)  # 7.20 + 7.20 + 3.60 + 2 upfront + 6 fees
    assert candidate.affordability[0].years[0].cash_after_proposed_service == D(
        "339.60"
    )
    assert candidate.affordability[0].years[1].cash_after_proposed_service == D("474")
    assert candidate.status == "incomplete"
    assert "stub_year_bank_economics_not_prorated" in candidate.missing
    assert next(c for c in candidate.checks if c.name == "min_raroc").actual is None


def test_unusable_debt_does_not_turn_into_an_affordability_breach():
    base = request()
    debt = base.existing_debt.model_copy(
        update={
            "interest_payments": {
                anniversary(ORIGIN, 1): assumption(-200),
                anniversary(ORIGIN, 2): assumption(0),
            },
        }
    )
    grid = base.grid.model_copy(
        update={"rate": GridRange(start=".10"), "tenure_months": GridRange(start=24)}
    )
    (candidate,) = search_deals(request(grid=grid, existing_debt=debt)).candidates
    assert candidate.status == "incomplete"
    assert "unusable_existing_debt_schedule:Base:2026-03-31" in candidate.missing
    assert candidate.affordability[0].years[0].combined_debt_service is None
    assert all(check.status != "fail" for check in candidate.checks)


def test_mismatched_forecast_period_is_not_rebased():
    base = request()
    source = base.scenarios[0]
    shifted = source.model_copy(
        update={
            "forecast": source.forecast.model_copy(
                update={"opening_end": date(2025, 6, 30)}
            )
        }
    )
    grid = base.grid.model_copy(
        update={"rate": GridRange(start=".10"), "tenure_months": GridRange(start=24)}
    )
    (candidate,) = search_deals(request(grid=grid, scenarios=(shifted,))).candidates
    assert candidate.status == "incomplete"
    assert "unaligned_forecast:Base" in candidate.missing
    assert not candidate.affordability
