from datetime import date
from decimal import Decimal

import pytest

from backend.app.analysis.credit import ExistingDebtSchedule
from backend.app.analysis.credit_risk import (
    CollateralInput,
    ScenarioEclItem,
    compute_collateral_recovery,
    credit_risk_sensitivity,
    multi_period_expected_loss,
    scenario_weighted_expected_loss,
    single_period_expected_loss,
)
from backend.app.analysis.forecast import HistoricalInputs, Input
from backend.app.analysis.forecast_scenarios import Scenario, compare_scenarios
from backend.app.analysis.loan_structuring import (
    LoanTerms,
    assess_loan_affordability,
    build_amortization_schedule,
)
from backend.app.schemas.analysis import Basis


def _in(val, note="Synthetic Block B benchmark"):
    return Input(value=val, source="manual", status="user_supplied", methodology=note)


def _scenarios(horizon=3):
    basis = Basis(
        company="SynthCo", scope="consolidated", standard="IND AS", currency="INR"
    )
    hist = HistoricalInputs(
        basis=basis, end=date(2025, 3, 31), opening={}, suggestions={}, unavailable={}
    )
    opening = {
        k: _in(v)
        for k, v in {
            "revenue": 1000,
            "cash": 100,
            "receivables": 0,
            "inventory": 0,
            "fixed_assets": 500,
            "payables": 0,
            "debt": 100,
            "retained_earnings": 100,
            "total_assets": 600,
            "total_liabilities": 100,
            "total_equity": 500,
        }.items()
    }
    row = {
        k: _in(v)
        for k, v in {
            "revenue_growth": "0.02",
            "operating_margin_before_depreciation": "0.25",
            "cost_of_sales_share": "0.40",
            "tax_rate": "0.25",
            "capex_share": "0.05",
            "depreciation_rate": "0.10",
            "receivable_days": 0,
            "inventory_days": 0,
            "payable_days": 0,
            "closing_debt": 100,
            "interest_rate": "0.06",
            "dividend_payout": 0,
        }.items()
    }
    s = Scenario(name="Base", kind="base", annual=tuple(row for _ in range(horizon)))
    return compare_scenarios(hist, [s], opening_overrides=opening)


def test_equal_payment_equal_principal_and_bullet_schedules():
    # Equal principal: P=1000, r=10%, 3y annual
    ep = build_amortization_schedule(
        LoanTerms(
            principal=1000,
            annual_interest_rate="0.10",
            tenure_months=36,
            frequency="annual",
            origination_date=date(2025, 3, 31),
            structure="equal_principal",
            upfront_fee=10,
        )
    )
    assert ep.principal_reconciliation_diff == 0
    assert ep.rows[-1].closing_principal == 0
    assert ep.total_interest == Decimal("200.00")
    assert ep.total_fees == Decimal("10.00")
    assert [r.principal for r in ep.rows] == [
        Decimal("333.33"),
        Decimal("333.33"),
        Decimal("333.34"),
    ]

    # Bullet: P=1000, r=8%, 3y annual
    bullet = build_amortization_schedule(
        LoanTerms(
            principal=1000,
            annual_interest_rate="0.08",
            tenure_months=36,
            frequency="annual",
            origination_date=date(2025, 3, 31),
            structure="interest_only_bullet",
        )
    )
    assert bullet.principal_reconciliation_diff == 0
    assert bullet.total_interest == Decimal("240.00")
    assert [r.principal for r in bullet.rows] == [0, 0, 1000]
    assert bullet.peak_debt_service == Decimal("1080.00")
    assert "bullet_maturity_concentration" in bullet.flags

    # Equal payment (monthly 12m, P=1200, r=12%)
    eq = build_amortization_schedule(
        LoanTerms(
            principal=1200,
            annual_interest_rate="0.12",
            tenure_months=12,
            frequency="monthly",
            origination_date=date(2025, 3, 31),
            structure="equal_payment",
        )
    )
    assert len(eq.rows) == 12
    assert eq.principal_reconciliation_diff == 0
    assert eq.rows[-1].closing_principal == 0


