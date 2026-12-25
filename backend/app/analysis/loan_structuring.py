"""Deterministic corporate loan structuring, amortization and affordability engine (Phase 4 Block B)."""

import calendar
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Literal

from pydantic import Field, model_validator

from backend.app.analysis.credit import ExistingDebtSchedule
from backend.app.analysis.forecast import ONE, ZERO, Amount, Input
from backend.app.analysis.forecast_scenarios import ScenarioResult
from backend.app.schemas.catalog import Contract

Frequency = Literal["monthly", "quarterly", "semi_annual", "annual"]
LoanStructure = Literal["equal_payment", "equal_principal", "interest_only_bullet"]

PAYMENTS_PER_YEAR: dict[Frequency, int] = {
    "monthly": 12,
    "quarterly": 4,
    "semi_annual": 2,
    "annual": 1,
}
LOAN_DISCLAIMER = (
    "Illustrative corporate loan structuring and affordability model only. "
    "NOT a binding term sheet, credit approval, or regulatory capital calculation."
)


def _add_months(start: date, months: int) -> date:
    total = (start.month - 1) + months
    year = start.year + total // 12
    month = total % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


class LoanTerms(Contract):
    principal: Amount = Field(gt=0)
    annual_interest_rate: Amount = Field(ge=0)
    tenure_months: int = Field(ge=1, le=360)
    frequency: Frequency = "annual"
    origination_date: date
    grace_periods: int = Field(default=0, ge=0)
    structure: LoanStructure = "equal_payment"
    upfront_fee: Amount = Field(default=ZERO, ge=0)
    annual_commitment_fee: Amount = Field(default=ZERO, ge=0)
    monetary_quantum: Amount = Decimal("0.01")

    @model_validator(mode="after")
    def validate_schedule_terms(self):
        m = PAYMENTS_PER_YEAR[self.frequency]
        months_per = 12 // m
        if self.tenure_months % months_per != 0:
            raise ValueError(
                f"tenure_months ({self.tenure_months}) must be a multiple of {months_per} for {self.frequency} payments"
            )
        total_periods = self.tenure_months // months_per
        if self.grace_periods >= total_periods:
            raise ValueError(
                f"grace_periods ({self.grace_periods}) must be strictly less than total periods ({total_periods})"
            )
        if (
            self.monetary_quantum <= ZERO
            or self.monetary_quantum.as_tuple().digits[0] != 1
            or any(self.monetary_quantum.as_tuple().digits[1:])
        ):
            raise ValueError("monetary_quantum must be a positive power of ten")
        return self

    @property
    def total_periods(self) -> int:
        return self.tenure_months // (12 // PAYMENTS_PER_YEAR[self.frequency])


class ScheduleRow(Contract):
    period: int
    payment_date: date
    in_grace: bool
    opening_principal: Amount
    interest: Amount
    principal: Amount
    fees: Amount
    total_debt_service: Amount
    closing_principal: Amount


class AnnualDebtSummary(Contract):
    year_index: int
    end_date: date
    opening_principal: Amount
    interest: Amount
    principal: Amount
    fees: Amount
    total_debt_service: Amount
    closing_principal: Amount


class LoanSchedule(Contract):
    terms: LoanTerms
    periodic_rate: Amount
    rows: tuple[ScheduleRow, ...]
    annual_summary: tuple[AnnualDebtSummary, ...]
    total_principal: Amount
    total_interest: Amount
    total_fees: Amount
    total_repayment: Amount
    peak_debt_service: Amount
    average_outstanding: Amount
    principal_reconciliation_diff: Amount
    flags: tuple[str, ...] = ()
    disclaimer: str = LOAN_DISCLAIMER


