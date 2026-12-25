"""Independent synthetic checks using Block A's fully specified borrower."""

from decimal import Decimal

import pytest
from test_deal_structuring import ORIGIN, assumption
from test_deal_structuring import request as deal_request

from backend.app.analysis.counterfactual_credit import (
    AdvisorRequest,
    OperationalCase,
    advise_credit,
)
from backend.app.analysis.deal_structuring import DealGrid, GridRange
from backend.app.analysis.forecast import anniversary
from backend.app.analysis.loan_structuring import LoanTerms

D = Decimal
END = anniversary(ORIGIN, 1)


def terms(**changes):
    return LoanTerms(
        **(
            {
                "principal": 120,
                "annual_interest_rate": ".10",
                "tenure_months": 12,
                "origination_date": ORIGIN,
                "structure": "equal_principal",
            }
            | changes
        )
    )


def grid(rate=".10", months=None, principal=None, **kwargs):
    return DealGrid(
        principal=principal or GridRange(start=120),
        rate=rate if isinstance(rate, GridRange) else GridRange(start=rate),
        tenure_months=months or GridRange(start=12),
        **kwargs,
    )


def advise(assessment=None, original=None, **kwargs):
    return advise_credit(
        AdvisorRequest(
            assessment=assessment or deal_request(),
            original_terms=original or terms(),
            **kwargs,
        )
    )


def requirements(result, name, end=None):
    return {
        row.action: row.amount
        for row in result.isolated_requirements
        if row.constraint == name
        and (end is None or row.context.endswith(end.isoformat()))
    }


def test_independent_affordability_shortfalls():
    base = deal_request()
    borrower = base.borrower.model_copy(
        update={"min_interest_coverage": D(20), "min_operating_cash": D(300)}
    )
    result = advise(base.model_copy(update={"borrower": borrower}))
    # At 120 principal and 10%, 132 service and 200 CFADS require 11.20 more CFADS or 7 less service.
    assert requirements(result, "dscr", END) == {
        "additional_cfads": D("11.2"),
        "debt_service_reduction": D(7),
    }
    assert requirements(result, "interest_coverage", END) == {"additional_ebit": D(40)}
    assert requirements(result, "cash_buffer", END) == {
        "additional_closing_cash": D(12)
    }
    cash = next(row for row in result.diagnostics if row.check.name == "cash_buffer")
    assert cash.period_end == END and cash.scenario == "Base"
    assert cash.check.limit == 300 and cash.check.actual == 288
    assert cash.absolute_shortfall == 12 and cash.relative_shortfall == D(".04")
    assert cash.evidence["closing_cash_after_service"] == 288


def test_leverage_and_ecl_requirements():
    base = deal_request()
    case = base.model_copy(
        update={
            "borrower": base.borrower.model_copy(
                update={"max_debt_to_ebitda": D(".20")}
            ),
            "bank": base.bank.model_copy(update={"max_ecl": D(1)}),
        }
    )
    result = advise(case, terms(tenure_months=24))
    assert requirements(result, "leverage", END) == {
        "debt_reduction": D(20),
        "additional_ebitda": D(100),
    }
    assert requirements(result, "max_ecl") == {"required_ecl_reduction": D(".788")}


def test_rate_isolation_can_introduce_a_different_failure():
    base = deal_request()
    case = base.model_copy(
        update={"bank": base.bank.model_copy(update={"max_rate": D(".06")})}
    )
    result = advise(
        case,
        terms(annual_interest_rate=".05"),
        permitted=grid(
            rate=GridRange(start=".05", stop=".08", step=".01"),
        ),
    )
    # One year: pretax income 6 less 7 modeled costs. Target requires 1.2 on 12 capital.
    assert requirements(result, "min_raroc") == {
        "tested_rate_meeting_raroc": D(".07"),
        "required_net_funding_or_operating_cost_savings": D("2.2"),
    }
    (rate,) = [
        alt
        for alt in result.deal_alternatives
        if alt.candidate.terms.annual_interest_rate == D(".07")
    ]
    assert "min_raroc" in rate.resolved
    assert "max_rate" in rate.newly_failed
    assert any(item.startswith("dscr@") for item in rate.remaining_failed)
    assert rate.candidate.status == "infeasible" and result.feasible_deal_order == ()


