from datetime import date
from decimal import Decimal

from backend.app.analysis.credit import (
    BorrowingCapacityInput,
    ProposedFacility,
    assess_creditworthiness,
)
from backend.app.analysis.credit_recommendation import build_credit_recommendation
from backend.app.analysis.forecast import Input
from backend.app.analysis.loan_pricing import (
    BankEconomicsInput,
    evaluate_loan_profitability,
    pricing_sensitivity,
    solve_loan_pricing,
)
from backend.app.analysis.loan_structuring import (
    AffordabilityResult,
    LoanTerms,
    build_amortization_schedule,
)
from backend.app.schemas.analysis import Basis


def _in(val, note="Synthetic Block C benchmark"):
    return Input(value=val, source="manual", status="user_supplied", methodology=note)


def _one_year_terms(rate="0.10", upfront_fee=10):
    return LoanTerms(
        principal=1000,
        annual_interest_rate=rate,
        tenure_months=12,
        frequency="annual",
        origination_date=date(2025, 3, 31),
        structure="interest_only_bullet",
        upfront_fee=upfront_fee,
    )


def _base_econ(**overrides):
    defaults = {
        "cost_of_funds_rate": _in("0.06"),
        "annual_operating_cost": _in(5),
        "pd_values": (Decimal("0.02"),),
        "pd_basis": "conditional_hazard",
        "lgd_values": (Decimal("0.50"),),
        "tax_rate": _in("0.20"),
        "economic_capital_ratio": _in("0.10"),
        "cost_of_capital_rate": _in("0.12"),
        "target_raroc": _in("0.20"),
        "discount_rate": _in("0.10"),
    }
    defaults.update(overrides)
    return BankEconomicsInput(**defaults)


def test_exact_profitability_raroc_economic_profit_and_pricing_solver():
    terms = _one_year_terms()
    sched = build_amortization_schedule(terms)
    econ = _base_econ()
    prof = evaluate_loan_profitability(sched, econ)
    # Exact hand-calculated: int=100, fee=10, fund=60, NII=40, opex=5, ECL=10 -> pretax=35, tax=7, NI=28
    assert prof.total_interest_income == 100
    assert prof.total_fee_income == 10
    assert prof.total_funding_expense == 60
    assert prof.total_net_interest_income == 40
    assert prof.total_operating_expense == 5
    assert prof.total_expected_credit_loss == 10
    assert prof.total_risk_adjusted_profit == 28
    # RAROC = 28 / 100 = 0.28; Economic profit = 28 - 12 = 16 (no double subtraction!)
    assert prof.raroc == Decimal("0.28")
    assert prof.raroc_status == "computed"
    assert prof.total_economic_profit == 16
    assert prof.net_interest_spread == Decimal("0.04")
    assert prof.nim_proxy == Decimal("0.04")
    assert prof.el_to_exposure == Decimal("0.01")
    # Principal repayment is NOT treated as revenue; disbursement NOT an expense
    assert prof.npv_profit.quantize(Decimal("0.0001")) == Decimal("25.4545")

    # Solver: break-even = 0.065, target RAROC (20%) = 0.090
    pricing = solve_loan_pricing(terms, econ)
    assert pricing.break_even_status == "solved"
    assert pricing.target_raroc_status == "solved"
    assert abs(pricing.break_even_rate - Decimal("0.065")) <= Decimal("0.00001")
    assert abs(pricing.target_raroc_rate - Decimal("0.090")) <= Decimal("0.00001")
    assert pricing.spread_vs_break_even > 0
    assert pricing.spread_vs_target_raroc > 0


def test_zero_missing_capital_negative_profit_and_infeasible_target():
    sched = build_amortization_schedule(_one_year_terms(rate="0.04", upfront_fee=0))
    # Zero capital -> RAROC None ("zero_capital"), negative profit flagged
    zero_cap = evaluate_loan_profitability(
        sched, _base_econ(economic_capital_ratio=_in(0))
    )
    assert zero_cap.raroc is None and zero_cap.raroc_status == "zero_capital"
    assert zero_cap.total_risk_adjusted_profit < 0
    assert "negative_risk_adjusted_profit" in zero_cap.flags

    # Missing capital -> RAROC None ("capital_unavailable")
    no_cap = evaluate_loan_profitability(
        sched, _base_econ(economic_capital_ratio=None, target_raroc=None)
    )
    assert no_cap.raroc is None and no_cap.raroc_status == "capital_unavailable"

    # Infeasible target RAROC (e.g. 500% within max_rate=0.50)
    infeas = solve_loan_pricing(
        _one_year_terms(), _base_econ(target_raroc=_in("5.0")), max_rate=Decimal("0.50")
    )
    assert infeas.target_raroc_status == "infeasible"
    assert "target_raroc_infeasible_within_rate_bounds" in infeas.flags


def test_amortizing_exposure_and_pricing_sensitivity_monotonicity():
    terms = LoanTerms(
        principal=1000,
        annual_interest_rate="0.10",
        tenure_months=36,
        frequency="annual",
        origination_date=date(2025, 3, 31),
        structure="equal_principal",
    )
    econ = _base_econ(
        pd_values=(Decimal("0.01"), Decimal("0.01"), Decimal("0.01")),
        lgd_values=(Decimal("0.45"), Decimal("0.45"), Decimal("0.45")),
    )
    sched = build_amortization_schedule(terms)
    prof = evaluate_loan_profitability(sched, econ)
    assert [y.opening_exposure for y in prof.years] == [
        Decimal(1000),
        Decimal("666.67"),
        Decimal("333.34"),
    ]
    # Higher funding cost strictly reduces profitability
    cof_sens = pricing_sensitivity(
        terms, econ, "cost_of_funds_rate", [Decimal("0.04"), Decimal("0.06"), Decimal("0.08")]
    )
    assert cof_sens[0].total_profit > cof_sens[1].total_profit > cof_sens[2].total_profit
    # Higher PD strictly reduces profitability
    pd_sens = pricing_sensitivity(
        terms, econ, "pd", [Decimal("0.005"), Decimal("0.02"), Decimal("0.05")]
    )
    assert pd_sens[0].total_profit > pd_sens[1].total_profit > pd_sens[2].total_profit