def build_amortization_schedule(terms: LoanTerms) -> LoanSchedule:
    """Build an exact Decimal amortization schedule with zero closing balance at maturity."""
    m = PAYMENTS_PER_YEAR[terms.frequency]
    months_per = 12 // m
    total_periods = terms.total_periods
    amort_periods = total_periods - terms.grace_periods
    q = terms.monetary_quantum
    flags: list[str] = []

    if terms.grace_periods > 0:
        flags.append("principal_grace_period_interest_paid_no_capitalization")
    if terms.structure == "interest_only_bullet":
        flags.append("bullet_maturity_concentration")
    if terms.annual_interest_rate == ZERO:
        flags.append("zero_interest_rate")

    rows: list[ScheduleRow] = []
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        r = terms.annual_interest_rate / Decimal(m)
        period_fee = (terms.annual_commitment_fee / Decimal(m)).quantize(q)

        # Target periodic payment (equal_payment) or principal (equal_principal)
        annuity_pmt = ZERO
        eq_prin = ZERO
        if terms.structure == "equal_payment":
            if r == ZERO:
                annuity_pmt = (terms.principal / Decimal(amort_periods)).quantize(q)
            else:
                pow_factor = (ONE + r) ** amort_periods
                annuity_pmt = (
                    terms.principal * r * pow_factor / (pow_factor - ONE)
                ).quantize(q)
        elif terms.structure == "equal_principal":
            eq_prin = (terms.principal / Decimal(amort_periods)).quantize(q)

        opening = terms.principal
        total_prin = ZERO
        total_int = ZERO
        total_period_fees = ZERO
        opening_sum = ZERO
        peak_ds = ZERO

        for p in range(1, total_periods + 1):
            pay_date = _add_months(terms.origination_date, p * months_per)
            in_grace = p <= terms.grace_periods
            is_final = p == total_periods
            interest = (opening * r).quantize(q)

            if is_final:
                # Exact residual eliminates rounding drift and enforces closing principal == 0
                principal = opening
            elif in_grace or terms.structure == "interest_only_bullet":
                principal = ZERO
            elif terms.structure == "equal_principal":
                principal = min(opening, eq_prin)
            else:
                principal = min(opening, max(ZERO, annuity_pmt - interest))

            closing = opening - principal
            ds = interest + principal + period_fee
            rows.append(
                ScheduleRow(
                    period=p,
                    payment_date=pay_date,
                    in_grace=in_grace,
                    opening_principal=opening,
                    interest=interest,
                    principal=principal,
                    fees=period_fee,
                    total_debt_service=ds,
                    closing_principal=closing,
                )
            )
            opening_sum += opening
            total_prin += principal
            total_int += interest
            total_period_fees += period_fee
            peak_ds = max(peak_ds, ds)
            opening = closing

        # Group into annual contractual years relative to origination_date
        annual: list[AnnualDebtSummary] = []
        years_count = (total_periods + m - 1) // m
        for yi in range(years_count):
            chunk = rows[yi * m : (yi + 1) * m]
            if not chunk:
                continue
            annual.append(
                AnnualDebtSummary(
                    year_index=yi + 1,
                    end_date=chunk[-1].payment_date,
                    opening_principal=chunk[0].opening_principal,
                    interest=sum((row.interest for row in chunk), ZERO),
                    principal=sum((row.principal for row in chunk), ZERO),
                    fees=sum((row.fees for row in chunk), ZERO),
                    total_debt_service=sum((row.total_debt_service for row in chunk), ZERO),
                    closing_principal=chunk[-1].closing_principal,
                )
            )

        total_fees = terms.upfront_fee + total_period_fees
        total_repay = total_prin + total_int + total_fees
        avg_out = opening_sum / Decimal(total_periods)
        recon_diff = total_prin - terms.principal

    return LoanSchedule(
        terms=terms,
        periodic_rate=r,
        rows=tuple(rows),
        annual_summary=tuple(annual),
        total_principal=total_prin,
        total_interest=total_int,
        total_fees=total_fees,
        total_repayment=total_repay,
        peak_debt_service=peak_ds,
        average_outstanding=avg_out,
        principal_reconciliation_diff=recon_diff,
        flags=tuple(flags),
    )


