"""Simplified corporate credit risk, collateral recovery and ECL engine (Phase 4 Block B)."""

from collections.abc import Sequence
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Literal

from pydantic import Field, model_validator

from backend.app.analysis.forecast import ONE, ZERO, Amount, Input
from backend.app.schemas.catalog import Contract

ECL_DISCLAIMER = (
    "Simplified illustrative expected credit loss calculation ONLY; "
    "NOT fully IFRS 9 compliant, NOT a calibrated PD/LGD model, and NOT a lending approval."
)
PdBasis = Literal["conditional_hazard", "marginal", "cumulative"]


def _check_unit_prob(val: Decimal, label: str) -> None:
    if not ZERO <= val <= ONE:
        raise ValueError(f"{label} must be between 0 and 1 (got {val})")


class CollateralInput(Contract):
    market_value: Input
    haircut: Input
    recovery_costs: Input
    recovery_discount_rate: Input | None = None
    recovery_delay_years: Amount = Field(default=ZERO, ge=0)

    @model_validator(mode="after")
    def validate_collateral(self):
        if self.market_value.value < ZERO:
            raise ValueError("collateral market_value must be non-negative")
        _check_unit_prob(self.haircut.value, "collateral haircut")
        if self.recovery_costs.value < ZERO:
            raise ValueError("recovery_costs must be non-negative")
        if (
            self.recovery_discount_rate is not None
            and self.recovery_discount_rate.value < ZERO
        ):
            raise ValueError("recovery_discount_rate must be non-negative")
        return self


class CollateralRecoveryResult(Contract):
    exposure_at_default: Amount
    gross_market_value: Amount
    haircut_adjusted_value: Amount
    recovery_costs: Amount
    net_recovery_before_cap: Amount
    capped_recovery: Amount
    implied_lgd: Amount | None
    flags: tuple[str, ...] = ()


def compute_collateral_recovery(
    ead: Decimal, collateral: CollateralInput
) -> CollateralRecoveryResult:
    """Calculate haircut-, cost- and discount-adjusted recovery capped at eligible EAD."""
    if ead < ZERO:
        raise ValueError("EAD must be non-negative")
    flags: list[str] = []
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        haircut_val = collateral.market_value.value * (ONE - collateral.haircut.value)
        raw_net = max(ZERO, haircut_val - collateral.recovery_costs.value)
        if (
            collateral.recovery_discount_rate is not None
            and collateral.recovery_delay_years > ZERO
        ):
            # Integer exponent supported cleanly; fractional delay approximated only if integer.
            if collateral.recovery_delay_years == int(collateral.recovery_delay_years):
                disc = (ONE + collateral.recovery_discount_rate.value) ** int(
                    collateral.recovery_delay_years
                )
            else:
                disc = (
                    (ONE + collateral.recovery_discount_rate.value).ln()
                    * collateral.recovery_delay_years
                ).exp()
            raw_net = raw_net / disc
        capped = min(raw_net, ead)
        if raw_net > ead:
            flags.append("recovery_capped_at_ead")
        if ead == ZERO:
            implied_lgd = None
            flags.append("zero_ead_lgd_undefined")
        else:
            implied_lgd = (ead - capped) / ead
    return CollateralRecoveryResult(
        exposure_at_default=ead,
        gross_market_value=collateral.market_value.value,
        haircut_adjusted_value=haircut_val,
        recovery_costs=collateral.recovery_costs.value,
        net_recovery_before_cap=raw_net,
        capped_recovery=capped,
        implied_lgd=implied_lgd,
        flags=tuple(flags),
    )


class SinglePeriodEclResult(Contract):
    ead: Amount
    pd: Amount
    lgd: Amount
    lgd_source: Literal["manual", "collateral_derived"]
    expected_loss: Amount
    collateral_detail: CollateralRecoveryResult | None = None
    disclaimer: str = ECL_DISCLAIMER


