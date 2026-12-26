"""Independent deterministic lending allocation benchmarks."""

from datetime import date
from decimal import Decimal, localcontext

import pytest
from pydantic import ValidationError
from test_forecast import inputs as shared_forecast_inputs
from test_portfolio_risk import (
    AS_OF,
    USD,
    YEAR_END,
    assumption,
    credit,
    limit,
    loan,
    priced,
    request,
)
from test_portfolio_stress import custom, point

from backend.app.analysis.credit import ExistingDebtSchedule
from backend.app.analysis.deal_structuring import GridRange, nondominated_costs
from backend.app.analysis.forecast_scenarios import Scenario, compare_scenarios
from backend.app.analysis.loan_structuring import LoanTerms, build_amortization_schedule
from backend.app.analysis.portfolio_optimization import (
    AffordabilityInput,
    FinancialLimit,
    Opportunity,
    OptimizationRequest,
    Refinance,
    ScopedPolicy,
    optimize_portfolio,
)
from backend.app.analysis.portfolio_risk import MonetaryBasis, RiskHorizon

D = Decimal
inputs = shared_forecast_inputs


def offer(label, *, it=True, grid=None, **changes):
    capital_rate = ".10" if it else ".20"
    facility = priced(
        label,
        1000,
        ".045" if it else ".029",
        0,
        ".01",
        0,
        ".02" if it else ".01",
        ".50" if it else ".40",
        capital_rate,
        sector="IT" if it else "Manufacturing",
        economic_capital=100 if it else 200,
        advisory_ref=f"synthetic:{label}",
    )
    return Opportunity(
        **(
            {
                "opportunity_id": label,
                "facility": facility,
                "sizing": "fully_drawn_term_loan",
                "allocations": grid or GridRange(start=0, stop=1000, step=100),
                "capital_rate": capital_rate,
                "capital_convention": "illustrative-capital",
                "provenance": "Synthetic fixed-amount fee terms and expressly resizable principal",
            }
            | changes
        )
    )


def optimization(*offers, existing=(), **changes):
    return OptimizationRequest(
        **(
            {
                "portfolio": request(*existing),
                "money": USD,
                "opportunities": offers,
                "new_lending_budget": 1000,
                "capital_convention": "illustrative-capital",
                "require_full_deployment": True,
                "provenance": "Independent synthetic allocation",
            }
            | changes
        )
    )


def benchmark_policies():
    return (
        ScopedPolicy(limit=limit("sector", "sector", ".60")),
        ScopedPolicy(
            limit=limit(
                "expected-loss", "expected_loss", 7, measure="amount", money=USD
            )
        ),
    )


def candidate_at(result, first, second):
    return next(
        item
        for item in result.candidates
        if tuple(row.commitment for row in item.allocations) == (first, second)
    )


def selection(result, purpose):
    picked = next(
        item for item in result.frontiers[0].selections if item.purpose == purpose
    )
    return next(
        item for item in result.candidates if item.ordinal == picked.candidate_ordinal
    )


def test_independent_500_500_benchmark_and_pruning():
    config = optimization(
        offer("IT"),
        offer("MFG", it=False),
        policies=benchmark_policies(),
        preferences={"risk_adjusted_profit": 2, "expected_loss": 1},
    )
    result = optimize_portfolio(config)
    best = selection(result, "profit_focused")
    assert best == candidate_at(result, 500, 500)
    assert (
        best.deployment,
        best.unallocated_budget,
        best.objectives["risk_adjusted_profit"],
    ) == (1000, 0, 20)
    assert best.total.risk.expected_loss == 7
    assert best.capital_usage["total"] == 150
    assert best.total.profitability.allocated_capital_years == 150
    assert {r.category: r.share for r in best.total.groups["sector"]} == {
        "IT": D(".5"),
        "Manufacturing": D(".5"),
    }
    assert "expected-loss" in best.binding
    assert candidate_at(result, 600, 400).status == "infeasible"
    assert candidate_at(result, 600, 400).total.risk.expected_loss == D("7.6")
    assert next(
        row
        for row in candidate_at(result, 600, 400).checks
        if row.code == "expected-loss"
    ).headroom == D("-.6")
    assert (
        result.search.grid_size,
        result.search.evaluated,
        result.search.safely_pruned,
    ) == (121, 11, 110)
    assert result.search.accounted_for_share == 1 and not result.search.truncated
    assert selection(result, "balanced") == best
    assert result == optimize_portfolio(config)
    assert result == optimize_portfolio(
        config.model_copy(
            update={"opportunities": tuple(reversed(config.opportunities))}
        )
    ).model_copy(update={"request": config})


