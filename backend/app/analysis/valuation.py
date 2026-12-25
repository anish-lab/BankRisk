"""Deterministic DCF, comparable-company, sensitivity and readiness valuation engine (Block C)."""

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from itertools import product
from typing import Literal

from pydantic import Field, model_validator

from backend.app.analysis.forecast import (
    ONE,
    ZERO,
    Amount,
    Forecast,
    HistoricalInputs,
    Input,
    add,
    subtract,
)
from backend.app.analysis.forecast_readiness import readiness
from backend.app.analysis.peers import _quantile, _standard_compatible
from backend.app.schemas.analysis import Basis
from backend.app.schemas.catalog import Contract, Text

TerminalMethod = Literal["perpetual_growth", "exit_multiple"]
ExitMetric = Literal["ebitda_proxy", "ebit", "revenue"]
ComparableMultiple = Literal[
    "ev_to_ebitda_proxy",
    "ev_to_revenue",
    "price_to_earnings",
    "price_to_book",
]
MethodologyStatus = Literal["supported", "provisional", "blocked"]

VALUATION_DISCLAIMER = (
    "Analytical valuation output only; not investment advice, a fairness opinion, "
    "or a lending/credit approval."
)
MAX_AXIS_POINTS = 41
MAX_MATRIX_CELLS = 400


def _quantize_money(value: Decimal | None, quantum: Decimal) -> Decimal | None:
    return None if value is None else value.quantize(quantum, rounding=ROUND_HALF_EVEN)


def _require_nonneg(value: Decimal, label: str) -> None:
    if value < ZERO:
        raise ValueError(f"{label} must be non-negative")


def _require_unit_interval(value: Decimal, label: str) -> None:
    if not ZERO <= value <= ONE:
        raise ValueError(f"{label} must be between 0 and 1")


class WaccInputs(Contract):
    equity_weight: Input
    debt_weight: Input
    cost_of_equity: Input
    cost_of_debt: Input
    tax_rate: Input

    @model_validator(mode="after")
    def validate_components(self):
        _require_unit_interval(self.equity_weight.value, "equity_weight")
        _require_unit_interval(self.debt_weight.value, "debt_weight")
        with localcontext() as ctx:
            ctx.prec = 60
            if self.equity_weight.value + self.debt_weight.value != ONE:
                raise ValueError("Capital structure weights must sum to exactly 1")
        _require_nonneg(self.cost_of_equity.value, "cost_of_equity")
        _require_nonneg(self.cost_of_debt.value, "cost_of_debt")
        _require_unit_interval(self.tax_rate.value, "tax_rate")
        return self


class WaccResult(Contract):
    wacc: Amount
    equity_component: Amount
    after_tax_debt_component: Amount
    formula: str
    inputs: WaccInputs
    flags: tuple[str, ...] = ()


def compute_wacc(inputs: WaccInputs) -> WaccResult:
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        eq_part = inputs.equity_weight.value * inputs.cost_of_equity.value
        debt_part = (
            inputs.debt_weight.value
            * inputs.cost_of_debt.value
            * (ONE - inputs.tax_rate.value)
        )
        wacc = eq_part + debt_part
    flags = ("zero_wacc",) if wacc == ZERO else ()
    return WaccResult(
        wacc=wacc,
        equity_component=eq_part,
        after_tax_debt_component=debt_part,
        formula="WACC = E_weight * Ke + D_weight * Kd * (1 - tax_rate)",
        inputs=inputs,
        flags=flags,
    )


class TerminalInputs(Contract):
    method: TerminalMethod
    terminal_growth: Input | None = None
    exit_multiple: Input | None = None
    exit_metric: ExitMetric = "ebitda_proxy"

    @model_validator(mode="after")
    def validate_method_inputs(self):
        if self.method == "perpetual_growth":
            if self.terminal_growth is None:
                raise ValueError(
                    "perpetual_growth terminal value requires terminal_growth"
                )
            if self.terminal_growth.value <= -ONE:
                raise ValueError("terminal_growth must be greater than -1")
        else:
            if self.exit_multiple is None:
                raise ValueError("exit_multiple terminal value requires exit_multiple")
            _require_nonneg(self.exit_multiple.value, "exit_multiple")
        return self