def test_recommendations_separate_affordability_profitability_and_missing_data():
    basis = Basis(company="Synth", scope="consolidated", standard="IND AS", currency="INR")
    strong_credit = assess_creditworthiness(
        basis=basis,
        period_end=date(2025, 3, 31),
        direct_metrics={
            "current_ratio": (Decimal("2.2"), False, "s"),
            "debt_to_equity_incl_leases": (Decimal("0.3"), False, "s"),
            "debt_to_ebitda_proxy": (Decimal("0.8"), False, "s"),
            "net_profit_margin": (Decimal("0.18"), False, "s"),
            "cfo_to_pat": (Decimal("1.1"), False, "s"),
            "cfo_to_debt": (Decimal("0.5"), False, "s"),
            "interest_coverage_proxy": (Decimal(10), False, "s"),
            "dscr": (Decimal("2.5"), False, "s"),
        },
        borrowing_input=BorrowingCapacityInput(
            min_dscr=_in("1.25"),
            min_interest_coverage=_in("2.50"),
            max_debt_to_ebitda=_in("3.50"),
            min_operating_cash=_in(0),
            proposed_facility=ProposedFacility(annual_interest_rate=_in("0.08"), tenure_years=5),
            existing_debt=_in(100),
            existing_principal_service=_in(20),
            existing_interest_service=_in(10),
            existing_lease_obligations=_in(0),
            cfads_amount=_in(120),
            cfads_is_proxy=False,
            ebitda_amount=_in(150),
            ebitda_is_proxy=False,
            ebit_amount=_in(120),
            projected_closing_cash_before_new_debt=_in(50),
        ),
    )

    # 1) Profitable but UNAFFORDABLE -> outside_illustrative_constraints (profit NEVER overrides!)
    high_profit_pricing = solve_loan_pricing(_one_year_terms(rate="0.25"), _base_econ())
    breached_aff = AffordabilityResult(status="breaches_identified", years=())
    rec_unaff = build_credit_recommendation(
        credit=strong_credit, affordability=breached_aff, pricing=high_profit_pricing
    )
    assert rec_unaff.status == "outside_illustrative_constraints"
    assert rec_unaff.is_autonomous_approval is False

    # 2) Affordable but UNPROFITABLE -> conditional_review with pricing shortfall
    low_profit_pricing = solve_loan_pricing(_one_year_terms(rate="0.04", upfront_fee=0), _base_econ())
    ok_aff = AffordabilityResult(status="affordable_no_breaches", years=())
    rec_unprof = build_credit_recommendation(
        credit=strong_credit, affordability=ok_aff, pricing=low_profit_pricing
    )
    assert rec_unprof.status == "conditional_review"
    assert "negative_risk_adjusted_profit" in rec_unprof.pricing_shortfalls

    # 3) Missing debt schedule -> insufficient_information (never unconditional approval!)
    miss_aff = AffordabilityResult(status="incomplete_missing_schedule", years=())
    rec_miss = build_credit_recommendation(
        credit=strong_credit, affordability=miss_aff, pricing=high_profit_pricing
    )
    assert rec_miss.status == "insufficient_information"
    assert "existing_debt_repayment_schedule" in rec_miss.material_missing_inputs


def test_subannual_raroc_time_consistency_and_conservative_solver_endpoint():
    # Quarterly 2-year equal-principal loan: 2 annual buckets, capital-years vs avg capital identity
    terms = LoanTerms(
        principal=1000,
        annual_interest_rate="0.10",
        tenure_months=24,
        frequency="quarterly",
        origination_date=date(2025, 3, 31),
        structure="equal_principal",
    )
    econ = _base_econ(
        pd_values=(Decimal("0.01"), Decimal("0.01")),
        lgd_values=(Decimal("0.45"), Decimal("0.45")),
    )
    pricing = solve_loan_pricing(terms, econ)
    prof = pricing.proposed_profitability
    assert prof.average_allocated_capital == prof.total_allocated_capital / Decimal(2)
    # (sum profit / 2) / (avg capital) == sum profit / sum capital (under 60-digit engine context)
    from decimal import localcontext

    with localcontext() as ctx:
        ctx.prec = 60
        assert (
            (prof.total_risk_adjusted_profit / Decimal(2)) / prof.average_allocated_capital
            == prof.raroc
        )
    # Conservative returned break-even and target-RAROC rates must satisfy objective (>= 0)
    assert pricing.break_even_status == "solved"
    be_prof = evaluate_loan_profitability(
        build_amortization_schedule(
            terms.model_copy(update={"annual_interest_rate": pricing.break_even_rate})
        ),
        econ,
    )
    assert be_prof.total_risk_adjusted_profit >= 0
    tr_prof = evaluate_loan_profitability(
        build_amortization_schedule(
            terms.model_copy(update={"annual_interest_rate": pricing.target_raroc_rate})
        ),
        econ,
    )
    assert tr_prof.raroc >= econ.target_raroc.value
