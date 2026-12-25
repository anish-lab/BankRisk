"""Independent loan, bond, equity and mixed financing cash-flow benchmarks."""

from decimal import Decimal

from test_deal_structuring import ORIGIN, assumption, scenarios
from test_deal_structuring import request as deal_request

from backend.app.analysis.corporate_financing import (
    AllocationGrid,
    BondQuote,
    EquityQuote,
    FinancingRequest,
    FundingRequirement,
    compare_financing,
)
from backend.app.analysis.deal_structuring import GridRange
from backend.app.analysis.forecast import HistoricalInputs
from backend.app.analysis.forecast_scenarios import compare_scenarios
from backend.app.analysis.loan_structuring import LoanTerms

D = Decimal


def loan(**updates):
    return LoanTerms(
        **(
            {
                "principal": 120,
                "annual_interest_rate": ".10",
                "origination_date": ORIGIN,
                "tenure_months": 24,
                "structure": "equal_principal",
            }
            | updates
        )
    )


def bond(**updates):
    return BondQuote(
        **(
            {
                "issue_price": assumption(".95"),
                "coupon_rate": assumption(".05"),
                "issuance_cost": assumption(1),
                "frequency": "annual",
                "maturity_months": 12,
            }
            | updates
        )
    )


def equity(**updates):
    return EquityQuote(
        **(
            {
                "issuance_cost": assumption(0),
                "pre_money": assumption(400),
                "existing_shares": assumption(40),
                "issue_price_per_share": assumption(10),
                "required_return": assumption(".15"),
            }
            | updates
        )
    )


def allocation(value=120, **shares):
    return AllocationGrid(
        notional=value,
        **{
            name: axis if isinstance(axis, GridRange) else GridRange(start=axis)
            for name, axis in shares.items()
        },
    )


def financing(alloc=None, target=120, horizon=2, **updates):
    return FinancingRequest(
        **(
            {
                "requirement": FundingRequirement(
                    net_amount=target,
                    date=ORIGIN,
                    currency="INR",
                    amount_unit="synthetic units",
                    purpose="Synthetic expansion",
                    comparison_years=horizon,
                    permitted=("loan", "bond", "equity"),
                    eligibility={
                        "loan": "eligible",
                        "bond": "eligible",
                        "equity": "eligible",
                    },
                    methodology="Fully specified synthetic terms",
                ),
                "assessment": deal_request(),
                "allocation": alloc or allocation(loan=1),
                "loan_template": loan(),
                "bond_quote": bond(),
                "equity_quote": equity(),
                "discount_rate": assumption(0),
            }
            | updates
        )
    )


def test_loan_proceeds_fees_tax_and_projection_reconciliation():
    source = deal_request()
    base = source.scenarios[0]
    forecasts = compare_scenarios(
        HistoricalInputs(
            basis=base.forecast.basis,
            end=ORIGIN,
            opening={},
            suggestions={},
            unavailable={},
        ),
        (
            base.scenario.model_copy(
                update={
                    "annual": tuple(
                        row | {"tax_rate": assumption(".25")}
                        for row in base.scenario.annual
                    )
                }
            ),
        ),
        opening_overrides=base.forecast.opening,
    )
    assessment = source.model_copy(update={"scenarios": forecasts})
    (candidate,) = compare_financing(
        financing(
            target=118,
            assessment=assessment,
            loan_template=loan(upfront_fee=2, annual_commitment_fee=1),
            tax_treatment="model_from_forecast",
        )
    ).candidates
    assert candidate.status == "feasible"
    assert candidate.net_usable_proceeds == 118 and candidate.gross_raised == 120
    assert candidate.total_debt_outflows == 140 and candidate.debt_financing_cost == 22
    assert candidate.total_contractual_financing_outflows == 142
    year, final = candidate.years
    # Y1: cash 250 + 118 opening draw - 73 service + 3.50 shield.
    assert (
        year.balance_sheet["cash"] == D("298.50")
        and year.cash_flow["opening_cash"] == 218
    )
    assert year.income_statement["net_income"] == D("139.50")
    assert year.incremental_tax_savings == D("3.50") and year.new_debt_carrying == 59
    assert year.balance_sheet["retained_earnings"] == D("139.50")
    assert year.balance_sheet["total_assets"] == D("398.50")
    assert final.balance_sheet["cash"] == D("383.50") and final.new_debt_carrying == 0
    assert all(
        value == 0
        for item in candidate.years
        for value in item.reconciliations.values()
    )
    assert candidate.bank_evaluation.profitability.raroc is not None