class EquityBridgeInputs(Contract):
    total_debt: Input | None = None
    excess_cash: Input | None = None
    operating_cash: Input | None = None
    non_operating_assets: Input | None = None
    minority_interest: Input | None = None
    preferred_equity: Input | None = None
    other_adjustments: Input | None = None
    diluted_shares: Input | None = None
    share_count_unit: str | None = None

    @model_validator(mode="after")
    def validate_nonneg_items(self):
        for field_name in (
            "total_debt",
            "excess_cash",
            "operating_cash",
            "non_operating_assets",
            "minority_interest",
            "preferred_equity",
        ):
            item = getattr(self, field_name)
            if item is not None:
                _require_nonneg(item.value, field_name)
        if self.diluted_shares is not None and self.diluted_shares.value <= ZERO:
            raise ValueError("diluted_shares must be strictly positive")
        return self


class EquityBridgeResult(Contract):
    enterprise_value: Amount | None
    total_debt: Amount | None
    excess_cash: Amount | None
    operating_cash_excluded: Amount | None
    non_operating_assets: Amount | None
    minority_interest: Amount | None
    preferred_equity: Amount | None
    other_adjustments: Amount | None
    equity_value: Amount | None
    diluted_shares: Amount | None
    implied_value_per_share: Amount | None
    cash_reconciliation_difference: Amount | None
    missing_inputs: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()


class FcffYear(Contract):
    period: int
    end: date
    ebit: Amount | None
    tax_rate: Amount | None
    nopat: Amount | None
    depreciation: Amount | None
    capex: Amount | None
    nwc_change: Amount | None
    fcff: Amount | None
    discount_factor: Amount
    present_value: Amount | None
    flags: tuple[str, ...] = ()


class TerminalResult(Contract):
    method: TerminalMethod
    terminal_metric_name: str
    terminal_metric_value: Amount | None
    terminal_value: Amount | None
    present_value: Amount | None
    implied_perpetual_growth: Amount | None = None
    flags: tuple[str, ...] = ()


class DcfResult(Contract):
    basis: Basis
    opening_end: date
    discounting_convention: Literal["year_end"] = "year_end"
    wacc: Amount
    wacc_detail: WaccResult | None
    projected_years: tuple[FcffYear, ...]
    pv_projected_fcff: Amount | None
    terminal: TerminalResult
    enterprise_value: Amount | None
    terminal_value_share_of_ev: Amount | None
    equity_bridge: EquityBridgeResult
    status: Literal["complete", "incomplete", "unbalanced"]
    missing_inputs: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    disclaimer: str = VALUATION_DISCLAIMER


def _bridge_missing(bridge: EquityBridgeInputs) -> tuple[str, ...]:
    required = (
        "total_debt",
        "excess_cash",
        "non_operating_assets",
        "minority_interest",
        "preferred_equity",
        "other_adjustments",
    )
    return tuple(name for name in required if getattr(bridge, name) is None)


