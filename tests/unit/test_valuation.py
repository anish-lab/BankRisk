from datetime import date
from decimal import Decimal

import pytest

from backend.app.analysis.forecast import HistoricalInputs, Input, forecast
from backend.app.analysis.valuation import (
    ComparableCompanyInput,
    EquityBridgeInputs,
    MarketSnapshot,
    TerminalInputs,
    ValuationAxis,
    WaccInputs,
    comparable_valuation,
    compute_wacc,
    dcf_sensitivity,
    dcf_valuation,
    valuation_readiness,
)
from backend.app.schemas.analysis import Basis


def manual(value, note="Synthetic valuation benchmark"):
    return Input(
        value=value,
        source="manual",
        status="user_supplied",
        methodology=note,
    )


def make_basis(
    company="Target",
    scope="consolidated",
    currency="INR",
    standard="IND AS",
):
    return Basis(company=company, scope=scope, currency=currency, standard=standard)


@pytest.fixture
def steady_case():
    basis = make_basis()
    history = HistoricalInputs(
        basis=basis,
        end=date(2025, 3, 31),
        opening={},
        suggestions={},
        unavailable={},
    )
    opening = {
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
    }
    assumptions = {
        "revenue_growth": 0,
        "operating_margin_before_depreciation": ".30",
        "cost_of_sales_share": ".40",
        "tax_rate": ".25",
        "capex_share": ".10",
        "depreciation_rate": ".10",
        "receivable_days": 0,
        "inventory_days": 0,
        "payable_days": 0,
        "closing_debt": 40,
        "interest_rate": ".05",
        "dividend_payout": 0,
    }
    model = forecast(
        history,
        tuple({k: manual(v) for k, v in assumptions.items()} for _ in range(3)),
        opening_overrides={k: manual(v) for k, v in opening.items()},
    )
    wacc = WaccInputs(
        equity_weight=manual(".8"),
        debt_weight=manual(".2"),
        cost_of_equity=manual(".11"),
        cost_of_debt=manual(".08"),
        tax_rate=manual(".25"),
    )
    bridge = EquityBridgeInputs(
        total_debt=manual(40),
        excess_cash=manual(12),
        operating_cash=manual(8),
        non_operating_assets=manual(5),
        minority_interest=manual(3),
        preferred_equity=manual(2),
        other_adjustments=manual(-1),
        diluted_shares=manual(10),
        share_count_unit="units",
    )
    return history, model, wacc, bridge


def test_wacc_and_dcf_perpetual_growth_benchmark(steady_case):
    _, model, wacc, bridge = steady_case
    wacc_res = compute_wacc(wacc)
    assert wacc_res.wacc == Decimal("0.10")
    assert wacc_res.equity_component == Decimal("0.088")
    assert wacc_res.after_tax_debt_component == Decimal("0.012")

    term = TerminalInputs(method="perpetual_growth", terminal_growth=manual(".02"))
    res = dcf_valuation(model, wacc, term, bridge)
    assert res.status == "complete"
    assert [y.fcff for y in res.projected_years] == [15, 15, 15]
    # Exact rationals rounded half-even to 0.01:
    # PV(proj) = 49.65 / 1.331 = 37.30277986... -> 37.30
    # TV = 15 * 1.02 / 0.08 = 191.25; PV(TV) = 191.25 / 1.331 = 143.68895567... -> 143.69
    # EV = 240.90 / 1.331 = 180.99173553... -> 180.99
    # Equity = EV - 40 + 12 + 5 - 3 - 2 - 1 = EV - 29 = 151.99
    assert res.pv_projected_fcff == Decimal("37.30")
    assert res.terminal.terminal_value == Decimal("191.25")
    assert res.terminal.present_value == Decimal("143.69")
    assert res.enterprise_value == Decimal("180.99")
    assert res.equity_bridge.equity_value == Decimal("151.99")
    assert res.equity_bridge.operating_cash_excluded == 8
    assert res.equity_bridge.cash_reconciliation_difference == 0
    assert res.equity_bridge.implied_value_per_share.quantize(
        Decimal("0.0001")
    ) == Decimal("15.1992")
    assert "terminal_value_dominates_ev" not in res.flags
    assert "negative_enterprise_value" not in res.flags