class AffordabilityYear(Contract):
    scenario_name: str
    scenario_kind: str
    end: date
    existing_debt_service: Amount | None
    proposed_principal: Amount
    proposed_interest: Amount
    proposed_fees: Amount
    combined_debt_service: Amount | None
    cfads_amount: Amount | None
    cfads_is_proxy: bool
    dscr: Amount | None
    interest_coverage: Amount | None
    post_loan_debt_to_ebitda_proxy: Amount | None
    cash_after_proposed_service: Amount | None
    covenant_breaches: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


class AffordabilityResult(Contract):
    status: Literal[
        "affordable_no_breaches",
        "breaches_identified",
        "partial_uncovered_horizon",
        "incomplete_missing_schedule",
    ]
    years: tuple[AffordabilityYear, ...]
    uncovered_loan_years: tuple[int, ...] = ()
    financing_requirement_covered: bool | None = None
    flags: tuple[str, ...] = ()
    disclaimer: str = LOAN_DISCLAIMER


def debt_service_ratios(cfads, service, ebit, interest, ebitda, debt):
    """Shared borrower ratio definitions; missing or unusable denominators stay null."""
    return (
        None if cfads is None or service is None or service == ZERO else cfads / service,
        None if ebit is None or interest is None or interest == ZERO else ebit / interest,
        None if debt is None or ebitda is None or ebitda <= ZERO else debt / ebitda,
    )