def _evaluate_dcf(
    model: Forecast,
    wacc: Decimal,
    wacc_detail: WaccResult | None,
    terminal: TerminalInputs,
    bridge: EquityBridgeInputs | None = None,
) -> DcfResult:
    if wacc < ZERO:
        raise ValueError("WACC must be non-negative")
    if terminal.method == "perpetual_growth":
        assert terminal.terminal_growth is not None
        if wacc <= terminal.terminal_growth.value:
            raise ValueError(
                "WACC must be strictly greater than terminal growth rate"
            )

    quantum = model.monetary_quantum
    bridge = bridge or EquityBridgeInputs()
    flags: list[str] = list(wacc_detail.flags) if wacc_detail else []
    missing: list[str] = []
    projected: list[FcffYear] = []

    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        for period, year in enumerate(model.years, 1):
            year_flags: list[str] = []
            ebit = year.income_statement["operating_profit"]
            tax_input = year.assumptions.get("tax_rate")
            tax_rate = tax_input.value if tax_input is not None else None
            da = year.income_statement["depreciation"]
            capex = year.schedules["fixed_assets"]["capex"]
            nwc_change = year.schedules["working_capital"]["movement"]

            for label, val in (
                (f"year_{period}.operating_profit", ebit),
                (f"year_{period}.tax_rate", tax_rate),
                (f"year_{period}.depreciation", da),
                (f"year_{period}.capex", capex),
                (f"year_{period}.nwc_change", nwc_change),
            ):
                if val is None:
                    missing.append(label)

            nopat = (
                None
                if ebit is None or tax_rate is None
                else ebit * (ONE - tax_rate)
            )
            if ebit is not None and ebit < ZERO and tax_rate is not None and tax_rate > ZERO:
                year_flags.append("negative_ebit_tax_shield_assumed")
            fcff = (
                None
                if None in (nopat, da, capex, nwc_change)
                else nopat + da - capex - nwc_change
            )
            if fcff is not None and fcff < ZERO:
                year_flags.append("negative_fcff")
            discount_factor = ONE / ((ONE + wacc) ** period)
            pv_fcff = None if fcff is None else fcff * discount_factor
            flags.extend(year_flags)
            projected.append(
                FcffYear(
                    period=period,
                    end=year.end,
                    ebit=ebit,
                    tax_rate=tax_rate,
                    nopat=_quantize_money(nopat, quantum),
                    depreciation=da,
                    capex=capex,
                    nwc_change=nwc_change,
                    fcff=_quantize_money(fcff, quantum),
                    discount_factor=discount_factor,
                    present_value=pv_fcff,
                    flags=tuple(year_flags),
                )
            )

        pv_projected = (
            None
            if any(y.present_value is None for y in projected)
            else sum((y.present_value for y in projected if y.present_value is not None), ZERO)
        )

        last = model.years[-1]
        last_fcff_raw: Decimal | None = None
        if None not in (
            last.income_statement["operating_profit"],
            last.assumptions.get("tax_rate"),
            last.income_statement["depreciation"],
            last.schedules["fixed_assets"]["capex"],
            last.schedules["working_capital"]["movement"],
        ):
            last_tax = last.assumptions["tax_rate"].value
            last_fcff_raw = (
                last.income_statement["operating_profit"] * (ONE - last_tax)
                + last.income_statement["depreciation"]
                - last.schedules["fixed_assets"]["capex"]
                - last.schedules["working_capital"]["movement"]
            )

        horizon = len(model.years)
        terminal_discount_factor = ONE / ((ONE + wacc) ** horizon)
        term_flags: list[str] = []
        implied_g: Decimal | None = None

        if terminal.method == "perpetual_growth":
            assert terminal.terminal_growth is not None
            g = terminal.terminal_growth.value
            metric_name = "final_year_fcff"
            metric_val = last_fcff_raw
            tv = (
                None
                if last_fcff_raw is None
                else last_fcff_raw * (ONE + g) / (wacc - g)
            )
            if g > Decimal("0.05"):
                term_flags.append("elevated_terminal_growth")
            if g < ZERO:
                term_flags.append("negative_terminal_growth")
            if wacc - g < Decimal("0.02"):
                term_flags.append("narrow_wacc_minus_growth_spread")
        else:
            assert terminal.exit_multiple is not None
            multiple = terminal.exit_multiple.value
            if terminal.exit_metric == "ebitda_proxy":
                metric_name = "final_year_ebitda_proxy"
                metric_val = add(
                    last.income_statement["operating_profit"],
                    last.income_statement["depreciation"],
                )
                term_flags.append("exit_multiple_proxy_metric")
            elif terminal.exit_metric == "ebit":
                metric_name = "final_year_ebit"
                metric_val = last.income_statement["operating_profit"]
            else:
                metric_name = "final_year_revenue"
                metric_val = last.income_statement["revenue"]
            if metric_val is None:
                missing.append(f"terminal.{metric_name}")
            tv = None if metric_val is None else metric_val * multiple
            if (
                tv is not None
                and last_fcff_raw is not None
                and (tv + last_fcff_raw) != ZERO
            ):
                implied_g = (tv * wacc - last_fcff_raw) / (tv + last_fcff_raw)
                if implied_g >= wacc or implied_g <= -ONE:
                    term_flags.append("implied_terminal_growth_out_of_bounds")
                elif implied_g > Decimal("0.05"):
                    term_flags.append("elevated_implied_terminal_growth")

        if tv is not None and tv < ZERO:
            term_flags.append("negative_terminal_value")

        pv_tv = None if tv is None else tv * terminal_discount_factor
        ev = None if pv_projected is None or pv_tv is None else pv_projected + pv_tv
        tv_share: Decimal | None = None
        if ev is not None:
            if ev < ZERO:
                flags.append("negative_enterprise_value")
            elif ev > ZERO and pv_tv is not None:
                tv_share = pv_tv / ev
                if tv_share > Decimal("0.80"):
                    term_flags.append("terminal_value_dominates_ev")
        flags.extend(term_flags)

        bridge_missing = _bridge_missing(bridge)
        missing.extend(f"equity_bridge.{name}" for name in bridge_missing)
        bridge_flags: list[str] = []
        equity_value: Decimal | None = None
        if ev is not None and not bridge_missing:
            assert bridge.total_debt is not None
            assert bridge.excess_cash is not None
            assert bridge.non_operating_assets is not None
            assert bridge.minority_interest is not None
            assert bridge.preferred_equity is not None
            assert bridge.other_adjustments is not None
            equity_value = (
                ev
                - bridge.total_debt.value
                + bridge.excess_cash.value
                + bridge.non_operating_assets.value
                - bridge.minority_interest.value
                - bridge.preferred_equity.value
                + bridge.other_adjustments.value
            )
            if equity_value < ZERO:
                bridge_flags.append("negative_equity_value")

        cash_diff: Decimal | None = None
        opening_cash_input = model.opening.get("cash")
        if (
            opening_cash_input is not None
            and bridge.operating_cash is not None
            and bridge.excess_cash is not None
        ):
            cash_diff = opening_cash_input.value - (
                bridge.operating_cash.value + bridge.excess_cash.value
            )
            if cash_diff != ZERO:
                bridge_flags.append("cash_split_differs_from_opening_cash")

        per_share: Decimal | None = None
        if bridge.diluted_shares is None:
            bridge_flags.append("diluted_shares_unavailable")
        elif equity_value is not None:
            per_share = equity_value / bridge.diluted_shares.value

        flags.extend(bridge_flags)

    status: Literal["complete", "incomplete", "unbalanced"]
    if any(y.status == "unbalanced" for y in model.years):
        status = "unbalanced"
    elif ev is None or equity_value is None:
        status = "incomplete"
    else:
        status = "complete"

    return DcfResult(
        basis=model.basis,
        opening_end=model.opening_end,
        wacc=wacc,
        wacc_detail=wacc_detail,
        projected_years=tuple(projected),
        pv_projected_fcff=_quantize_money(pv_projected, quantum),
        terminal=TerminalResult(
            method=terminal.method,
            terminal_metric_name=metric_name,
            terminal_metric_value=_quantize_money(metric_val, quantum),
            terminal_value=_quantize_money(tv, quantum),
            present_value=_quantize_money(pv_tv, quantum),
            implied_perpetual_growth=implied_g,
            flags=tuple(term_flags),
        ),
        enterprise_value=_quantize_money(ev, quantum),
        terminal_value_share_of_ev=tv_share,
        equity_bridge=EquityBridgeResult(
            enterprise_value=_quantize_money(ev, quantum),
            total_debt=bridge.total_debt.value if bridge.total_debt else None,
            excess_cash=bridge.excess_cash.value if bridge.excess_cash else None,
            operating_cash_excluded=bridge.operating_cash.value
            if bridge.operating_cash
            else None,
            non_operating_assets=bridge.non_operating_assets.value
            if bridge.non_operating_assets
            else None,
            minority_interest=bridge.minority_interest.value
            if bridge.minority_interest
            else None,
            preferred_equity=bridge.preferred_equity.value
            if bridge.preferred_equity
            else None,
            other_adjustments=bridge.other_adjustments.value
            if bridge.other_adjustments
            else None,
            equity_value=_quantize_money(equity_value, quantum),
            diluted_shares=bridge.diluted_shares.value
            if bridge.diluted_shares
            else None,
            implied_value_per_share=per_share,
            cash_reconciliation_difference=cash_diff,
            missing_inputs=bridge_missing,
            flags=tuple(bridge_flags),
        ),
        status=status,
        missing_inputs=tuple(dict.fromkeys(missing)),
        flags=tuple(dict.fromkeys(flags)),
    )