def test_locked_contract_is_unchanged_and_total_scope_differs_from_new():
    existing = loan(
        "existing",
        500,
        sector="IT",
        kind="contractual",
        contract_ref="executed-1",
        risk=credit([".02"], [".5"]),
    )
    opportunity = offer("MFG", it=False, grid=GridRange(start=500))
    result = optimize_portfolio(
        optimization(
            opportunity,
            existing=(existing,),
            new_lending_budget=500,
            objectives=("expected_loss",),
            policies=(
                ScopedPolicy(limit=limit("total", "sector", ".6")),
                ScopedPolicy(limit=limit("new", "sector", ".6"), scope="new"),
            ),
        )
    )
    (row,) = result.candidates
    assert result.existing.exposure.ead == 500
    assert row.total.exposure.ead == 1000 and row.new.exposure.ead == 500
    assert row.status == "infeasible"
    total, new = [check for check in row.checks if check.code in ("total", "new")]
    assert (total.actual, total.status, new.actual, new.status) == (
        D(".5"),
        "satisfied",
        D(1),
        "breached",
    )
    assert (
        next(
            item for item in row.total.facilities if item.facility.kind == "contractual"
        ).facility
        == existing
    )
    assert row.allocations[0].proposed.kind == "hypothetical"


def test_capital_budget_independently_binds_and_raroc_is_weighted():
    result = optimize_portfolio(
        optimization(
            offer("IT"),
            offer("MFG", it=False),
            policies=benchmark_policies(),
            economic_capital_budget=150,
            objectives=("risk_adjusted_profit", "raroc"),
        )
    )
    winner = selection(result, "profit_focused")
    assert winner == candidate_at(result, 500, 500)
    bound = next(
        item for item in winner.checks if item.code == "economic_capital_budget"
    )
    assert bound.headroom == 0
    with localcontext() as ctx:
        ctx.prec = 60
        assert winner.objectives["raroc"] == D(20) / 150
    losing = candidate_at(result, 400, 600)
    assert (
        next(
            item for item in losing.checks if item.code == "economic_capital_budget"
        ).headroom
        == -10
    )
    assert result.indicative_additional["economic_capital_budget"] == 10


def test_stress_hard_limit_prefers_less_profitable_resilient_candidate():
    adverse = custom("Adverse", sectors={"IT": (point("pd", ".002"),)})
    policies = (
        *benchmark_policies(),
        ScopedPolicy(
            limit=limit(
                "stressed-loss", "expected_loss", 7, measure="amount", money=USD
            ),
            scenario="Adverse",
        ),
    )
    result = optimize_portfolio(
        optimization(
            offer("IT"),
            offer("MFG", it=False),
            policies=policies,
            stresses=(adverse,),
            required_stresses=("Adverse",),
            objectives=("risk_adjusted_profit", "stressed_expected_loss"),
        )
    )
    rejected = candidate_at(result, 500, 500)
    assert rejected.status == "infeasible"
    assert rejected.total.risk.expected_loss == 7
    assert rejected.total_stresses[0].portfolio.pro_forma.risk.expected_loss == D("7.5")
    winner = selection(result, "profit_focused")
    assert winner == candidate_at(result, 400, 600)
    assert winner.objectives["risk_adjusted_profit"] == 19
    assert winner.objectives["stressed_expected_loss"] == D("6.8")


def test_minimum_profit_and_raroc_are_hard_constraints():
    case = optimization(
        offer("A", grid=GridRange(start=1000)),
        financial_limits=(
            FinancialLimit(
                limit_id="profit",
                scope="new",
                metric="risk_adjusted_profit",
                threshold=26,
                provenance="Illustrative profit floor",
            ),
        ),
        policies=(
            ScopedPolicy(
                limit=limit("raroc", "raroc", ".26", measure="rate"), scope="new"
            ),
        ),
    )
    outcome = optimize_portfolio(case)
    (row,) = outcome.candidates
    assert row.status == "infeasible" and not outcome.frontiers
    assert row.objectives["risk_adjusted_profit"] == 25
    assert {
        item.code: item.headroom for item in row.checks if item.status == "breached"
    } == {
        "profit": D(-1),
        "raroc": D("-.01"),
    }