def assess_loan_affordability(
    schedule: LoanSchedule,
    scenario_results: Sequence[ScenarioResult],
    existing_schedule: ExistingDebtSchedule | None = None,
    *,
    forecast_includes_proposed_debt: bool = False,
    min_dscr: Decimal = Decimal("1.25"),
    min_interest_coverage: Decimal = Decimal("2.50"),
    max_debt_to_ebitda: Decimal = Decimal("3.50"),
    min_operating_cash: Decimal = ZERO,
    explicit_cfads: Mapping[date, Input] | None = None,
    carry_forward_proposed_cash: bool = False,
) -> AffordabilityResult:
    """Evaluate combined existing + proposed loan affordability across scenarios."""
    if forecast_includes_proposed_debt:
        raise ValueError(
            "Cannot overlay loan repayments onto a forecast that already includes the proposed debt (double counting)"
        )
    sched = existing_schedule or ExistingDebtSchedule()
    cfads_override = explicit_cfads or {}
    flags: list[str] = list(schedule.flags)
    years_out: list[AffordabilityYear] = []
    any_missing_sched = False
    any_breach = False
    max_uncovered: set[int] = set()
    req_covered: bool | None = None

    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        for sr in scenario_results:
            fc_years = sr.forecast.years
            fund_years = sr.funding.years
            proposed_cash_delta = schedule.terms.principal - schedule.terms.upfront_fee
            for idx, (fy, fuy) in enumerate(zip(fc_years, fund_years, strict=True)):
                loan_yr = (
                    schedule.annual_summary[idx]
                    if idx < len(schedule.annual_summary)
                    else None
                )
                prop_p = loan_yr.principal if loan_yr else ZERO
                prop_i = loan_yr.interest if loan_yr else ZERO
                prop_f = loan_yr.fees if loan_yr else ZERO
                notes: list[str] = []

                ex_p = sched.principal_repayments.get(fy.end)
                ex_i = sched.interest_payments.get(fy.end)
                ex_l = sched.lease_obligations.get(fy.end)
                ex_p_val = ex_p.value if ex_p is not None else None
                ex_i_val = ex_i.value if ex_i is not None else None
                ex_l_val = (
                    ZERO
                    if sched.leases_already_in_principal_or_interest
                    else (ex_l.value if ex_l is not None else None)
                )
                if None in (ex_p_val, ex_i_val, ex_l_val):
                    any_missing_sched = True
                    ex_ds: Decimal | None = None
                    comb_ds: Decimal | None = None
                    notes.append("Existing debt/lease schedule incomplete")
                else:
                    ex_ds = ex_p_val + ex_i_val + ex_l_val
                    comb_ds = ex_ds + prop_p + prop_i + prop_f

                if fy.end in cfads_override:
                    cfads_val = cfads_override[fy.end].value
                    is_px = False
                else:
                    cfads_val = fuy.cfads_proxy
                    is_px = True

                ebit = fy.income_statement["operating_profit"]
                dep = fy.income_statement["depreciation"]
                ebitda_px = None if ebit is None or dep is None else ebit + dep
                tot_int = (
                    None if ex_i_val is None else ex_i_val + prop_i
                )
                ex_debt = fy.balance_sheet["debt"]
                prop_close = loan_yr.closing_principal if loan_yr else ZERO
                dscr, ic, lev = debt_service_ratios(
                    cfads_val, comb_ds, ebit, tot_int, ebitda_px,
                    None if ex_debt is None else ex_debt + prop_close,
                )
                cash_pre = fy.balance_sheet["cash"]
                service = prop_p + prop_i + prop_f
                if carry_forward_proposed_cash:
                    # Each baseline closing cash is cumulative and excludes the proposed facility.
                    proposed_cash_delta -= service
                    cash_after = (
                        None if cash_pre is None else cash_pre + proposed_cash_delta
                    )
                else:
                    proceeds = proposed_cash_delta if idx == 0 else ZERO
                    cash_after = (
                        None if cash_pre is None else cash_pre + proceeds - service
                    )

                breaches: list[str] = []
                if dscr is not None and dscr < min_dscr:
                    breaches.append("min_dscr")
                if ic is not None and ic < min_interest_coverage:
                    breaches.append("min_interest_coverage")
                if lev is not None and lev > max_debt_to_ebitda:
                    breaches.append("max_debt_to_ebitda")
                if cash_after is not None and cash_after < min_operating_cash:
                    breaches.append("min_operating_cash")
                if (
                    schedule.terms.structure == "interest_only_bullet"
                    and loan_yr is not None
                    and loan_yr.year_index == len(schedule.annual_summary)
                    and cash_after is not None
                    and cash_after < ZERO
                ):
                    breaches.append("bullet_maturity_refinancing_required")
                    flags.append("bullet_maturity_stress")
                if breaches:
                    any_breach = True

                years_out.append(
                    AffordabilityYear(
                        scenario_name=sr.scenario.name,
                        scenario_kind=sr.scenario.kind,
                        end=fy.end,
                        existing_debt_service=ex_ds,
                        proposed_principal=prop_p,
                        proposed_interest=prop_i,
                        proposed_fees=prop_f,
                        combined_debt_service=comb_ds,
                        cfads_amount=cfads_val,
                        cfads_is_proxy=is_px,
                        dscr=dscr,
                        interest_coverage=ic,
                        post_loan_debt_to_ebitda_proxy=lev,
                        cash_after_proposed_service=cash_after,
                        covenant_breaches=tuple(breaches),
                        notes=tuple(notes),
                    )
                )

            if len(schedule.annual_summary) > len(fc_years):
                for extra in schedule.annual_summary[len(fc_years) :]:
                    max_uncovered.add(extra.year_index)
            if sr.scenario.kind == "base" and sr.funding.peak_requirement is not None:
                net_proceeds = schedule.terms.principal - schedule.terms.upfront_fee
                req_covered = net_proceeds >= sr.funding.peak_requirement

    uncovered = tuple(sorted(max_uncovered))
    if uncovered:
        flags.append("loan_extends_beyond_forecast_horizon")
    if any_missing_sched:
        flags.append("missing_existing_debt_schedule")

    if any_missing_sched:
        status = "incomplete_missing_schedule"
    elif uncovered:
        status = "partial_uncovered_horizon"
    elif any_breach:
        status = "breaches_identified"
    else:
        status = "affordable_no_breaches"

    return AffordabilityResult(
        status=status,
        years=tuple(years_out),
        uncovered_loan_years=uncovered,
        financing_requirement_covered=req_covered,
        flags=tuple(dict.fromkeys(flags)),
    )