def test_zero_interest_grace_period_and_invalid_terms():
    zero = build_amortization_schedule(
        LoanTerms(
            principal=900,
            annual_interest_rate=0,
            tenure_months=36,
            frequency="annual",
            origination_date=date(2025, 3, 31),
            structure="equal_payment",
        )
    )
    assert zero.total_interest == 0
    assert [r.principal for r in zero.rows] == [300, 300, 300]
    assert "zero_interest_rate" in zero.flags

    grace = build_amortization_schedule(
        LoanTerms(
            principal=1000,
            annual_interest_rate="0.10",
            tenure_months=48,
            frequency="annual",
            origination_date=date(2025, 3, 31),
            grace_periods=1,
            structure="equal_principal",
        )
    )
    assert grace.rows[0].in_grace is True
    assert grace.rows[0].principal == 0
    assert grace.rows[0].interest == Decimal("100.00")
    assert grace.rows[0].closing_principal == 1000  # No silent capitalization!
    assert grace.principal_reconciliation_diff == 0

    with pytest.raises(ValueError, match="multiple"):
        LoanTerms(
            principal=100,
            annual_interest_rate="0.05",
            tenure_months=7,
            frequency="quarterly",
            origination_date=date(2025, 3, 31),
        )
    with pytest.raises(ValueError, match="strictly less"):
        LoanTerms(
            principal=100,
            annual_interest_rate="0.05",
            tenure_months=24,
            frequency="annual",
            origination_date=date(2025, 3, 31),
            grace_periods=2,
        )


def test_affordability_combined_missing_schedule_horizon_and_double_count_guard():
    sr = _scenarios(horizon=3)
    y_ends = [y.end for y in sr[0].funding.years]
    ex_sched = ExistingDebtSchedule(
        principal_repayments={d: _in(20) for d in y_ends},
        interest_payments={d: _in(6) for d in y_ends},
        lease_obligations={d: _in(0) for d in y_ends},
    )
    # 5-year loan extends beyond 3-year forecast horizon
    five_yr = build_amortization_schedule(
        LoanTerms(
            principal=200,
            annual_interest_rate="0.08",
            tenure_months=60,
            frequency="annual",
            origination_date=date(2025, 3, 31),
            structure="equal_principal",
        )
    )
    aff_long = assess_loan_affordability(five_yr, sr, ex_sched)
    assert aff_long.status == "partial_uncovered_horizon"
    assert aff_long.uncovered_loan_years == (4, 5)
    assert "loan_extends_beyond_forecast_horizon" in aff_long.flags

    # Missing existing debt schedule -> incomplete
    aff_miss = assess_loan_affordability(five_yr, sr, None)
    assert aff_miss.status == "incomplete_missing_schedule"
    assert all(y.dscr is None for y in aff_miss.years)

    # Double-counting guard when forecast already contains proposed debt
    with pytest.raises(ValueError, match="double counting"):
        assess_loan_affordability(five_yr, sr, ex_sched, forecast_includes_proposed_debt=True)

    # Huge bullet loan triggers maturity stress breach
    huge_bullet = build_amortization_schedule(
        LoanTerms(
            principal=2000,
            annual_interest_rate="0.10",
            tenure_months=36,
            frequency="annual",
            origination_date=date(2025, 3, 31),
            structure="interest_only_bullet",
        )
    )
    aff_bullet = assess_loan_affordability(huge_bullet, sr, ex_sched)
    assert aff_bullet.status == "breaches_identified"
    assert any("bullet_maturity_refinancing_required" in y.covenant_breaches for y in aff_bullet.years)