def test_dcf_exit_multiple_benchmark_and_implied_growth(steady_case):
    _, model, wacc, bridge = steady_case
    term = TerminalInputs(
        method="exit_multiple",
        exit_multiple=manual(8),
        exit_metric="ebitda_proxy",
    )
    res = dcf_valuation(model, wacc, term, bridge)
    assert res.status == "complete"
    assert res.terminal.terminal_metric_value == 30
    assert res.terminal.terminal_value == 240
    # PV(TV) = 240 / 1.331 = 180.3155522... -> 180.32
    # EV = 289.65 / 1.331 = 217.6183320... -> 217.62
    assert res.terminal.present_value == Decimal("180.32")
    assert res.enterprise_value == Decimal("217.62")
    assert res.terminal.implied_perpetual_growth.quantize(
        Decimal("0.000001")
    ) == Decimal("0.035294")
    assert "exit_multiple_proxy_metric" in res.flags
    assert "terminal_value_dominates_ev" in res.flags


def test_dcf_rejects_invalid_wacc_and_terminal_growth(steady_case):
    _, model, wacc, _ = steady_case
    with pytest.raises(ValueError, match="sum to exactly 1"):
        WaccInputs(
            equity_weight=manual(".7"),
            debt_weight=manual(".2"),
            cost_of_equity=manual(".10"),
            cost_of_debt=manual(".08"),
            tax_rate=manual(".25"),
        )
    with pytest.raises(ValueError, match="strictly greater"):
        dcf_valuation(
            model,
            wacc,
            TerminalInputs(method="perpetual_growth", terminal_growth=manual(".10")),
        )
    with pytest.raises(ValueError, match="strictly greater"):
        dcf_valuation(
            model,
            wacc,
            TerminalInputs(method="perpetual_growth", terminal_growth=manual(".12")),
        )
    with pytest.raises(ValueError, match="greater than -1"):
        TerminalInputs(method="perpetual_growth", terminal_growth=manual("-1"))


def test_dcf_bridge_never_defaults_missing_components_to_zero(steady_case):
    _, model, wacc, bridge = steady_case
    term = TerminalInputs(method="perpetual_growth", terminal_growth=manual(".02"))
    incomplete_bridge = bridge.model_copy(
        update={"minority_interest": None, "diluted_shares": None, "operating_cash": manual(5)}
    )
    res = dcf_valuation(model, wacc, term, incomplete_bridge)
    assert res.enterprise_value == Decimal("180.99")
    assert res.equity_bridge.equity_value is None
    assert res.equity_bridge.implied_value_per_share is None
    assert res.equity_bridge.missing_inputs == ("minority_interest",)
    assert res.equity_bridge.cash_reconciliation_difference == 3
    assert "cash_split_differs_from_opening_cash" in res.flags
    assert "diluted_shares_unavailable" in res.flags
    assert res.status == "incomplete"


def test_dcf_flags_negative_fcff_ev_and_elevated_growth(steady_case):
    history, _, wacc, bridge = steady_case
    bad_assumptions = {
        "revenue_growth": 0,
        "operating_margin_before_depreciation": "-.10",
        "cost_of_sales_share": ".40",
        "tax_rate": ".25",
        "capex_share": ".10",
        "depreciation_rate": ".10",
        "receivable_days": 0,
        "inventory_days": 0,
        "payable_days": 0,
        "closing_debt": 40,
        "interest_rate": ".05",
        "dividend_payout": 0,
    }
    opening = {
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
    }
    loss_model = forecast(
        history,
        tuple({k: manual(v) for k, v in bad_assumptions.items()} for _ in range(3)),
        opening_overrides={k: manual(v) for k, v in opening.items()},
    )
    term = TerminalInputs(method="perpetual_growth", terminal_growth=manual(".085"))
    res = dcf_valuation(loss_model, wacc, term, bridge)
    assert res.enterprise_value < 0
    assert res.equity_bridge.equity_value < 0
    assert "negative_ebit_tax_shield_assumed" in res.flags
    assert "negative_fcff" in res.flags
    assert "negative_terminal_value" in res.flags
    assert "negative_enterprise_value" in res.flags
    assert "negative_equity_value" in res.flags
    assert "elevated_terminal_growth" in res.flags
    assert "narrow_wacc_minus_growth_spread" in res.flags