def dcf_valuation(
    model: Forecast,
    wacc: WaccInputs,
    terminal: TerminalInputs,
    bridge: EquityBridgeInputs | None = None,
) -> DcfResult:
    """Compute a deterministic DCF enterprise, equity and optional per-share valuation."""
    wacc_result = compute_wacc(wacc)
    return _evaluate_dcf(model, wacc_result.wacc, wacc_result, terminal, bridge)


class ValuationAxis(Contract):
    start: Amount
    stop: Amount
    step: Amount = Field(gt=0)

    def coordinates(self) -> tuple[Decimal, ...]:
        if self.start > self.stop:
            raise ValueError("Sensitivity axis start must not exceed stop")
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.rounding = ROUND_HALF_EVEN
            points = []
            for index in range(MAX_AXIS_POINTS + 1):
                point = self.start + index * self.step
                if point > self.stop:
                    return tuple(points)
                points.append(point)
        raise ValueError(
            f"A valuation sensitivity axis may contain at most {MAX_AXIS_POINTS} values"
        )


class DcfSensitivityCell(Contract):
    wacc: Amount
    terminal_growth: Amount
    enterprise_value: Amount | None = None
    equity_value: Amount | None = None
    implied_value_per_share: Amount | None = None
    terminal_value_share_of_ev: Amount | None = None
    ev_delta_vs_base: Amount | None = None
    status: Literal["available", "unavailable", "invalid"]
    reason: str | None = None
    flags: tuple[str, ...] = ()


