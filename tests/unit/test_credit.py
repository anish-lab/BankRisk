from datetime import date
from decimal import Decimal

import pytest

from backend.app.analysis.credit import (
    BorrowingCapacityInput,
    ExistingDebtSchedule,
    ProposedFacility,
    assess_borrowing_capacity,
    assess_creditworthiness,
    assess_debt_servicing,
    load_credit_thresholds,
)
from backend.app.analysis.forecast import HistoricalInputs, Input
from backend.app.analysis.forecast_scenarios import Scenario, compare_scenarios
from backend.app.schemas.analysis import Basis
from backend.app.schemas.warnings import WarningSignal


def _in(val, note="Synthetic credit benchmark"):
    return Input(value=val, source="manual", status="user_supplied", methodology=note)


def _basis(company="Borrower", standard="IND AS", currency="INR"):
    return Basis(
        company=company, scope="consolidated", standard=standard, currency=currency
    )


def _base_cap_input(**overrides):
    defaults = {
        "min_dscr": _in("1.25"),
        "min_interest_coverage": _in("2.50"),
        "max_debt_to_ebitda": _in("3.50"),
        "min_operating_cash": _in("10"),
        "proposed_facility": ProposedFacility(
            annual_interest_rate=_in("0.05"),
            tenure_years=5,
            repayment_convention="straight_line_annual",
        ),
        "existing_debt": _in("100"),
        "existing_principal_service": _in("20"),
        "existing_interest_service": _in("10"),
        "existing_lease_obligations": _in("0"),
        "cfads_amount": _in("100"),
        "cfads_is_proxy": False,
        "ebitda_amount": _in("150"),
        "ebitda_is_proxy": False,
        "ebit_amount": _in("120"),
        "projected_closing_cash_before_new_debt": _in("40"),
    }
    defaults.update(overrides)
    return BorrowingCapacityInput(**defaults)


def _warning(rule_id, kind, severity):
    return WarningSignal(
        warning_id=f"w-{rule_id}",
        dedup_key=f"d-{rule_id}",
        rule_id=rule_id,
        category="liquidity" if kind == "financial_risk" else "data_quality",
        signal_kind=kind,
        severity=severity,
        persistence="single_period",
        status="TRIGGERED",
        threshold_version="1.0",
        trigger_formula="synthetic_formula",
        credit_disclaimer="Illustrative only",
        basis=_basis(),
        explanation="Synthetic warning",
        data_quality="validated",
    )


def _scenario_bundle():
    basis = _basis()
    hist = HistoricalInputs(
        basis=basis, end=date(2025, 3, 31), opening={}, suggestions={}, unavailable={}
    )
    opening = {
        k: _in(v)
        for k, v in {
            "revenue": 100,
            "cash": 20,
            "receivables": 0,
            "inventory": 0,
            "fixed_assets": 100,
            "payables": 0,
            "debt": 40,
            "retained_earnings": 20,
            "total_assets": 120,
            "total_liabilities": 40,
            "total_equity": 80,
        }.items()
    }
    row = {
        k: _in(v)
        for k, v in {
            "revenue_growth": "0.02",
            "operating_margin_before_depreciation": "0.30",
            "cost_of_sales_share": "0.40",
            "tax_rate": "0.25",
            "capex_share": "0.10",
            "depreciation_rate": "0.10",
            "receivable_days": 0,
            "inventory_days": 0,
            "payable_days": 0,
            "closing_debt": 40,
            "interest_rate": "0.05",
            "dividend_payout": 0,
        }.items()
    }
    s = Scenario(name="Base", kind="base", annual=(row, row, row))
    return compare_scenarios(hist, [s], opening_overrides=opening)