def test_dcf_sensitivity_matrix_and_invalid_cells(steady_case):
    _, model, wacc, bridge = steady_case
    base_ev = dcf_valuation(
        model,
        wacc,
        TerminalInputs(method="perpetual_growth", terminal_growth=manual(".02")),
        bridge,
    ).enterprise_value
    grid = dcf_sensitivity(
        model,
        ValuationAxis(start=".04", stop=".10", step=".06"),
        ValuationAxis(start=".02", stop=".04", step=".02"),
        bridge=bridge,
        base_enterprise_value=base_ev,
    )
    assert len(grid.cells) == 4
    by_coord = {(c.wacc, c.terminal_growth): c for c in grid.cells}
    # (0.04, 0.04) is invalid because WACC == g
    assert by_coord[(Decimal(".04"), Decimal(".04"))].status == "invalid"
    # (0.10, 0.02) matches base DCF exactly
    base_cell = by_coord[(Decimal(".10"), Decimal(".02"))]
    assert base_cell.status == "available"
    assert base_cell.enterprise_value == base_ev
    assert base_cell.ev_delta_vs_base == 0
    # Lower WACC (0.04, 0.02) increases EV relative to (0.10, 0.02)
    assert by_coord[(Decimal(".04"), Decimal(".02"))].enterprise_value > base_ev