def test_single_tenure_remediation_and_locked_rate():
    result = advise(
        permitted=grid(
            rate=GridRange(start=".05", stop=".15", step=".05"),
            months=GridRange(start=12, stop=24, step=12),
        ),
        locked=("annual_interest_rate",),
        max_changes=2,
    )
    (alternative,) = result.deal_alternatives
    assert [change.lever for change in alternative.changes] == ["tenure_months"]
    assert (
        result.original.status == "infeasible"
        and alternative.candidate.status == "feasible"
    )
    assert alternative.candidate.profitability.total_economic_profit == D("5.212")
    assert alternative.candidate.risk.total_undiscounted_el == D("1.788")
    assert "dscr@Base:2026-03-31" in alternative.resolved
    assert alternative.combined_net_funding == 120
    assert result.feasible_deal_order == (0,)


def test_joint_remediation_ranking_and_truncation():
    kwargs = {
        "original": terms(annual_interest_rate=".05"),
        "permitted": grid(
            rate=GridRange(start=".05", stop=".15", step=".05"),
            months=GridRange(start=12, stop=24, step=12),
        ),
        "max_changes": 2,
    }
    result = advise(**kwargs)
    assert result.total_alternatives == result.evaluated == 5
    assert result.deal_alternatives[3].candidate.status == "feasible"
    assert result.deal_alternatives[4].candidate.status == "feasible"
    assert result.feasible_deal_order == (3,)
    weighted = advise(
        **kwargs, change_costs={"annual_interest_rate": D(2), "tenure_months": D(3)}
    )
    assert weighted.feasible_deal_order == (3, 4)
    assert [weighted.deal_alternatives[i].change_cost for i in (3, 4)] == [D(4), D(5)]
    partial = advise(**kwargs, evaluation_limit=2)
    assert (
        partial.evaluated == 2 and partial.total_alternatives == 5 and partial.truncated
    )
    assert partial.coverage == D(".4") and not partial.feasible_deal_order
    assert partial == advise(**kwargs, evaluation_limit=2)
    with pytest.raises(ValueError, match="explicit cost"):
        advise(**kwargs, change_costs={"tenure_months": D(3)})


def test_partial_funding_and_categorical_moves():
    result = advise(
        original=terms(tenure_months=24),
        permitted=grid(
            months=GridRange(start=24),
            principal=GridRange(start=100),
            structures=("equal_principal", "interest_only_bullet"),
        ),
    )
    reduced, bullet = result.deal_alternatives
    assert (
        reduced.candidate.funding_status == "partial"
        and reduced.candidate.status == "infeasible"
    )
    assert "minimum_funding" in reduced.newly_failed
    assert bullet.candidate.terms.structure == "interest_only_bullet"
    assert bullet.changes[0].revised == "interest_only_bullet"
    assert bullet.changes[0].normalized_distance == 1


def test_missing_information_priority_and_unavailable_metrics():
    base = deal_request()
    case = base.model_copy(
        update={
            "existing_debt": None,
            "risk": None,
            "economics": None,
            "unresolved_inputs": ("actual_rating", "actual_collateral", "actual_lgd"),
            "bank": base.bank.model_copy(update={"min_collateral_coverage": D(".5")}),
        }
    )
    result = advise(case)
    assert result.original.status == "incomplete"
    requests = {item.code: item for item in result.information_requests}
    assert {
        "principal_repayments",
        "interest_payments",
        "lease_obligations",
        "pd",
        "lgd",
        "collateral",
    } <= requests.keys()
    assert requests["interest_payments"].blocked_checks == 2
    assert requests["interest_payments"].blocks == ("dscr", "interest_coverage")
    assert not result.isolated_requirements
    dscr = next(row for row in result.diagnostics if row.check.name == "dscr")
    assert dscr.absolute_shortfall is None and dscr.check.actual is None
    assert "principal_repayments" in dscr.missing