class DcfSensitivity(Contract):
    wacc_values: tuple[Amount, ...]
    terminal_growth_values: tuple[Amount, ...]
    base_enterprise_value: Amount | None
    cells: tuple[DcfSensitivityCell, ...]
    disclaimer: str = VALUATION_DISCLAIMER


def dcf_sensitivity(
    model: Forecast,
    wacc_axis: ValuationAxis,
    growth_axis: ValuationAxis,
    *,
    bridge: EquityBridgeInputs | None = None,
    base_enterprise_value: Decimal | None = None,
) -> DcfSensitivity:
    """Compute a WACC versus perpetual-growth sensitivity matrix over the DCF engine."""
    wacc_vals = wacc_axis.coordinates()
    growth_vals = growth_axis.coordinates()
    if len(wacc_vals) * len(growth_vals) > MAX_MATRIX_CELLS:
        raise ValueError(
            f"Valuation sensitivity matrices may contain at most {MAX_MATRIX_CELLS} cells"
        )
    cells: list[DcfSensitivityCell] = []
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        for w, g in product(wacc_vals, growth_vals):
            try:
                term = TerminalInputs(
                    method="perpetual_growth",
                    terminal_growth=Input(
                        value=g,
                        source="manual",
                        status="user_supplied",
                        methodology="Valuation sensitivity terminal growth grid point",
                    ),
                )
                res = _evaluate_dcf(model, w, None, term, bridge)
            except ValueError as exc:
                cells.append(
                    DcfSensitivityCell(
                        wacc=w,
                        terminal_growth=g,
                        status="invalid",
                        reason=str(exc),
                    )
                )
                continue
            ev = res.enterprise_value
            cells.append(
                DcfSensitivityCell(
                    wacc=w,
                    terminal_growth=g,
                    enterprise_value=ev,
                    equity_value=res.equity_bridge.equity_value,
                    implied_value_per_share=res.equity_bridge.implied_value_per_share,
                    terminal_value_share_of_ev=res.terminal_value_share_of_ev,
                    ev_delta_vs_base=subtract(ev, base_enterprise_value),
                    status="unavailable" if ev is None else "available",
                    reason="Enterprise value unavailable from forecast inputs"
                    if ev is None
                    else None,
                    flags=res.flags,
                )
            )
    return DcfSensitivity(
        wacc_values=wacc_vals,
        terminal_growth_values=growth_vals,
        base_enterprise_value=base_enterprise_value,
        cells=tuple(cells),
    )


class MarketSnapshot(Contract):
    basis: Basis
    valuation_date: date
    period_end: date
    source: Text
    share_price: Input | None = None
    diluted_shares: Input | None = None
    market_cap: Input | None = None
    net_debt: Input | None = None
    minority_interest: Input | None = None
    preferred_equity: Input | None = None
    enterprise_value: Input | None = None

    @model_validator(mode="after")
    def validate_positive_market_inputs(self):
        for name in (
            "share_price",
            "diluted_shares",
            "market_cap",
            "minority_interest",
            "preferred_equity",
        ):
            item = getattr(self, name)
            if item is not None and (
                item.value < ZERO
                if name in {"minority_interest", "preferred_equity"}
                else item.value <= ZERO
            ):
                raise ValueError(f"{name} must satisfy domain positivity rules")
        return self

    def resolved_market_cap(self) -> Decimal | None:
        if self.market_cap is not None:
            return self.market_cap.value
        if self.share_price is not None and self.diluted_shares is not None:
            with localcontext() as ctx:
                ctx.prec = 60
                ctx.rounding = ROUND_HALF_EVEN
                return self.share_price.value * self.diluted_shares.value
        return None

    def resolved_enterprise_value(self) -> Decimal | None:
        if self.enterprise_value is not None:
            return self.enterprise_value.value
        mc = self.resolved_market_cap()
        if (
            mc is None
            or self.net_debt is None
            or self.minority_interest is None
            or self.preferred_equity is None
        ):
            return None
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.rounding = ROUND_HALF_EVEN
            return (
                mc
                + self.net_debt.value
                + self.minority_interest.value
                + self.preferred_equity.value
            )


class ComparableCompanyInput(Contract):
    market: MarketSnapshot
    revenue: Input | None = None
    ebitda_proxy: Input | None = None
    net_income: Input | None = None
    book_equity: Input | None = None


class ExcludedComparable(Contract):
    company: str
    reason: str
    detail: str