def test_healthy_vs_leveraged_borrower_and_warning_separation():
    healthy = assess_creditworthiness(
        basis=_basis(),
        period_end=date(2025, 3, 31),
        direct_metrics={
            "current_ratio": (Decimal("2.4"), False, "synth"),
            "quick_ratio": (Decimal("1.9"), False, "synth"),
            "debt_to_equity_incl_leases": (Decimal("0.3"), False, "synth"),
            "debt_to_ebitda_proxy": (Decimal("0.8"), True, "synth"),
            "net_debt_to_ebitda_proxy": (Decimal("0.2"), True, "synth"),
            "net_profit_margin": (Decimal("0.18"), False, "synth"),
            "ebit_proxy_margin": (Decimal("0.22"), True, "synth"),
            "cfo_to_pat": (Decimal("1.15"), False, "synth"),
            "cfo_to_debt": (Decimal("0.60"), False, "synth"),
            "interest_coverage_proxy": (Decimal(12), True, "synth"),
            "dscr": (Decimal("2.5"), False, "synth"),
        },
        warnings=[_warning("DQ-001", "data_quality", "low")],
        borrowing_input=_base_cap_input(),
    )
    assert healthy.aggregate_status == "provisional"
    assert healthy.illustrative_tier == "strong_profile"
    assert healthy.is_calibrated_rating is False
    assert healthy.is_pd_estimate is False
    assert healthy.financial_risk_warning_count == 0
    assert healthy.data_quality.data_quality_warning_count == 1

    leveraged = assess_creditworthiness(
        basis=_basis(),
        period_end=date(2025, 3, 31),
        direct_metrics={
            "current_ratio": (Decimal("0.9"), False, "synth"),
            "debt_to_equity_incl_leases": (Decimal("3.8"), False, "synth"),
            "debt_to_ebitda_proxy": (Decimal("6.2"), True, "synth"),
            "net_profit_margin": (Decimal("-0.04"), False, "synth"),
            "cfo_to_pat": (Decimal("0.30"), False, "synth"),
            "cfo_to_debt": (Decimal("0.03"), False, "synth"),
            "interest_coverage_proxy": (Decimal("1.1"), True, "synth"),
            "dscr": (Decimal("0.85"), False, "synth"),
        },
        warnings=[
            _warning("LEV-001", "financial_risk", "high"),
            _warning("COV-001", "financial_risk", "high"),
        ],
    )
    assert leveraged.illustrative_tier == "stressed_profile"
    assert leveraged.financial_risk_warning_count == 2
    assert leveraged.aggregate_score < healthy.aggregate_score


def test_negative_earnings_and_insufficient_cash_generation():
    res = assess_borrowing_capacity(
        _base_cap_input(
            cfads_amount=_in("-20"),
            ebitda_amount=_in("-10"),
            ebit_amount=_in("-30"),
            projected_closing_cash_before_new_debt=_in("2"),
        )
    )
    assert res.max_affordable_borrowing == 0
    assert "closing_cash_below_minimum_floor" in res.flags
    by_c = {c.constraint: c for c in res.constraints}
    assert by_c["max_debt_to_ebitda"].limit_amount == 0
    assert by_c["min_dscr"].raw_limit < 0
    assert by_c["min_interest_coverage"].raw_limit < 0


def test_missing_debt_schedule_and_zero_debt_service():
    sr = _scenario_bundle()
    # Missing schedule -> never inferred from net debt movement!
    ds_missing = assess_debt_servicing(sr)
    assert all(r.dscr is None and r.dscr_status == "missing_debt_schedule" for r in ds_missing)
    # Zero debt service -> N/A zero denominator
    y_end = sr[0].funding.years[0].end
    zero_sched = ExistingDebtSchedule(
        principal_repayments={y_end: _in(0)},
        interest_payments={y_end: _in(0)},
        lease_obligations={y_end: _in(0)},
    )
    ds_zero = assess_debt_servicing(sr, zero_sched)
    assert ds_zero[0].dscr is None
    assert ds_zero[0].dscr_status == "not_applicable_zero_debt_service"