def test_net_funding_floor_distinguishes_commitment_from_borrower_proceeds():
    prototype = priced("A", 1000, ".045", 10, ".01", 0, ".02", ".5", ".1")
    opportunity = Opportunity(
        opportunity_id="A",
        facility=prototype,
        allocations=GridRange(start=1000),
        minimum_net_funding=995,
        provenance="Hypothetical proceeds after fixed upfront fee",
    )
    (row,) = optimize_portfolio(optimization(opportunity)).candidates
    assert row.deployment == 1000 and row.allocations[0].net_funding == 990
    assert row.status == "infeasible"
    assert (
        next(item for item in row.checks if item.metric == "net_funding").headroom == -5
    )


@pytest.mark.parametrize("missing", ["pd", "lgd", "capital", "horizon"])
def test_missing_material_inputs_cannot_enter_frontier(missing):
    original = offer("A", grid=GridRange(start=1000))
    item = original.facility
    if missing == "capital":
        original = original.model_copy(
            update={"capital_rate": None, "capital_convention": "other"}
        )
    elif missing == "horizon":
        item = item.model_copy(
            update={"risk": credit([".02"], [".5"], RiskHorizon(pd_basis="cumulative"))}
        )
    else:
        item = item.model_copy(
            update={
                "risk": credit(
                    [] if missing == "pd" else [".02"],
                    [] if missing == "lgd" else [".5"],
                )
            }
        )
    result = optimize_portfolio(
        optimization(
            original.model_copy(update={"facility": item}), economic_capital_budget=150
        )
    )
    (row,) = result.candidates
    assert row.status == "incomplete"
    assert not result.frontiers
    if missing == "capital":
        assert row.capital_usage["total"] is None
    else:
        assert (
            row.total.risk.known_loss is None and row.total.risk.expected_loss is None
        )


def test_unsupported_scaling_partial_and_invalid_locked_allocations():
    original = offer("A")
    exact = Opportunity(
        opportunity_id="A",
        facility=original.facility,
        allocations=GridRange(start=500),
        provenance="Documented exact terms only",
    )
    incomplete = optimize_portfolio(
        optimization(exact, new_lending_budget=500)
    ).candidates[0]
    assert incomplete.status == "incomplete"
    assert incomplete.total is None
    assert "A:unsupported_proportional_facility_sizing" in incomplete.missing
    fixed = offer("A", grid=GridRange(start=500), allow_partial=False)
    assert (
        optimize_portfolio(optimization(fixed, new_lending_budget=500))
        .candidates[0]
        .status
        == "invalid"
    )
    with pytest.raises(ValidationError, match="Locked allocation"):
        offer("A", locked=550)
    with pytest.raises(ValidationError, match="shared native"):
        optimization(
            offer("A"),
            existing=(
                loan("old", 100, money={"currency": "USD", "scale": "millions"}),
            ),
        )


def test_pareto_dominance_ties_truncated_and_zero_deployment():
    assert nondominated_costs(
        tuple(tuple(map(D, row)) for row in ((2, 2), (1, 2), (2, 1), (1, 2), (4, 4)))
    ) == ((D(1), D(2)), (D(2), D(1)))
    flexible = optimization(
        offer("A", grid=GridRange(start=0, stop=200, step=100)),
        new_lending_budget=200,
        require_full_deployment=False,
        objectives=("expected_loss",),
    )
    result = optimize_portfolio(flexible)
    assert selection(result, "risk_focused").deployment == 0
    assert selection(result, "deployment_focused").deployment == 200
    assert all(item.status == "feasible" for item in result.candidates)
    truncated = optimize_portfolio(flexible.model_copy(update={"evaluation_limit": 1}))
    assert truncated.search.truncated and truncated.search.unevaluated == 2
    assert truncated.search.evaluated == 1
    blocked = optimize_portfolio(
        optimization(
            offer("A", locked=600),
            offer("B", locked=600),
            evaluation_limit=1,
        )
    )
    assert not blocked.candidates and not blocked.frontiers
    assert blocked.search.pruning_reasons == {"lending_budget": 1}
    assert blocked.indicative_additional["lending_budget"] == 200


