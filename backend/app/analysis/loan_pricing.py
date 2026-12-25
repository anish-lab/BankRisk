"""Deterministic bank loan profitability, RAROC and risk-based pricing engine (Phase 4 Block C)."""

from collections.abc import Sequence
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Literal

from pydantic import Field, model_validator

from backend.app.analysis.credit_risk import PdBasis, multi_period_expected_loss
from backend.app.analysis.forecast import ONE, ZERO, Amount, Input
from backend.app.analysis.loan_structuring import (
    LoanSchedule,
    LoanStructure,
    LoanTerms,
    build_amortization_schedule,
)
from backend.app.schemas.catalog import Contract

PRICING_DISCLAIMER = (
    "Illustrative bank-economics and risk-based pricing analysis only. "
    "Allocated capital is NOT a Basel regulatory risk weight or compliance metric; "
    "outputs are NOT binding loan quotes or lending approvals."
)


class BankEconomicsInput(Contract):
    cost_of_funds_rate: Input
    annual_operating_cost: Input
    pd_values: tuple[Amount, ...] = Field(min_length=1)
    pd_basis: PdBasis = "conditional_hazard"
    lgd_values: tuple[Amount, ...] = Field(min_length=1)
    origination_cost: Input | None = None
    tax_rate: Input | None = None
    economic_capital_ratio: Input | None = None
    cost_of_capital_rate: Input | None = None
    target_raroc: Input | None = None
    discount_rate: Input | None = None
    # Default: contractual income minus survival-adjusted ECL (prevents double counting losses).
    income_basis: Literal["contractual_less_ecl"] = "contractual_less_ecl"

    @model_validator(mode="after")
    def validate_economics(self):
        if self.cost_of_funds_rate.value < ZERO:
            raise ValueError("cost_of_funds_rate must be non-negative")
        if self.annual_operating_cost.value < ZERO:
            raise ValueError("annual_operating_cost must be non-negative")
        if self.origination_cost is not None and self.origination_cost.value < ZERO:
            raise ValueError("origination_cost must be non-negative")
        if self.tax_rate is not None and not ZERO <= self.tax_rate.value <= ONE:
            raise ValueError("tax_rate must be between 0 and 1")
        if (
            self.economic_capital_ratio is not None
            and not ZERO <= self.economic_capital_ratio.value <= ONE
        ):
            raise ValueError("economic_capital_ratio must be between 0 and 1")
        if (
            self.cost_of_capital_rate is not None
            and self.cost_of_capital_rate.value < ZERO
        ):
            raise ValueError("cost_of_capital_rate must be non-negative")
        if self.target_raroc is not None and self.target_raroc.value < ZERO:
            raise ValueError("target_raroc must be non-negative")
        if self.discount_rate is not None and self.discount_rate.value < ZERO:
            raise ValueError("discount_rate must be non-negative")
        if len(self.pd_values) != len(self.lgd_values):
            raise ValueError("pd_values and lgd_values must share the same length")
        return self


class LoanProfitabilityYear(Contract):
    year_index: int
    opening_exposure: Amount
    interest_income: Amount
    fee_income: Amount
    funding_expense: Amount
    net_interest_income: Amount
    operating_expense: Amount
    expected_credit_loss: Amount
    risk_adjusted_pretax_profit: Amount
    tax_expense: Amount | None
    risk_adjusted_after_tax_profit: Amount | None
    allocated_capital: Amount | None
    capital_charge: Amount | None
    economic_profit: Amount | None
    discounted_profit: Amount | None


class LoanProfitabilityResult(Contract):
    years: tuple[LoanProfitabilityYear, ...]
    profit_basis: Literal["after_tax", "pre_tax"]
    total_exposure_years: Amount
    total_interest_income: Amount
    total_fee_income: Amount
    total_funding_expense: Amount
    total_net_interest_income: Amount
    total_operating_expense: Amount
    total_expected_credit_loss: Amount
    total_risk_adjusted_profit: Amount
    total_allocated_capital: Amount | None
    average_allocated_capital: Amount | None = None
    total_capital_charge: Amount | None
    total_economic_profit: Amount | None
    npv_profit: Amount | None
    net_interest_spread: Amount
    nim_proxy: Amount | None
    el_to_exposure: Amount | None
    raroc: Amount | None
    raroc_status: Literal["computed", "zero_capital", "capital_unavailable"]
    target_raroc: Amount | None
    raroc_surplus_or_shortfall: Amount | None
    flags: tuple[str, ...] = ()
    disclaimer: str = PRICING_DISCLAIMER