def test_binding_dscr_leverage_adverse_and_funding_gap():
    # Hand-calculated: DSCR=(100/1.25 - 30)/0.25 = 200; IC=(120/2.5 - 10)/0.05 = 760; Lev=3.5*150 - 100 = 425
    dscr_bound = assess_borrowing_capacity(_base_cap_input())
    assert dscr_bound.status == "computed"
    assert dscr_bound.binding_constraint == "base:min_dscr"
    assert dscr_bound.max_affordable_borrowing == 200

    # Leverage binds when existing_debt = 450 -> 525 - 450 = 75
    lev_bound = assess_borrowing_capacity(_base_cap_input(existing_debt=_in("450")))
    assert lev_bound.binding_constraint == "base:max_debt_to_ebitda"
    assert lev_bound.max_affordable_borrowing == 75

    # Adverse scenario cuts DSCR limit to (60/1.25 - 30)/0.25 = 72; financing req 120 exceeds capacity
    adv = assess_borrowing_capacity(
        _base_cap_input(
            adverse_cfads=_in("60"),
            adverse_ebitda=_in("120"),
            adverse_ebit=_in("90"),
            financing_requirement=_in("120"),
        )
    )
    assert adv.binding_constraint == "adverse:min_dscr"
    assert adv.max_affordable_borrowing == 72
    assert adv.funding_exceeds_capacity is True
    assert "financing_requirement_exceeds_borrowing_capacity" in adv.flags


def test_monotonicity_and_conditional_incomplete_gate():
    base = assess_borrowing_capacity(_base_cap_input())
    stricter_dscr = assess_borrowing_capacity(_base_cap_input(min_dscr=_in("1.50")))
    higher_rate = assess_borrowing_capacity(
        _base_cap_input(
            proposed_facility=ProposedFacility(
                annual_interest_rate=_in("0.10"), tenure_years=5
            )
        )
    )
    shorter_tenure = assess_borrowing_capacity(
        _base_cap_input(
            proposed_facility=ProposedFacility(
                annual_interest_rate=_in("0.05"), tenure_years=3
            )
        )
    )
    assert stricter_dscr.max_affordable_borrowing < base.max_affordable_borrowing
    assert higher_rate.max_affordable_borrowing < base.max_affordable_borrowing
    assert shorter_tenure.max_affordable_borrowing < base.max_affordable_borrowing

    # Missing existing principal makes DSCR unavailable -> conditional_incomplete (never unconditional max!)
    missing_sched = assess_borrowing_capacity(
        _base_cap_input(existing_principal_service=None)
    )
    assert missing_sched.status == "conditional_incomplete"
    assert missing_sched.max_affordable_borrowing is None
    assert "material_constraint_unavailable" in missing_sched.flags


def test_incomplete_credit_profile_and_basis_mismatch():
    # Missing core solvency dimensions -> aggregate score stays None
    empty = assess_creditworthiness(basis=_basis(), period_end=date(2025, 3, 31))
    assert empty.aggregate_status == "incomplete"
    assert empty.aggregate_score is None
    assert empty.illustrative_tier is None
    assert empty.data_quality.status == "deficient"

    # Weight config must sum to 1
    cfg = load_credit_thresholds()
    assert sum(cfg.dimension_weights.values()) == Decimal(1)

    with pytest.raises(ValueError, match="sum to 1"):
        cfg.model_copy(
            update={"dimension_weights": cfg.dimension_weights | {"liquidity": Decimal("0.50")}}
        ).check_weights_sum()


def test_bullet_maturity_factor_and_lease_double_count_guard():
    bullet = ProposedFacility(
        annual_interest_rate=_in("0.08"),
        tenure_years=5,
        repayment_convention="interest_only_bullet",
    )
    assert bullet.annual_debt_service_factor() == Decimal("0.08")
    assert bullet.maturity_year_debt_service_factor() == Decimal("1.08")
    res = assess_borrowing_capacity(_base_cap_input(proposed_facility=bullet))
    assert "bullet_maturity_principal_due" in res.flags

    sr = _scenario_bundle()
    y_end = sr[0].funding.years[0].end
    dup_sched = ExistingDebtSchedule(
        principal_repayments={y_end: _in(10)},
        interest_payments={y_end: _in(2)},
        lease_obligations={y_end: _in(3)},
        leases_already_in_principal_or_interest=True,
    )
    with pytest.raises(ValueError, match="double counted"):
        assess_debt_servicing(sr, dup_sched)