class ComparableMultipleResult(Contract):
    multiple: ComparableMultiple
    is_proxy: bool
    basis_target: Basis
    valuation_date: date
    eligible_peers: tuple[str, ...]
    peer_multiples: dict[str, Amount]
    excluded_peers: tuple[ExcludedComparable, ...]
    eligible_count: int
    min_multiple: Amount | None
    q1_multiple: Amount | None
    median_multiple: Amount | None
    q3_multiple: Amount | None
    max_multiple: Amount | None
    iqr_multiple: Amount | None
    target_denominator: Amount | None
    implied_metric: Literal["enterprise_value", "equity_value"]
    implied_range: dict[str, Amount | None]
    implied_equity_range: dict[str, Amount | None]
    implied_per_share_range: dict[str, Amount | None]
    flags: tuple[str, ...] = ()
    disclaimer: str = VALUATION_DISCLAIMER


_MULTIPLE_SPECS: dict[
    ComparableMultiple,
    tuple[Literal["ev", "mc"], str, Literal["enterprise_value", "equity_value"], bool],
] = {
    "ev_to_ebitda_proxy": ("ev", "ebitda_proxy", "enterprise_value", True),
    "ev_to_revenue": ("ev", "revenue", "enterprise_value", False),
    "price_to_earnings": ("mc", "net_income", "equity_value", False),
    "price_to_book": ("mc", "book_equity", "equity_value", False),
}


def comparable_valuation(
    target: ComparableCompanyInput,
    peers: Sequence[ComparableCompanyInput],
    *,
    max_period_gap_days: int = 0,
    max_valuation_date_gap_days: int = 0,
    allow_unconfirmed_standard: bool = False,
) -> tuple[ComparableMultipleResult, ...]:
    """Compute peer multiples and implied valuation ranges with strict compatibility gating."""
    if max_period_gap_days < 0 or max_valuation_date_gap_days < 0:
        raise ValueError("Gap tolerances must be non-negative")
    ref_basis = target.market.basis
    ref_period = target.market.period_end
    ref_val_date = target.market.valuation_date
    results: list[ComparableMultipleResult] = []

    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        for multiple_code, (num_kind, denom_attr, implied_kind, is_proxy) in (
            _MULTIPLE_SPECS.items()
        ):
            included: dict[str, Decimal] = {}
            excluded: list[ExcludedComparable] = []
            flags: list[str] = ["proxy_metric_ebitda"] if is_proxy else []
            seen_unconfirmed = False

            for peer in peers:
                p_basis = peer.market.basis
                p_co = p_basis.company
                if p_co == ref_basis.company:
                    excluded.append(
                        ExcludedComparable(
                            company=p_co,
                            reason="target_excluded_from_peers",
                            detail="Target company is excluded from its own peer multiple distribution",
                        )
                    )
                    continue
                if p_basis.scope != ref_basis.scope:
                    excluded.append(
                        ExcludedComparable(
                            company=p_co,
                            reason="scope_mismatch",
                            detail=f"Expected {ref_basis.scope}, found {p_basis.scope}",
                        )
                    )
                    continue
                if p_basis.currency != ref_basis.currency:
                    excluded.append(
                        ExcludedComparable(
                            company=p_co,
                            reason="currency_mismatch",
                            detail=f"Expected {ref_basis.currency}, found {p_basis.currency}",
                        )
                    )
                    continue
                std_ok, std_unconfirmed = _standard_compatible(
                    p_basis.standard, ref_basis.standard, allow_unconfirmed_standard
                )
                if not std_ok:
                    excluded.append(
                        ExcludedComparable(
                            company=p_co,
                            reason="standard_mismatch",
                            detail=f"Expected standard {ref_basis.standard!r}, found {p_basis.standard!r}",
                        )
                    )
                    continue
                if abs((peer.market.period_end - ref_period).days) > max_period_gap_days:
                    excluded.append(
                        ExcludedComparable(
                            company=p_co,
                            reason="period_mismatch",
                            detail=f"Period {peer.market.period_end} exceeds {max_period_gap_days}d gap from {ref_period}",
                        )
                    )
                    continue
                if (
                    abs((peer.market.valuation_date - ref_val_date).days)
                    > max_valuation_date_gap_days
                ):
                    excluded.append(
                        ExcludedComparable(
                            company=p_co,
                            reason="valuation_date_mismatch",
                            detail=f"Valuation date {peer.market.valuation_date} exceeds {max_valuation_date_gap_days}d gap from {ref_val_date}",
                        )
                    )
                    continue

                numerator = (
                    peer.market.resolved_enterprise_value()
                    if num_kind == "ev"
                    else peer.market.resolved_market_cap()
                )
                if numerator is None:
                    excluded.append(
                        ExcludedComparable(
                            company=p_co,
                            reason="missing_market_numerator",
                            detail=f"Missing complete {num_kind.upper()} market input",
                        )
                    )
                    continue
                denom_input = getattr(peer, denom_attr)
                if denom_input is None:
                    excluded.append(
                        ExcludedComparable(
                            company=p_co,
                            reason="missing_denominator",
                            detail=f"Missing {denom_attr}",
                        )
                    )
                    continue
                if denom_input.value <= ZERO:
                    excluded.append(
                        ExcludedComparable(
                            company=p_co,
                            reason="invalid_denominator",
                            detail=f"{denom_attr} must be strictly positive (got {denom_input.value})",
                        )
                    )
                    continue
                if std_unconfirmed:
                    seen_unconfirmed = True
                included[p_co] = numerator / denom_input.value

            if seen_unconfirmed:
                flags.append("unconfirmed_standard_included")
            vals = sorted(included.values())
            n = len(vals)
            if n == 0:
                flags.append("no_eligible_peers")
            elif n < 3:
                flags.append("small_peer_group_quartiles_unavailable")

            min_m = vals[0] if n >= 1 else None
            median_m = _quantile(vals, Decimal("0.5")) if n >= 1 else None
            max_m = vals[-1] if n >= 1 else None
            q1_m = _quantile(vals, Decimal("0.25")) if n >= 3 else None
            q3_m = _quantile(vals, Decimal("0.75")) if n >= 3 else None
            iqr_m = q3_m - q1_m if q1_m is not None and q3_m is not None else None

            target_denom_input = getattr(target, denom_attr)
            target_denom = (
                target_denom_input.value
                if target_denom_input is not None and target_denom_input.value > ZERO
                else None
            )
            if target_denom is None:
                flags.append("target_denominator_unavailable_or_nonpositive")

            stats = {"min": min_m, "q1": q1_m, "median": median_m, "q3": q3_m, "max": max_m}
            implied_range = {
                k: None if v is None or target_denom is None else v * target_denom
                for k, v in stats.items()
            }

            if implied_kind == "equity_value":
                implied_equity = dict(implied_range)
            else:
                tm = target.market
                if (
                    tm.net_debt is not None
                    and tm.minority_interest is not None
                    and tm.preferred_equity is not None
                ):
                    bridge_deduction = (
                        tm.net_debt.value
                        + tm.minority_interest.value
                        + tm.preferred_equity.value
                    )
                    implied_equity = {
                        k: None if v is None else v - bridge_deduction
                        for k, v in implied_range.items()
                    }
                else:
                    implied_equity = {k: None for k in stats}
                    flags.append("target_equity_bridge_incomplete")

            shares = target.market.diluted_shares
            implied_per_share = {
                k: None if v is None or shares is None else v / shares.value
                for k, v in implied_equity.items()
            }

            results.append(
                ComparableMultipleResult(
                    multiple=multiple_code,
                    is_proxy=is_proxy,
                    basis_target=ref_basis,
                    valuation_date=ref_val_date,
                    eligible_peers=tuple(sorted(included)),
                    peer_multiples=dict(sorted(included.items())),
                    excluded_peers=tuple(excluded),
                    eligible_count=n,
                    min_multiple=min_m,
                    q1_multiple=q1_m,
                    median_multiple=median_m,
                    q3_multiple=q3_m,
                    max_multiple=max_m,
                    iqr_multiple=iqr_m,
                    target_denominator=target_denom,
                    implied_metric=implied_kind,
                    implied_range=implied_range,
                    implied_equity_range=implied_equity,
                    implied_per_share_range=implied_per_share,
                    flags=tuple(dict.fromkeys(flags)),
                )
            )
    return tuple(results)