def test_zero_or_negative_denominators_and_losses():
    base = deal_request()
    zero = advise(
        base, terms(annual_interest_rate=0, tenure_months=24, grace_periods=1)
    )
    first = next(
        row
        for row in zero.diagnostics
        if row.check.name == "dscr" and row.period_end == END
    )
    assert (
        first.evidence["combined_debt_service"] == 0
        and first.absolute_shortfall is None
    )
    assert not requirements(zero, "interest_coverage")
    neg = advise(
        base.model_copy(update={"explicit_cfads": {"Base": {END: assumption(-10)}}})
    )
    assert requirements(neg, "dscr", END) == {"additional_cfads": D("221.2")}
    bad = base.existing_debt.model_copy(
        update={"interest_payments": {END: assumption(-1)}}
    )
    unavailable = advise(base.model_copy(update={"existing_debt": bad}))
    assert any(
        item.code == "interest_payments" for item in unavailable.information_requests
    )
    assert not requirements(unavailable, "interest_coverage")


def test_operating_and_equity_assumptions_rerun_linked_statements():
    base = deal_request()
    case = OperationalCase(
        name="Funded efficiency case",
        rationale="Hypothetical operating improvement and funded paid-in equity.",
        overrides={
            "Base": {
                END: {
                    "operating_margin_before_depreciation": assumption(".30"),
                    "capex_share": assumption(".02"),
                    "receivable_days": assumption("3.65"),
                }
            }
        },
        opening_equity=assumption(10),
    )
    result = advise(
        base, terms(principal=115, tenure_months=24), operational_cases=(case,)
    )
    (alternative,) = result.operational_alternatives
    assert (
        alternative.candidate.status == "feasible"
        and result.original.funding_status == "partial"
    )
    assert (
        alternative.combined_net_funding == 125
        and alternative.original_funding_requirement == 120
    )
    rerun = alternative.revised_assessment.scenarios[0].forecast
    year = rerun.years[0]
    assert alternative.origination_equity_financing_cash_flow == 10
    assert (
        base.scenarios[0].forecast.opening["cash"].value
        + alternative.origination_equity_financing_cash_flow
        == rerun.opening["cash"].value
    )
    assert year.cash_flow["financing"] == 0
    assert (
        rerun.opening["cash"].value == 110
        and rerun.opening["retained_earnings"].value == 0
    )
    assert year.income_statement["operating_profit"] == 300
    assert year.cash_flow["operating"] == 290 and year.cash_flow["investing"] == -20
    assert (
        year.balance_sheet["cash"] == 380
        and year.balance_sheet["retained_earnings"] == 300
    )
    assert (
        year.balance_sheet["total_assets"] == year.balance_sheet["total_equity"] == 510
    )
    assert (
        alternative.candidate.affordability[0].years[0].cash_after_proposed_service
        == 426
    )
    assert all(
        value == 0 for period in rerun.years for value in period.reconciliation.values()
    )
    assert base.scenarios[0].forecast.opening["cash"].value == 100


def test_invalid_operating_case_cannot_be_called_feasible():
    case = OperationalCase(
        name="Unknown period",
        rationale="Synthetic invalid year",
        overrides={"Base": {ORIGIN: {"revenue_growth": assumption(".1")}}},
    )
    result = advise(operational_cases=(case,))
    assert result.operational_alternatives[0].candidate.status == "invalid"
    assert not result.feasible_deal_order


def test_uncovered_year_has_thresholds_and_information_requests():
    base = deal_request()
    result = advise(base, terms(tenure_months=48))
    last = anniversary(ORIGIN, 4)
    diagnostics = [row for row in result.diagnostics if row.period_end == last]
    assert {row.check.name for row in diagnostics} == {
        "dscr",
        "interest_coverage",
        "leverage",
        "cash_buffer",
    }
    assert all(
        row.check.actual is None and "forecast" in row.missing for row in diagnostics
    )
    assert result.original.status == "incomplete"
    assert result.information_requests[0].code == "forecast"