def evaluate_loan_profitability(
    schedule: LoanSchedule, econ: BankEconomicsInput
) -> LoanProfitabilityResult:
    """Compute period-by-period and summary loan profitability reusing Block B ECL."""
    n = len(schedule.annual_summary)
    if len(econ.pd_values) != n:
        raise ValueError(
            f"pd_values/lgd_values length ({len(econ.pd_values)}) must match loan annual years ({n})"
        )
    q = schedule.terms.monetary_quantum
    exposures = [y.opening_principal for y in schedule.annual_summary]
    ecl = multi_period_expected_loss(
        exposures=exposures,
        pd_values=econ.pd_values,
        pd_basis=econ.pd_basis,
        lgd_values=econ.lgd_values,
    )
    flags: list[str] = ["illustrative_non_basel_capital_allocation"]
    has_tax = econ.tax_rate is not None
    profit_basis: Literal["after_tax", "pre_tax"] = "after_tax" if has_tax else "pre_tax"
    if not has_tax:
        flags.append("pre_tax_basis_no_tax_rate_supplied")

    rows: list[LoanProfitabilityYear] = []
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        tot_exp = ZERO
        tot_int = ZERO
        tot_fee = ZERO
        tot_fund = ZERO
        tot_nii = ZERO
        tot_opex = ZERO
        tot_ecl = ZERO
        tot_profit = ZERO
        tot_cap = ZERO if econ.economic_capital_ratio is not None else None
        tot_chg = (
            ZERO
            if (
                econ.economic_capital_ratio is not None
                and econ.cost_of_capital_rate is not None
            )
            else None
        )
        tot_ep = ZERO if tot_chg is not None else None
        tot_npv = ZERO if econ.discount_rate is not None else None

        for idx, (yr, ecl_row) in enumerate(
            zip(schedule.annual_summary, ecl.rows, strict=True), 1
        ):
            open_exp = yr.opening_principal
            int_inc = yr.interest
            fee_inc = yr.fees + (schedule.terms.upfront_fee if idx == 1 else ZERO)
            fund_exp = (open_exp * econ.cost_of_funds_rate.value).quantize(q)
            nii = int_inc - fund_exp
            opex = econ.annual_operating_cost.value + (
                econ.origination_cost.value
                if idx == 1 and econ.origination_cost is not None
                else ZERO
            )
            el_val = ecl_row.undiscounted_el
            pretax = nii + fee_inc - opex - el_val

            if econ.tax_rate is not None:
                if pretax < ZERO and econ.tax_rate.value > ZERO:
                    flags.append("loss_tax_shield_not_assumed")
                tax = max(ZERO, pretax) * econ.tax_rate.value
                after_tax = pretax - tax
                base_profit = after_tax
            else:
                tax = None
                after_tax = None
                base_profit = pretax

            alloc_cap = (
                None
                if econ.economic_capital_ratio is None
                else open_exp * econ.economic_capital_ratio.value
            )
            cap_chg = (
                None
                if alloc_cap is None or econ.cost_of_capital_rate is None
                else alloc_cap * econ.cost_of_capital_rate.value
            )
            # Economic profit subtracts capital charge ONCE (never subtracted from RAROC numerator).
            econ_prof = None if cap_chg is None else base_profit - cap_chg
            disc_prof = (
                None
                if econ.discount_rate is None
                else base_profit / ((ONE + econ.discount_rate.value) ** idx)
            )

            tot_exp += open_exp
            tot_int += int_inc
            tot_fee += fee_inc
            tot_fund += fund_exp
            tot_nii += nii
            tot_opex += opex
            tot_ecl += el_val
            tot_profit += base_profit
            if tot_cap is not None and alloc_cap is not None:
                tot_cap += alloc_cap
            if tot_chg is not None and cap_chg is not None:
                tot_chg += cap_chg
            if tot_ep is not None and econ_prof is not None:
                tot_ep += econ_prof
            if tot_npv is not None and disc_prof is not None:
                tot_npv += disc_prof

            rows.append(
                LoanProfitabilityYear(
                    year_index=idx,
                    opening_exposure=open_exp,
                    interest_income=int_inc,
                    fee_income=fee_inc,
                    funding_expense=fund_exp,
                    net_interest_income=nii,
                    operating_expense=opex,
                    expected_credit_loss=el_val,
                    risk_adjusted_pretax_profit=pretax,
                    tax_expense=tax,
                    risk_adjusted_after_tax_profit=after_tax,
                    allocated_capital=alloc_cap,
                    capital_charge=cap_chg,
                    economic_profit=econ_prof,
                    discounted_profit=disc_prof,
                )
            )

        spread = schedule.terms.annual_interest_rate - econ.cost_of_funds_rate.value
        nim = None if tot_exp == ZERO else tot_nii / tot_exp
        el_ratio = None if tot_exp == ZERO else tot_ecl / tot_exp

        avg_cap = None if tot_cap is None else tot_cap / Decimal(n)
        if tot_cap is None:
            raroc, raroc_status = None, "capital_unavailable"
        elif tot_cap == ZERO:
            raroc, raroc_status = None, "zero_capital"
        else:
            raroc, raroc_status = tot_profit / tot_cap, "computed"

        target = econ.target_raroc.value if econ.target_raroc else None
        raroc_gap = (
            None if raroc is None or target is None else raroc - target
        )
        if raroc_gap is not None and raroc_gap < ZERO:
            flags.append("below_target_raroc")
        if tot_profit < ZERO:
            flags.append("negative_risk_adjusted_profit")

    return LoanProfitabilityResult(
        years=tuple(rows),
        profit_basis=profit_basis,
        total_exposure_years=tot_exp,
        total_interest_income=tot_int,
        total_fee_income=tot_fee,
        total_funding_expense=tot_fund,
        total_net_interest_income=tot_nii,
        total_operating_expense=tot_opex,
        total_expected_credit_loss=tot_ecl,
        total_risk_adjusted_profit=tot_profit,
        total_allocated_capital=tot_cap,
        average_allocated_capital=avg_cap,
        total_capital_charge=tot_chg,
        total_economic_profit=tot_ep,
        npv_profit=tot_npv,
        net_interest_spread=spread,
        nim_proxy=nim,
        el_to_exposure=el_ratio,
        raroc=raroc,
        raroc_status=raroc_status,
        target_raroc=target,
        raroc_surplus_or_shortfall=raroc_gap,
        flags=tuple(dict.fromkeys(flags)),
    )