def test_discounted_and_premium_bonds_have_yields_distinct_from_coupons():
    (discounted,) = compare_financing(
        financing(allocation(100, bond=1), target=94, horizon=1)
    ).candidates
    assert discounted.status == "feasible" and discounted.bank_evaluation is None
    assert discounted.bond.gross_proceeds == 95 and discounted.bond.net_proceeds == 94
    (row,) = discounted.years
    assert row.interest_paid == 5 and row.principal_paid == 100
    assert row.issue_adjustment_amortization == 6 and row.new_debt_carrying == 0
    assert discounted.debt_financing_cost == 11
    assert discounted.bond.effective_annual_yield.quantize(D(".000001")) == D(".117021")
    assert discounted.pv_debt_outflows_including_residual == 105
    (premium,) = compare_financing(
        financing(
            allocation(100, bond=1),
            target=100,
            horizon=1,
            bond_quote=bond(
                issue_price=assumption("1.05"),
                coupon_rate=assumption(".04"),
                issuance_cost=assumption(0),
            ),
        )
    ).candidates
    assert premium.net_usable_proceeds == 105 and premium.debt_financing_cost == -1
    assert premium.bond.effective_annual_yield.quantize(D(".000001")) == D("-.009524")
    assert premium.years[0].issue_adjustment_amortization == -5
    assert (
        premium.years[0].balance_sheet["total_assets"]
        == premium.years[0].balance_sheet["total_equity"]
    )


def test_equity_dilution_raises_cash_without_debt_or_mandatory_returns():
    (candidate,) = compare_financing(
        financing(
            allocation(100, equity=1),
            target=95,
            horizon=1,
            equity_quote=equity(issuance_cost=assumption(5)),
        )
    ).candidates
    assert candidate.status == "feasible" and candidate.new_debt_at_origination == 0
    assert candidate.equity.net_proceeds == 95 and candidate.equity.post_money == 500
    assert candidate.equity.new_shares == 10 and candidate.dilution == D(".2")
    assert candidate.equity.indicative_annual_equity_charge == 15
    assert candidate.total_contractual_financing_outflows == 5
    assert candidate.effective_annual_borrowing_cost is None
    assert candidate.years[0].cash_flow["financing"] == 0
    assert candidate.years[0].balance_sheet["retained_earnings"] == 200
    assert candidate.years[0].balance_sheet["total_equity"] == 495
    assert all(
        check.status == "pass" and check.actual is None
        for check in candidate.checks
        if check.name in {"dscr", "interest_coverage"}
    )


def test_debt_only_fails_leverage_while_mixed_and_equity_pass():
    source = deal_request()
    source = source.model_copy(
        update={
            "borrower": source.borrower.model_copy(
                update={"max_debt_to_ebitda": D(".2")}
            ),
        }
    )
    axis = GridRange(start=0, stop=1, step=".5")
    request = financing(
        allocation(loan=axis, equity=axis),
        assessment=source,
        wacc_tax_rate=assumption(".25"),
    )
    result = compare_financing(request)
    assert result.counts == {
        "feasible": 2,
        "infeasible": 1,
        "incomplete": 0,
        "invalid": 6,
    }
    assert result.evaluated == result.total_search_space == 9
    assert result.frontier == (3, 5)
    (mix,) = [item for item in result.candidates if item.loan and item.equity]
    assert mix.net_usable_proceeds == 120
    assert mix.dilution == D(60) / D(460) or mix.dilution.quantize(D(".000001")) == D(
        ".130435"
    )
    assert mix.objectives["leverage"] == D(".15")
    assert mix.wacc.wacc.quantize(D(".000001")) == D(".112500")
    debt_only = result.candidates[6]
    assert [check.name for check in debt_only.checks if check.status == "fail"] == [
        "leverage"
    ]
    assert debt_only.net_usable_proceeds == 120
    assert result == compare_financing(request)
    sampled = compare_financing(request.model_copy(update={"evaluation_limit": 4}))
    assert (
        sampled.truncated
        and sampled.evaluated == 4
        and sampled.candidates == result.candidates[:4]
    )