def test_ecl_single_multi_survival_weighted_and_collateral():
    # Single period EL = 0.02 * 0.45 * 1000 = 9
    el1 = single_period_expected_loss(
        ead=_in(1000), pd=_in("0.02"), lgd_manual=_in("0.45")
    )
    assert el1.expected_loss == Decimal("9.0000")
    assert el1.lgd_source == "manual"
    # Zero and full PD
    assert single_period_expected_loss(ead=_in(1000), pd=_in(0), lgd_manual=_in("0.5")).expected_loss == 0
    assert single_period_expected_loss(ead=_in(1000), pd=_in(1), lgd_manual=_in("0.5")).expected_loss == 500

    # Prevent double counting manual LGD + collateral
    coll = CollateralInput(
        market_value=_in(120), haircut=_in("0.25"), recovery_costs=_in(10)
    )
    with pytest.raises(ValueError, match="double-counting"):
        single_period_expected_loss(
            ead=_in(100), pd=_in("0.05"), lgd_manual=_in("0.4"), collateral=coll
        )
    # Collateral recovery: 120 * 0.75 - 10 = 80 -> implied LGD = (100-80)/100 = 0.20
    cr = compute_collateral_recovery(Decimal(100), coll)
    assert cr.capped_recovery == 80
    assert cr.implied_lgd == Decimal("0.20")
    # Over-collateralized capped at EAD
    over = compute_collateral_recovery(
        Decimal(100),
        CollateralInput(market_value=_in(200), haircut=_in("0.1"), recovery_costs=_in(5)),
    )
    assert over.capped_recovery == 100 and over.implied_lgd == 0
    assert "recovery_capped_at_ead" in over.flags

    # Multi-period survival-adjusted: conditional hazard [0.10, 0.10] -> marginal [0.10, 0.09], cum 0.19, EL = 50 + 45 = 95
    mp = multi_period_expected_loss(
        exposures=[Decimal(1000), Decimal(1000)],
        pd_values=[Decimal("0.10"), Decimal("0.10")],
        pd_basis="conditional_hazard",
        lgd_values=[Decimal("0.5"), Decimal("0.5")],
    )
    assert [r.marginal_pd for r in mp.rows] == [Decimal("0.10"), Decimal("0.09")]
    assert mp.final_cumulative_pd == Decimal("0.19")
    assert mp.total_undiscounted_el == Decimal("95.00")

    # Scenario-weighted: 0.5*10 + 0.3*25 + 0.2*60 = 24.5
    sw = scenario_weighted_expected_loss(
        [
            ScenarioEclItem(name="Base", probability="0.5", expected_loss=10, cumulative_pd="0.02"),
            ScenarioEclItem(name="Downside", probability="0.3", expected_loss=25, cumulative_pd="0.05"),
            ScenarioEclItem(name="Severe", probability="0.2", expected_loss=60, cumulative_pd="0.12"),
        ]
    )
    assert sw.weighted_expected_loss == Decimal("24.5")

    # Monotonic PD sensitivity
    sens = credit_risk_sensitivity(
        base_ead=Decimal(1000),
        base_pd=Decimal("0.02"),
        base_lgd=Decimal("0.45"),
        driver="pd",
        values=[Decimal("0.01"), Decimal("0.02"), Decimal("0.05")],
    )
    assert sens[0].expected_loss < sens[1].expected_loss < sens[2].expected_loss


def test_pd_curve_representations_produce_identical_survival_adjusted_ecl():
    eads = [Decimal(1000), Decimal(800)]
    lgds = [Decimal("0.45"), Decimal("0.45")]
    haz = multi_period_expected_loss(
        exposures=eads,
        pd_values=[Decimal("0.10"), Decimal("0.10")],
        pd_basis="conditional_hazard",
        lgd_values=lgds,
    )
    marg = multi_period_expected_loss(
        exposures=eads,
        pd_values=[Decimal("0.10"), Decimal("0.09")],
        pd_basis="marginal",
        lgd_values=lgds,
    )
    cum = multi_period_expected_loss(
        exposures=eads,
        pd_values=[Decimal("0.10"), Decimal("0.19")],
        pd_basis="cumulative",
        lgd_values=lgds,
    )
    assert haz.total_undiscounted_el == marg.total_undiscounted_el == cum.total_undiscounted_el
    assert haz.final_cumulative_pd == marg.final_cumulative_pd == cum.final_cumulative_pd == Decimal("0.19")
    # Invalid non-monotonic cumulative curve rejected
    with pytest.raises(ValueError, match="non-decreasing"):
        multi_period_expected_loss(
            exposures=eads,
            pd_values=[Decimal("0.10"), Decimal("0.05")],
            pd_basis="cumulative",
            lgd_values=lgds,
        )
    # Invalid marginal sum > 1 rejected
    with pytest.raises(ValueError, match="exceed 1"):
        multi_period_expected_loss(
            exposures=eads,
            pd_values=[Decimal("0.60"), Decimal("0.50")],
            pd_basis="marginal",
            lgd_values=lgds,
        )