def test_permitted_renewal_replaces_only_due_contract_without_spending_exposure_twice():
    original = loan(
        "old",
        500,
        borrower_id="B",
        group_id="B",
        kind="contractual",
        contract_ref="old-bank-loan",
        maturity=AS_OF,
        risk=credit([".02"], [".5"]),
    )
    new_facility = offer("B").facility
    renewal = Opportunity(
        opportunity_id="renew",
        facility=new_facility,
        allocations=GridRange(start=500),
        refinancing=Refinance(
            facility_id="old", transaction="renewal", permission_ref="dated approval"
        ),
        sizing="fully_drawn_term_loan",
        provenance="Illustrative approval",
    )
    result = optimize_portfolio(
        optimization(
            renewal,
            existing=(original,),
            new_lending_budget=500,
            objectives=("expected_loss",),
        )
    )
    (row,) = result.candidates
    assert row.status == "feasible"
    assert result.existing.facilities[0].facility == original
    assert row.total.exposure.ead == 500
    assert row.allocations[0].permission_ref == "dated approval"
    assert row.total.facilities[0].facility.facility_id == "B"
    with pytest.raises(ValidationError, match="due on valuation date"):
        optimization(
            renewal, existing=(original.model_copy(update={"maturity": YEAR_END}),)
        )


def test_affordability_uses_existing_engine_and_cannot_be_overridden_by_profit(inputs):
    history, opening, assumptions = inputs
    forecasts = compare_scenarios(
        history,
        (Scenario(name="Borrower base", kind="base", annual=(assumptions,) * 3),),
        opening_overrides=opening,
    )
    dates = [date(year, 3, 31) for year in (2026, 2027, 2028)]
    debt = ExistingDebtSchedule(
        principal_repayments={end: assumption(0) for end in dates},
        interest_payments={end: assumption(20) for end in dates},
        leases_already_in_principal_or_interest=True,
    )
    input_data = AffordabilityInput(
        forecasts=forecasts,
        existing_debt=debt,
        source_ref="Independent linked forecast",
        excludes_proposed_debt=True,
    )
    opportunity = offer("A", grid=GridRange(start=1000), require_affordability=True)
    inr_basis = MonetaryBasis(currency="INR", scale="units")
    inr = optimization(
        opportunity.model_copy(
            update={
                "facility": opportunity.facility.model_copy(update={"money": inr_basis})
            }
        ),
        money=inr_basis,
        affordability={"A": input_data},
    )
    result = optimize_portfolio(inr)
    (row,) = result.candidates
    assert row.objectives["risk_adjusted_profit"] == 25
    assert row.status == "infeasible"
    assert "min_dscr" in row.affordability[0].assessment.years[0].covenant_breaches
    missing = optimize_portfolio(
        inr.model_copy(update={"affordability": {}})
    ).candidates[0]
    assert missing.status == "incomplete"


def test_incompatible_pricing_windows_cannot_enter_combined_rank():
    a = offer("A")
    b = offer("B", it=False)
    schedule = build_amortization_schedule(
        LoanTerms(
            principal=1000,
            annual_interest_rate=".029",
            tenure_months=24,
            origination_date=AS_OF,
            structure="interest_only_bullet",
        )
    )
    b = b.model_copy(
        update={
            "facility": b.facility.model_copy(
                update={
                    "schedule": schedule,
                    "maturity": date(2027, 3, 31),
                    "economics": b.facility.economics.model_copy(
                        update={
                            "pd_values": (D(".01"), D(".01")),
                            "lgd_values": (D(".4"), D(".4")),
                        }
                    ),
                }
            )
        }
    )
    result = optimize_portfolio(optimization(a, b))
    assert candidate_at(result, 500, 500).status == "incomplete"
    assert len(result.frontiers) == 2
    assert {item.pricing_end for item in result.frontiers} == {
        "2026-03-31",
        "2027-03-31",
    }