def single_period_expected_loss(
    *,
    ead: Input,
    pd: Input,
    lgd_manual: Input | None = None,
    collateral: CollateralInput | None = None,
) -> SinglePeriodEclResult:
    """Compute EL = PD * LGD * EAD preventing double-counting of collateral recovery."""
    if ead.value < ZERO:
        raise ValueError("EAD must be non-negative")
    _check_unit_prob(pd.value, "PD")
    if (lgd_manual is None) == (collateral is None):
        raise ValueError(
            "Supply exactly one of lgd_manual or collateral to prevent double-counting recovery"
        )
    coll_res: CollateralRecoveryResult | None = None
    if lgd_manual is not None:
        _check_unit_prob(lgd_manual.value, "LGD")
        lgd_val = lgd_manual.value
        lgd_src: Literal["manual", "collateral_derived"] = "manual"
    else:
        assert collateral is not None
        coll_res = compute_collateral_recovery(ead.value, collateral)
        lgd_val = ZERO if coll_res.implied_lgd is None else coll_res.implied_lgd
        lgd_src = "collateral_derived"

    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        el = pd.value * lgd_val * ead.value
    return SinglePeriodEclResult(
        ead=ead.value,
        pd=pd.value,
        lgd=lgd_val,
        lgd_source=lgd_src,
        expected_loss=el,
        collateral_detail=coll_res,
    )


class MultiPeriodEclRow(Contract):
    period: int
    ead: Amount
    input_pd: Amount
    survival_start: Amount
    marginal_pd: Amount
    cumulative_pd: Amount
    lgd: Amount
    discount_rate: Amount
    discount_factor: Amount
    undiscounted_el: Amount
    discounted_el: Amount


class MultiPeriodEclResult(Contract):
    pd_basis: PdBasis
    rows: tuple[MultiPeriodEclRow, ...]
    total_undiscounted_el: Amount
    total_discounted_el: Amount
    final_cumulative_pd: Amount
    disclaimer: str = ECL_DISCLAIMER


def multi_period_expected_loss(
    *,
    exposures: Sequence[Amount],
    pd_values: Sequence[Amount],
    pd_basis: PdBasis,
    lgd_values: Sequence[Amount],
    discount_rates: Sequence[Amount] | None = None,
) -> MultiPeriodEclResult:
    """Compute survival-adjusted multi-period ECL without double-counting default probability."""
    n = len(exposures)
    if n == 0 or len(pd_values) != n or len(lgd_values) != n:
        raise ValueError("exposures, pd_values and lgd_values must share the same non-zero length")
    rates = tuple(discount_rates) if discount_rates is not None else (ZERO,) * n
    if len(rates) != n:
        raise ValueError("discount_rates length must match exposures")
    for i in range(n):
        if exposures[i] < ZERO:
            raise ValueError("All exposures must be non-negative")
        _check_unit_prob(pd_values[i], f"pd_values[{i}]")
        _check_unit_prob(lgd_values[i], f"lgd_values[{i}]")
        if rates[i] < ZERO:
            raise ValueError("Discount rates must be non-negative")

    rows: list[MultiPeriodEclRow] = []
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        survival = ONE
        cum_pd = ZERO
        tot_undisc = ZERO
        tot_disc = ZERO
        for t in range(1, n + 1):
            ead_t = exposures[t - 1]
            pd_in = pd_values[t - 1]
            lgd_t = lgd_values[t - 1]
            r_t = rates[t - 1]

            if pd_basis == "conditional_hazard":
                m_pd = survival * pd_in
                surv_start = survival
                survival = survival * (ONE - pd_in)
                cum_pd = cum_pd + m_pd
            elif pd_basis == "marginal":
                surv_start = survival
                m_pd = pd_in
                cum_pd = cum_pd + m_pd
                if cum_pd > ONE:
                    raise ValueError("Sum of marginal PDs cannot exceed 1")
                survival = ONE - cum_pd
            else:
                prev_cum = cum_pd
                if pd_in < prev_cum:
                    raise ValueError("Cumulative PD curve must be non-decreasing")
                surv_start = ONE - prev_cum
                m_pd = pd_in - prev_cum
                cum_pd = pd_in
                survival = ONE - cum_pd

            df = ONE / ((ONE + r_t) ** t)
            undisc_el = m_pd * lgd_t * ead_t
            disc_el = undisc_el * df
            tot_undisc += undisc_el
            tot_disc += disc_el
            rows.append(
                MultiPeriodEclRow(
                    period=t,
                    ead=ead_t,
                    input_pd=pd_in,
                    survival_start=surv_start,
                    marginal_pd=m_pd,
                    cumulative_pd=cum_pd,
                    lgd=lgd_t,
                    discount_rate=r_t,
                    discount_factor=df,
                    undiscounted_el=undisc_el,
                    discounted_el=disc_el,
                )
            )
    return MultiPeriodEclResult(
        pd_basis=pd_basis,
        rows=tuple(rows),
        total_undiscounted_el=tot_undisc,
        total_discounted_el=tot_disc,
        final_cumulative_pd=cum_pd,
    )