def test_comparable_valuation_benchmarks_and_exclusions():
    d_period = date(2025, 3, 31)
    d_val = date(2025, 4, 1)

    def make_peer(
        company,
        *,
        ev=None,
        mc=None,
        rev=100,
        ebitda=25,
        ni=10,
        bv=50,
        scope="consolidated",
        currency="INR",
        standard="IND AS",
        period_end=d_period,
        val_date=d_val,
        net_debt=None,
        minority=None,
        preferred=None,
        shares=None,
    ):
        return ComparableCompanyInput(
            market=MarketSnapshot(
                basis=make_basis(company, scope, currency, standard),
                valuation_date=val_date,
                period_end=period_end,
                source="Synthetic market snapshot",
                enterprise_value=None if ev is None else manual(ev),
                market_cap=None if mc is None else manual(mc),
                net_debt=None if net_debt is None else manual(net_debt),
                minority_interest=None if minority is None else manual(minority),
                preferred_equity=None if preferred is None else manual(preferred),
                diluted_shares=None if shares is None else manual(shares),
            ),
            revenue=None if rev is None else manual(rev),
            ebitda_proxy=None if ebitda is None else manual(ebitda),
            net_income=None if ni is None else manual(ni),
            book_equity=None if bv is None else manual(bv),
        )

    target = make_peer(
        "Target",
        mc=300,
        rev=100,
        ebitda=30,
        ni=15,
        bv=80,
        net_debt=28,
        minority=3,
        preferred=2,
        shares=10,
    )
    peers = [
        target,
        make_peer("PeerA", ev=200, mc=150, rev=100, ebitda=25, ni=10, bv=50),
        make_peer("PeerB", ev=300, mc=240, rev=100, ebitda=30, ni=12, bv=60),
        make_peer("PeerC", ev=480, mc=400, rev=120, ebitda=40, ni=16, bv=80),
        make_peer("BadStd", ev=200, mc=150, standard="IFRS"),
        make_peer("BadCurr", ev=200, mc=150, currency="USD"),
        make_peer("BadScope", ev=200, mc=150, scope="standalone"),
        make_peer("BadPeriod", ev=200, mc=150, period_end=date(2024, 3, 31)),
        make_peer("BadValDate", ev=200, mc=150, val_date=date(2025, 5, 1)),
        make_peer("ZeroNI", ev=200, mc=150, rev=None, ebitda=None, ni=0, bv=None),
        make_peer("NegBV", ev=200, mc=150, rev=None, ebitda=None, ni=None, bv=-10),
        make_peer("NoEV", ev=None, mc=150, rev=None, ebitda=25, ni=None, bv=None),
    ]
    by_code = {r.multiple: r for r in comparable_valuation(target, peers)}

    ev_ebitda = by_code["ev_to_ebitda_proxy"]
    assert ev_ebitda.is_proxy
    assert ev_ebitda.eligible_peers == ("PeerA", "PeerB", "PeerC")
    assert ev_ebitda.q1_multiple == 9 and ev_ebitda.median_multiple == 10 and ev_ebitda.q3_multiple == 11
    assert ev_ebitda.implied_range["median"] == 300
    assert ev_ebitda.implied_equity_range["median"] == 267
    assert ev_ebitda.implied_per_share_range["median"] == Decimal("26.7")
    excl = {e.company: e.reason for e in ev_ebitda.excluded_peers}
    assert excl == {
        "Target": "target_excluded_from_peers",
        "BadStd": "standard_mismatch",
        "BadCurr": "currency_mismatch",
        "BadScope": "scope_mismatch",
        "BadPeriod": "period_mismatch",
        "BadValDate": "valuation_date_mismatch",
        "ZeroNI": "missing_denominator",
        "NegBV": "missing_denominator",
        "NoEV": "missing_market_numerator",
    }

    pe = by_code["price_to_earnings"]
    assert pe.q1_multiple == Decimal("17.5") and pe.median_multiple == 20 and pe.q3_multiple == Decimal("22.5")
    assert pe.implied_equity_range["median"] == 300
    assert {e.company: e.reason for e in pe.excluded_peers}["ZeroNI"] == "invalid_denominator"

    pb = by_code["price_to_book"]
    assert pb.median_multiple == 4
    assert pb.implied_equity_range["median"] == 320
    assert {e.company: e.reason for e in pb.excluded_peers}["NegBV"] == "invalid_denominator"

    ev_rev = by_code["ev_to_revenue"]
    assert ev_rev.median_multiple == 3
    assert ev_rev.implied_range["q1"] == 250 and ev_rev.implied_range["q3"] == 350


def test_valuation_readiness_exposes_missing_inputs_without_fabrication(steady_case):
    _, model, wacc, bridge = steady_case
    empty_history = HistoricalInputs(
        basis=make_basis(standard=None),
        end=date(2025, 3, 31),
        opening={},
        suggestions={},
        unavailable={},
    )
    incomplete_model = forecast(empty_history, [{}, {}, {}])
    ready = valuation_readiness(empty_history, incomplete_model)
    assert not ready.forecast_complete
    assert all(status == "blocked" for status in ready.methodologies.values())
    assert "equity_weight" in ready.missing_wacc_inputs
    assert "excess_cash" in ready.missing_equity_bridge_inputs
    assert "valuation_date" in ready.missing_market_inputs

    # Complete forecast with unconfirmed standard remains provisional
    prov_ready = valuation_readiness(
        empty_history,
        model.model_copy(update={"basis": empty_history.basis}),
        wacc=wacc,
        terminal=TerminalInputs(method="perpetual_growth", terminal_growth=manual(".02")),
        bridge=bridge,
    )
    assert prov_ready.methodologies["dcf_perpetual_growth"] == "provisional"
    assert prov_ready.methodologies["dcf_equity_value"] == "provisional"
    assert prov_ready.methodologies["dcf_per_share"] == "provisional"
    assert prov_ready.methodologies["dcf_exit_multiple"] == "blocked"