class ValuationReadiness(Contract):
    basis: Basis
    opening_end: date
    forecast_complete: bool
    missing_forecast_inputs: tuple[str, ...]
    missing_wacc_inputs: tuple[str, ...]
    missing_terminal_inputs: tuple[str, ...]
    missing_equity_bridge_inputs: tuple[str, ...]
    missing_market_inputs: tuple[str, ...]
    methodologies: dict[str, MethodologyStatus]
    provenance_counts: dict[str, int]
    notes: tuple[str, ...] = ()


def valuation_readiness(
    history: HistoricalInputs,
    model: Forecast,
    *,
    wacc: WaccInputs | None = None,
    terminal: TerminalInputs | None = None,
    bridge: EquityBridgeInputs | None = None,
    target_market: MarketSnapshot | None = None,
    target_financials: ComparableCompanyInput | None = None,
    eligible_peer_counts: dict[ComparableMultiple, int] | None = None,
) -> ValuationReadiness:
    """Report readiness, missing inputs and provenance counts without fabricating data."""
    fc_ready = readiness(history, model)
    missing_fc = tuple(
        f"{r.kind}:{r.name}@{r.end.isoformat()}" for r in fc_ready.requirements
    )
    missing_wacc = (
        ()
        if wacc is not None
        else (
            "equity_weight",
            "debt_weight",
            "cost_of_equity",
            "cost_of_debt",
            "tax_rate",
        )
    )
    missing_terminal = (
        ()
        if terminal is not None
        else ("terminal_growth_or_exit_multiple",)
    )
    missing_bridge = _bridge_missing(bridge or EquityBridgeInputs())
    missing_market: list[str] = []
    if target_market is None:
        missing_market.extend(
            ("valuation_date", "source", "market_cap_or_share_price_and_shares", "enterprise_value_or_net_debt_bridge")
        )
    else:
        if target_market.resolved_market_cap() is None:
            missing_market.append("market_cap_or_share_price_and_shares")
        if target_market.resolved_enterprise_value() is None:
            missing_market.append("enterprise_value_or_net_debt_bridge")

    prov = {
        "historical_observed_validated": 0,
        "historical_observed_provisional": 0,
        "historical_suggestion": 0,
        "manual_assumed": 0,
        "projected_years_complete": sum(1 for y in model.years if y.status == "complete"),
        "projected_years_incomplete": sum(1 for y in model.years if y.status != "complete"),
        "missing_forecast_inputs": len(missing_fc),
    }
    for item in model.opening.values():
        if item.source == "observed":
            key = (
                "historical_observed_validated"
                if item.status == "validated"
                else "historical_observed_provisional"
            )
            prov[key] += 1
        elif item.source == "manual":
            prov["manual_assumed"] += 1
    for year in model.years:
        for item in year.assumptions.values():
            if item.source == "historical_suggestion":
                prov["historical_suggestion"] += 1
            elif item.source == "manual":
                prov["manual_assumed"] += 1

    has_provisional = (
        history.basis.standard is None
        or prov["historical_observed_provisional"] > 0
        or prov["historical_suggestion"] > 0
    )

    def dcf_status(method_match: bool) -> MethodologyStatus:
        if not fc_ready.complete or wacc is None or not method_match:
            return "blocked"
        return "provisional" if has_provisional else "supported"

    perp_ready = terminal is not None and terminal.method == "perpetual_growth"
    exit_ready = terminal is not None and terminal.method == "exit_multiple"
    any_ev_ready = dcf_status(perp_ready) != "blocked" or dcf_status(exit_ready) != "blocked"
    equity_status: MethodologyStatus = (
        "blocked"
        if not any_ev_ready or missing_bridge
        else ("provisional" if has_provisional else "supported")
    )
    per_share_status: MethodologyStatus = (
        "blocked"
        if equity_status == "blocked"
        or bridge is None
        or bridge.diluted_shares is None
        else equity_status
    )

    counts = eligible_peer_counts or {}
    methods: dict[str, MethodologyStatus] = {
        "dcf_perpetual_growth": dcf_status(perp_ready),
        "dcf_exit_multiple": dcf_status(exit_ready),
        "dcf_equity_value": equity_status,
        "dcf_per_share": per_share_status,
    }
    for code, (_, denom_attr, _, _) in _MULTIPLE_SPECS.items():
        denom_ok = (
            target_financials is not None
            and getattr(target_financials, denom_attr) is not None
            and getattr(target_financials, denom_attr).value > ZERO
        )
        peer_ok = counts.get(code, 0) >= 1
        if target_market is None or not denom_ok or not peer_ok:
            methods[f"comp_{code}"] = "blocked"
        else:
            methods[f"comp_{code}"] = (
                "provisional" if history.basis.standard is None else "supported"
            )

    notes: list[str] = []
    if history.basis.standard is None:
        notes.append("Accounting standard is unconfirmed; outputs remain provisional.")
    if not fc_ready.complete:
        notes.append("Linked forecast is incomplete; DCF cannot be computed.")
    if bridge is None or missing_bridge:
        notes.append(
            "Equity bridge is incomplete; missing components are never defaulted to zero."
        )
    if target_market is None:
        notes.append(
            "No sourced market snapshot supplied; comparable valuation is blocked."
        )
    return ValuationReadiness(
        basis=model.basis,
        opening_end=model.opening_end,
        forecast_complete=fc_ready.complete,
        missing_forecast_inputs=missing_fc,
        missing_wacc_inputs=missing_wacc,
        missing_terminal_inputs=missing_terminal,
        missing_equity_bridge_inputs=missing_bridge,
        missing_market_inputs=tuple(missing_market),
        methodologies=methods,
        provenance_counts=prov,
        notes=tuple(notes),
    )