class LoanPricingResult(Contract):
    proposed_rate: Amount
    proposed_profitability: LoanProfitabilityResult
    break_even_rate: Amount | None
    break_even_status: Literal["solved", "infeasible", "not_converged"]
    target_raroc_rate: Amount | None
    target_raroc_status: Literal["solved", "infeasible", "unavailable", "not_converged"]
    spread_vs_break_even: Amount | None
    spread_vs_target_raroc: Amount | None
    solver_tolerance: Amount
    max_iterations: int
    flags: tuple[str, ...] = ()
    disclaimer: str = PRICING_DISCLAIMER


def _bisect_rate(
    terms: LoanTerms,
    econ: BankEconomicsInput,
    objective,
    *,
    low: Decimal,
    high: Decimal,
    tol: Decimal,
    max_iter: int,
) -> tuple[Decimal | None, Literal["solved", "infeasible", "not_converged"]]:
    def eval_at(rate: Decimal) -> Decimal | None:
        sched = build_amortization_schedule(
            terms.model_copy(update={"annual_interest_rate": rate})
        )
        return objective(evaluate_loan_profitability(sched, econ))

    f_lo = eval_at(low)
    f_hi = eval_at(high)
    if f_lo is None or f_hi is None:
        return None, "infeasible"
    if f_lo >= ZERO:
        return low, "solved"
    if f_hi < ZERO:
        return None, "infeasible"

    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        lo, hi = low, high
        for _ in range(max_iter):
            mid = (lo + hi) / Decimal(2)
            f_mid = eval_at(mid)
            if f_mid is None:
                return None, "infeasible"
            if abs(hi - lo) <= tol or f_mid == ZERO:
                # Return conservative upper bracket endpoint so quantized schedules meet or exceed target.
                candidate = (mid if f_mid == ZERO else hi).quantize(tol, rounding=ROUND_HALF_EVEN)
                if eval_at(candidate) is not None and eval_at(candidate) < ZERO:
                    candidate = (candidate + tol)
                return candidate, "solved"
            if f_mid >= ZERO:
                hi = mid
            else:
                lo = mid
    return None, "not_converged"