def test_issuance_cost_shortfall_and_missing_equity_valuation():
    (failed,) = compare_financing(
        financing(
            allocation(100, equity=1),
            target=100,
            equity_quote=equity(issuance_cost=assumption(1)),
        )
    ).candidates
    assert failed.status == "infeasible" and failed.net_usable_proceeds == 99
    (absent,) = compare_financing(
        financing(
            allocation(100, equity=1),
            target=99,
            equity_quote=EquityQuote(issuance_cost=assumption(1)),
        )
    ).candidates
    assert absent.status == "incomplete" and absent.dilution is None
    assert (
        absent.net_usable_proceeds == 99
        and "pre_money_valuation_or_ownership_basis" in absent.missing
    )


def test_unequal_maturities_window_and_terminal_obligation():
    (long,) = compare_financing(
        financing(horizon=1, loan_template=loan(tenure_months=48))
    ).candidates
    (short,) = compare_financing(financing(horizon=1)).candidates
    assert long.status == "incomplete" and short.status == "feasible"
    assert long.residual_debt_at_comparison_end == 90
    assert short.residual_debt_at_comparison_end == 60
    assert long.pv_debt_outflows_including_residual == 42 + 90
    assert short.pv_debt_outflows_including_residual == 72 + 60
    assert long.debt_financing_cost == 30 and short.debt_financing_cost == 18


def test_adverse_fails_even_when_base_and_lender_pass():
    source = deal_request()
    source = source.model_copy(
        update={
            "scenarios": scenarios(),
            "borrower": source.borrower.model_copy(update={"require_adverse": True}),
        }
    )
    (candidate,) = compare_financing(financing(assessment=source)).candidates
    assert candidate.status == "infeasible"
    failed = [check for check in candidate.checks if check.status == "fail"]
    assert failed and all(check.context.startswith("Adverse:") for check in failed)
    assert any(check.name == "dscr" for check in failed)


def test_comparable_dominance_excludes_high_cost_debt():
    axis = GridRange(start=0, stop=1, step=1)
    result = compare_financing(
        financing(
            allocation(loan=axis, bond=axis),
            bond_quote=bond(
                issue_price=assumption(1),
                coupon_rate=assumption(".08"),
                issuance_cost=assumption(0),
                repayment="equal_principal",
                maturity_months=24,
            ),
            weights={"cash_buffer": D(1)},
        )
    )
    assert result.counts["feasible"] == 2
    assert result.frontier == (2,)
    assert {choice.candidate_ordinal for choice in result.alternatives} == {2}


def test_liquidity_floor_and_maturity_concentration_are_hard_constraints():
    source = deal_request()
    source = source.model_copy(
        update={
            "borrower": source.borrower.model_copy(
                update={"min_operating_cash": D(350)}
            ),
        }
    )
    (candidate,) = compare_financing(
        financing(
            assessment=source,
            max_maturity_concentration=D(".40"),
        )
    ).candidates
    assert candidate.status == "infeasible"
    assert {check.name for check in candidate.checks if check.status == "fail"} == {
        "cash_buffer",
        "maturity_concentration",
    }
    assert candidate.years[0].annual_refinancing_gap == 2


def test_missing_quote_is_incomplete_even_when_another_leg_passes():
    (candidate,) = compare_financing(
        financing(
            allocation(loan=".5", bond=".5"),
            bond_quote=None,
        )
    ).candidates
    assert candidate.status == "incomplete"
    assert candidate.net_usable_proceeds is None
    assert "bond_price_coupon_maturity_and_costs" in candidate.missing


def test_mixed_issue_fees_reduce_opening_cash_once():
    (candidate,) = compare_financing(
        financing(
            allocation(loan=".5", equity=".5"),
            target=115,
            loan_template=loan(upfront_fee=2),
            equity_quote=equity(issuance_cost=assumption(3)),
        )
    ).candidates
    assert candidate.status == "feasible"
    assert candidate.gross_raised == 120 and candidate.net_usable_proceeds == 115
    assert candidate.new_debt_at_origination == 58
    assert candidate.contributed_equity_at_origination == 57
    assert candidate.total_contractual_financing_outflows == 74
    first, second = candidate.years
    assert first.cash_flow["opening_cash"] == 215
    assert first.cash_flow["financing"] == -30
    assert first.balance_sheet["cash"] == 379
    assert second.balance_sheet["cash"] == 546
    assert all(
        value == 0
        for year in candidate.years
        for value in year.reconciliations.values()
    )