class ScenarioEclItem(Contract):
    name: str
    probability: Amount = Field(ge=0, le=1)
    expected_loss: Amount = Field(ge=0)
    cumulative_pd: Amount = Field(ge=0, le=1)


class ScenarioWeightedEclResult(Contract):
    weighted_expected_loss: Amount
    weighted_cumulative_pd: Amount
    scenarios: tuple[ScenarioEclItem, ...]
    disclaimer: str = ECL_DISCLAIMER


def scenario_weighted_expected_loss(
    items: Sequence[ScenarioEclItem],
) -> ScenarioWeightedEclResult:
    """Compute probability-weighted ECL across scenarios whose weights sum to 1."""
    if not items:
        raise ValueError("At least one scenario is required")
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        w_sum = sum((i.probability for i in items), ZERO)
        if w_sum != ONE:
            raise ValueError(f"Scenario probabilities must sum to 1 (got {w_sum})")
        w_el = sum((i.probability * i.expected_loss for i in items), ZERO)
        w_pd = sum((i.probability * i.cumulative_pd for i in items), ZERO)
    return ScenarioWeightedEclResult(
        weighted_expected_loss=w_el,
        weighted_cumulative_pd=w_pd,
        scenarios=tuple(items),
    )


class RiskSensitivityPoint(Contract):
    driver: str
    driver_value: Amount
    expected_loss: Amount
    delta_vs_base: Amount


def credit_risk_sensitivity(
    *,
    base_ead: Decimal,
    base_pd: Decimal,
    base_lgd: Decimal,
    driver: Literal["pd", "lgd", "ead"],
    values: Sequence[Decimal],
) -> tuple[RiskSensitivityPoint, ...]:
    """Single-driver ECL sensitivity preserving exact Decimal arithmetic."""
    _check_unit_prob(base_pd, "base_pd")
    _check_unit_prob(base_lgd, "base_lgd")
    if base_ead < ZERO:
        raise ValueError("base_ead must be non-negative")
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        base_el = base_pd * base_lgd * base_ead
        out: list[RiskSensitivityPoint] = []
        for v in values:
            if driver == "pd":
                _check_unit_prob(v, "pd")
                el = v * base_lgd * base_ead
            elif driver == "lgd":
                _check_unit_prob(v, "lgd")
                el = base_pd * v * base_ead
            else:
                if v < ZERO:
                    raise ValueError("ead must be non-negative")
                el = base_pd * base_lgd * v
            out.append(
                RiskSensitivityPoint(
                    driver=driver,
                    driver_value=v,
                    expected_loss=el,
                    delta_vs_base=el - base_el,
                )
            )
    return tuple(out)