def solve_loan_pricing(
    terms: LoanTerms,
    econ: BankEconomicsInput,
    *,
    max_rate: Decimal = Decimal("1.00"),
    tol: Decimal = Decimal("0.000001"),
    max_iter: int = 60,
) -> LoanPricingResult:
    """Solve break-even and target-RAROC lending rates via bounded deterministic bisection."""
    if max_rate <= ZERO or tol <= ZERO or max_iter < 1:
        raise ValueError("Invalid solver bounds")
    proposed_sched = build_amortization_schedule(terms)
    proposed_prof = evaluate_loan_profitability(proposed_sched, econ)
    flags = list(proposed_prof.flags)

    be_rate, be_status = _bisect_rate(
        terms,
        econ,
        lambda p: p.total_risk_adjusted_profit,
        low=ZERO,
        high=max_rate,
        tol=tol,
        max_iter=max_iter,
    )

    if econ.target_raroc is None or proposed_prof.raroc_status != "computed":
        tr_rate, tr_status = None, "unavailable"
    else:
        target = econ.target_raroc.value
        tr_rate, tr_status = _bisect_rate(
            terms,
            econ,
            lambda p: None if p.raroc is None else p.raroc - target,
            low=ZERO,
            high=max_rate,
            tol=tol,
            max_iter=max_iter,
        )
        if tr_status == "infeasible":
            flags.append("target_raroc_infeasible_within_rate_bounds")

    with localcontext() as ctx:
        ctx.prec = 60
        spread_be = (
            None if be_rate is None else terms.annual_interest_rate - be_rate
        )
        spread_tr = (
            None if tr_rate is None else terms.annual_interest_rate - tr_rate
        )

    return LoanPricingResult(
        proposed_rate=terms.annual_interest_rate,
        proposed_profitability=proposed_prof,
        break_even_rate=be_rate,
        break_even_status=be_status,
        target_raroc_rate=tr_rate,
        target_raroc_status=tr_status,
        spread_vs_break_even=spread_be,
        spread_vs_target_raroc=spread_tr,
        solver_tolerance=tol,
        max_iterations=max_iter,
        flags=tuple(dict.fromkeys(flags)),
    )


class PricingSensitivityRow(Contract):
    driver: str
    driver_value: str
    total_profit: Amount
    raroc: Amount | None
    below_target_raroc: bool | None


def pricing_sensitivity(
    terms: LoanTerms,
    econ: BankEconomicsInput,
    driver: Literal[
        "lending_rate",
        "cost_of_funds_rate",
        "pd",
        "lgd",
        "operating_cost",
        "economic_capital_ratio",
        "structure",
    ],
    values: Sequence[Decimal | LoanStructure],
) -> tuple[PricingSensitivityRow, ...]:
    """Evaluate bank profitability and RAROC across a single pricing driver."""
    rows: list[PricingSensitivityRow] = []
    for val in values:
        t_cur, e_cur = terms, econ
        if driver == "lending_rate":
            t_cur = terms.model_copy(update={"annual_interest_rate": val})
        elif driver == "structure":
            t_cur = terms.model_copy(update={"structure": val})
        elif driver == "cost_of_funds_rate":
            e_cur = econ.model_copy(
                update={"cost_of_funds_rate": econ.cost_of_funds_rate.model_copy(update={"value": val})}
            )
        elif driver == "operating_cost":
            e_cur = econ.model_copy(
                update={"annual_operating_cost": econ.annual_operating_cost.model_copy(update={"value": val})}
            )
        elif driver == "economic_capital_ratio":
            ratio_in = (
                econ.economic_capital_ratio.model_copy(update={"value": val})
                if econ.economic_capital_ratio
                else Input(
                    value=val,
                    source="manual",
                    status="user_supplied",
                    methodology="Sensitivity capital ratio",
                )
            )
            e_cur = econ.model_copy(update={"economic_capital_ratio": ratio_in})
        elif driver == "pd":
            e_cur = econ.model_copy(
                update={"pd_values": tuple(val for _ in econ.pd_values)}
            )
        elif driver == "lgd":
            e_cur = econ.model_copy(
                update={"lgd_values": tuple(val for _ in econ.lgd_values)}
            )
        sched = build_amortization_schedule(t_cur)
        prof = evaluate_loan_profitability(sched, e_cur)
        breached = (
            None
            if prof.raroc_surplus_or_shortfall is None
            else prof.raroc_surplus_or_shortfall < ZERO
        )
        rows.append(
            PricingSensitivityRow(
                driver=driver,
                driver_value=str(val),
                total_profit=prof.total_risk_adjusted_profit,
                raroc=prof.raroc,
                below_target_raroc=breached,
            )
        )
    return tuple(rows)
