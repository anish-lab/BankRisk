"""Deterministic corporate loan portfolio aggregation and illustrative policy checks."""

from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from operator import attrgetter
from typing import Annotated, Literal

from pydantic import Field, model_validator

from backend.app.analysis.credit_risk import (
    CollateralInput,
    PdBasis,
    compute_collateral_recovery,
    multi_period_expected_loss,
    single_period_expected_loss,
)
from backend.app.analysis.forecast import ONE, ZERO, Amount, Input
from backend.app.analysis.loan_pricing import (
    BankEconomicsInput,
    LoanProfitabilityResult,
    evaluate_loan_profitability,
)
from backend.app.analysis.loan_structuring import (
    LoanSchedule,
    LoanStructure,
    build_amortization_schedule,
)
from backend.app.schemas.catalog import Contract, Text

Nonnegative = Annotated[Amount, Field(ge=0, allow_inf_nan=False)]
Fraction = Annotated[Amount, Field(ge=0, le=1, allow_inf_nan=False)]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
ExposureKind = Literal["contractual", "hypothetical"]
SliceKind = Literal["contractual", "hypothetical", "pro_forma"]
ExposureMeasure = Literal["committed", "outstanding", "undrawn", "ead"]
Dimension = Literal[
    "borrower", "group", "sector", "geography", "currency", "security", "maturity"
]
LimitTarget = Literal[
    "borrower",
    "group",
    "sector",
    "geography",
    "currency",
    "unsecured",
    "expected_loss",
    "maturity",
    "raroc",
]
Status = Literal["satisfied", "breached", "incomplete", "not_applicable"]
SCALE = {
    "units": 1,
    "thousands": 1000,
    "lakhs": 100000,
    "millions": 1000000,
    "crores": 10000000,
    "billions": 1000000000,
}


class MonetaryBasis(Contract):
    currency: Currency
    scale: Text


class ExchangeRate(Contract):
    source_currency: Currency
    target_currency: Currency
    valuation_date: date
    rate: Annotated[Amount, Field(gt=0, allow_inf_nan=False)]
    provenance: Text

    @model_validator(mode="after")
    def distinct_currencies(self):
        if self.source_currency == self.target_currency:
            raise ValueError("FX requires distinct source and target currencies")
        return self


class Conversion(Contract):
    target: MonetaryBasis
    quotes: tuple[ExchangeRate, ...] = ()

    @model_validator(mode="after")
    def unique_quotes(self):
        if self.target.scale not in SCALE:
            raise ValueError("FX target must use a supported monetary scale")
        if any(quote.target_currency != self.target.currency for quote in self.quotes):
            raise ValueError("FX quotes must use the declared target currency")
        if len({quote.source_currency for quote in self.quotes}) != len(self.quotes):
            raise ValueError("Duplicate FX source currencies")
        return self


class RiskHorizon(Contract):
    years: int = Field(default=1, ge=1, le=30)
    pd_basis: PdBasis = "conditional_hazard"


class FacilityRisk(Contract):
    horizon: RiskHorizon
    pd: tuple[Input, ...] = ()
    lgd: tuple[Input, ...] = ()
    future_ead: tuple[Nonnegative, ...] = ()

    @model_validator(mode="after")
    def compatible_curves(self):
        for curve in (self.pd, self.lgd):
            if curve and len(curve) != self.horizon.years:
                raise ValueError("PD and LGD curves must span the declared horizon")
            if any(not ZERO <= item.value <= ONE for item in curve):
                raise ValueError("PD and LGD must be between zero and one")
        if self.future_ead and len(self.future_ead) != self.horizon.years - 1:
            raise ValueError("Future EAD must cover each period after year one")
        if (
            self.horizon.pd_basis == "marginal"
            and sum(item.value for item in self.pd) > ONE
        ):
            raise ValueError("Marginal PDs must sum to at most one")
        if self.horizon.pd_basis == "cumulative" and any(
            first.value > second.value for first, second in zip(self.pd, self.pd[1:])
        ):
            raise ValueError("Cumulative PDs must be nondecreasing")
        return self


class Facility(Contract):
    facility_id: Text
    borrower_id: Text
    group_id: Text | None = None
    sector: Text | None = None
    geography: Text | None = None
    money: MonetaryBasis
    kind: ExposureKind
    provenance: Text
    assessment_ref: Text | None = None
    advisory_ref: Text | None = None
    contract_ref: Text | None = None
    committed: Nonnegative
    outstanding: Nonnegative
    undrawn: Nonnegative
    ead: Nonnegative | None = None
    maturity: date | None = None
    schedule: LoanSchedule | None = None
    repayment_structure: LoanStructure | None = None
    annual_rate: Nonnegative | None = None
    fees: Nonnegative | None = None
    security: Literal["secured", "unsecured"] | None = None
    collateral: CollateralInput | None = None
    collateral_ref: Text | None = None
    risk: FacilityRisk | None = None
    risk_class: Text | None = None
    economics: BankEconomicsInput | None = None
    economic_capital: Nonnegative | None = None

    @model_validator(mode="after")
    def consistent_facility(self):
        with localcontext() as ctx:
            ctx.prec = 60
            if self.outstanding + self.undrawn > self.committed:
                raise ValueError(
                    "Outstanding plus undrawn cannot exceed committed amount"
                )
        if self.kind == "contractual" and not self.contract_ref:
            raise ValueError("Contractual exposure requires a contract reference")
        if self.collateral and (not self.collateral_ref or self.security != "secured"):
            raise ValueError(
                "Collateral requires a unique allocation reference and secured classification"
            )
        if self.collateral and self.risk and self.risk.lgd:
            raise ValueError("Choose manual LGD or collateral-derived LGD")
        if self.schedule:
            dates = tuple(row.payment_date for row in self.schedule.rows)
            if (
                not dates
                or tuple(sorted(set(dates))) != dates
                or self.maturity != dates[-1]
            ):
                raise ValueError(
                    "Schedule dates must be unique and end at contractual maturity"
                )
            if (
                self.repayment_structure
                and self.repayment_structure != self.schedule.terms.structure
            ):
                raise ValueError("Repayment classification conflicts with the schedule")
            if (
                self.annual_rate is not None
                and self.annual_rate != self.schedule.terms.annual_interest_rate
            ):
                raise ValueError("Facility rate conflicts with the schedule")
            with localcontext() as ctx:
                ctx.prec = 60
                previous = self.schedule.terms.principal
                for row in self.schedule.rows:
                    if (
                        min(
                            row.opening_principal,
                            row.principal,
                            row.interest,
                            row.fees,
                            row.closing_principal,
                        )
                        < ZERO
                        or row.opening_principal != previous
                        or row.opening_principal - row.principal
                        != row.closing_principal
                    ):
                        raise ValueError(
                            "Schedule cash flows must be nonnegative and reconcile by period"
                        )
                    previous = row.closing_principal
                if dates[0] <= self.schedule.terms.origination_date or previous != ZERO:
                    raise ValueError(
                        "Schedule must start after origination and fully repay principal"
                    )
        if self.economics:
            economics = self.economics
            multi_period_expected_loss(
                exposures=(ZERO,) * len(economics.pd_values),
                pd_values=economics.pd_values,
                pd_basis=economics.pd_basis,
                lgd_values=economics.lgd_values,
            )
        return self


class MaturityBucket(Contract):
    label: Text
    through: date

    @model_validator(mode="after")
    def custom_label(self):
        if self.label in {"due_or_past", "later", "unknown"}:
            raise ValueError("Maturity bucket label is reserved")
        return self


class PolicyLimit(Contract):
    limit_id: Text
    target: LimitTarget
    threshold: Amount
    measure: Literal["amount", "share", "rate"]
    category: Text | None = None
    money: MonetaryBasis | None = None
    severity: Literal["warning", "critical"] = "warning"
    provenance: Text

    @model_validator(mode="after")
    def compatible_limit(self):
        if self.measure == "amount" and not self.money:
            raise ValueError("Monetary limits require currency and scale")
        if self.target == "raroc":
            if (
                self.measure != "rate"
                or self.category
                or not self.threshold.is_finite()
            ):
                raise ValueError("RAROC limits require a finite rate and no category")
        else:
            if not self.threshold.is_finite() or self.threshold < ZERO:
                raise ValueError(
                    "Maximum limits require a finite nonnegative threshold"
                )
            if self.measure == "rate" or (
                self.measure == "share" and self.threshold > ONE
            ):
                raise ValueError(
                    "Supply a monetary amount or a share between zero and one"
                )
            if self.category and self.target in ("unsecured", "expected_loss"):
                raise ValueError("This limit does not accept a category")
        return self


class PortfolioRequest(Contract):
    valuation_date: date
    facilities: tuple[Facility, ...]
    maturity_buckets: tuple[MaturityBucket, ...] = ()
    concentration_measure: ExposureMeasure = "ead"
    top_n: int = Field(default=2, ge=1)
    risk_horizon: RiskHorizon = Field(default_factory=RiskHorizon)
    conversion: Conversion | None = None
    pro_forma_basis: MonetaryBasis | None = None
    limits: tuple[PolicyLimit, ...] = ()
    large_repayment_threshold: Nonnegative | None = None
    large_repayment_basis: MonetaryBasis | None = None

    @model_validator(mode="after")
    def validate_inventory(self):
        if self.pro_forma_basis and any(
            item.money != self.pro_forma_basis for item in self.facilities
        ):
            raise ValueError(
                "A pro forma view requires one exact currency and monetary scale"
            )
        groups = {}
        for facility in self.facilities:
            if (
                groups.setdefault(facility.borrower_id, facility.group_id)
                != facility.group_id
            ):
                raise ValueError(
                    "A borrower must have a consistent group classification"
                )
        for values in (
            [item.facility_id for item in self.facilities],
            [item.collateral_ref for item in self.facilities if item.collateral_ref],
            [item.limit_id for item in self.limits],
            [item.label for item in self.maturity_buckets],
        ):
            if len(values) != len(set(values)):
                raise ValueError(
                    "Duplicate facility, collateral allocation, limit or bucket identifier"
                )
        dates = tuple(item.through for item in self.maturity_buckets)
        if dates and (
            dates[0] <= self.valuation_date or tuple(sorted(set(dates))) != dates
        ):
            raise ValueError(
                "Maturity boundaries must increase after the valuation date"
            )
        if bool(self.large_repayment_basis) != (
            self.large_repayment_threshold is not None
        ):
            raise ValueError(
                "Large repayment threshold and its monetary basis must be supplied together"
            )
        if self.conversion and any(
            quote.valuation_date != self.valuation_date
            for quote in self.conversion.quotes
        ):
            raise ValueError("FX quote date must equal the portfolio valuation date")
        return self


class Exposure(Contract):
    committed: Amount
    outstanding: Amount
    undrawn: Amount
    ead: Amount | None
    known_ead: Amount
    missing_ead_committed: Amount


class ExposureGroup(Contract):
    category: str | None
    facility_ids: tuple[str, ...]
    exposure: Exposure
    share: Amount | None


class Concentration(Contract):
    top_n_borrowers: tuple[str, ...]
    top_n_share: Amount | None
    hhi_0_to_1: Amount | None
    hhi_0_to_10000: Amount | None
    effective_borrower_count: Amount | None


class FacilityResult(Contract):
    facility: Facility
    exposure: Exposure
    fx_factor: Amount
    horizon: RiskHorizon | None
    expected_loss: Amount | None
    pd: Amount | None
    lgd: Amount | None
    collateral_recovery: Amount | None
    missing: tuple[str, ...]
    pricing: LoanProfitabilityResult | None


class LossCoverage(Contract):
    expected_loss: Amount | None
    known_loss: Amount | None
    known_exposure: Amount
    missing_risk_exposure: Amount
    missing_ead_committed: Amount
    coverage: Amount | None
    loss_to_ead: Amount | None
    weighted_pd: Amount | None
    weighted_lgd: Amount | None
    pd_covered_ead: Amount
    lgd_covered_ead: Amount
    uncovered_facility_ids: tuple[str, ...]


class Profitability(Contract):
    compatible: bool
    horizon_end: date | None
    profit_basis: Literal["pre_tax", "after_tax"] | None
    interest: Amount | None
    fees: Amount | None
    funding_cost: Amount | None
    operating_cost: Amount | None
    pricing_expected_loss: Amount | None
    risk_adjusted_profit: Amount | None
    allocated_capital_years: Amount | None
    average_allocated_capital: Amount | None
    economic_capital: Amount | None
    economic_profit: Amount | None
    raroc: Amount | None
    missing_facility_ids: tuple[str, ...]


class Repayment(Contract):
    facility_id: str
    date: date
    principal: Amount
    interest: Amount


class MaturityResult(Contract):
    groups: tuple[ExposureGroup, ...]
    scheduled_repayments: tuple[Repayment, ...]
    principal_by_bucket: dict[str, Amount]
    interest_by_bucket: dict[str, Amount]
    large_repayments: tuple[Repayment, ...] | None
    schedule_missing_outstanding: Amount
    bullet_outstanding: Amount
    bullet_outstanding_by_bucket: dict[str, Amount]
    unknown_structure_outstanding: Amount
    bullet_share: Amount | None


class PolicyResult(Contract):
    limit: PolicyLimit
    status: Status
    category: str | None
    actual: Amount | None
    headroom: Amount | None
    relative_headroom: Amount | None
    affected_exposure: Amount | None
    facility_ids: tuple[str, ...]
    reason: str | None = None


class PortfolioSlice(Contract):
    money: MonetaryBasis
    kind: SliceKind
    converted: bool = False
    exposure: Exposure
    facilities: tuple[FacilityResult, ...]
    groups: dict[Dimension, tuple[ExposureGroup, ...]]
    concentration: Concentration
    borrower_risk: dict[str, LossCoverage]
    risk: LossCoverage
    credit_classes: tuple[ExposureGroup, ...]
    collateral_coverage: Amount | None
    known_collateral_recovery: Amount | None
    collateral_covered_ead: Amount
    profitability: Profitability
    maturity: MaturityResult
    policies: tuple[PolicyResult, ...]


class PortfolioResult(Contract):
    valuation_date: date
    concentration_measure: ExposureMeasure
    risk_horizon: RiskHorizon
    native: tuple[PortfolioSlice, ...]
    converted: tuple[PortfolioSlice, ...]
    pro_forma: PortfolioSlice | None = None
    conversion: Conversion | None
    conversion_unavailable: tuple[str, ...]
    maturity_buckets: tuple[MaturityBucket, ...]
    empty_policies: tuple[PolicyResult, ...] = ()
    disclaimer: str = "Illustrative analytical limits and assumptions. No lending decision or regulatory capital calculation."


def _sum(values: Iterable[Decimal]) -> Decimal:
    return sum(values, ZERO)


def _ratio(numerator: Decimal | None, denominator: Decimal | None) -> Decimal | None:
    return None if numerator is None or not denominator else numerator / denominator


def _total(values: Iterable[Decimal | None]) -> Decimal | None:
    values = tuple(values)
    return (
        None
        if any(item is None for item in values)
        else _sum(item for item in values if item is not None)
    )


def _exposure(rows: Iterable[FacilityResult]) -> Exposure:
    rows = tuple(rows)
    return Exposure(
        committed=_sum(row.exposure.committed for row in rows),
        outstanding=_sum(row.exposure.outstanding for row in rows),
        undrawn=_sum(row.exposure.undrawn for row in rows),
        ead=_total(row.exposure.ead for row in rows),
        known_ead=_sum(row.exposure.known_ead for row in rows),
        missing_ead_committed=_sum(row.exposure.missing_ead_committed for row in rows),
    )


def _known_input(item: Input | None) -> bool:
    return item is not None and item.status != "provisional"


def _usable_schedule(facility: Facility, as_of: date) -> bool:
    if not facility.schedule or facility.schedule.terms.origination_date > as_of:
        return False
    future = tuple(row for row in facility.schedule.rows if row.payment_date > as_of)
    return _sum(row.principal for row in future) == facility.outstanding and (
        not future or future[0].opening_principal == facility.outstanding
    )


def _facility(facility: Facility, as_of: date, factor: Decimal) -> FacilityResult:
    missing = []
    risk = facility.risk
    ead = facility.ead
    collateral = facility.collateral
    recovery = None
    if ead is not None and facility.security == "unsecured":
        recovery = ZERO
    if (
        collateral
        and ead is not None
        and all(
            _known_input(value) for _, value in collateral if isinstance(value, Input)
        )
    ):
        recovery = compute_collateral_recovery(ead, collateral).capped_recovery

    pd_values = (
        tuple(item.value for item in risk.pd)
        if risk and all(map(_known_input, risk.pd))
        else ()
    )
    lgd_values = (
        tuple(item.value for item in risk.lgd)
        if risk and all(map(_known_input, risk.lgd))
        else ()
    )
    exposures = (ead, *(risk.future_ead if risk else ())) if ead is not None else ()
    full_curve = risk is not None and len(exposures) == risk.horizon.years
    if collateral and recovery is not None and full_curve:
        lgd_values = tuple(
            compute_collateral_recovery(value, collateral).implied_lgd or ZERO
            for value in exposures
        )
    pd = None
    if pd_values and risk:
        if risk.horizon.years == 1:
            pd = pd_values[0]
        else:
            # Reuse the PD convention conversion independently of LGD and EAD availability.
            zeros = (ZERO,) * risk.horizon.years
            pd = multi_period_expected_loss(
                exposures=zeros,
                pd_values=pd_values,
                pd_basis=risk.horizon.pd_basis,
                lgd_values=zeros,
            ).final_cumulative_pd
    lgd = lgd_values[0] if lgd_values and risk and risk.horizon.years == 1 else None
    loss = None
    if risk and full_curve and pd_values and lgd_values:
        if risk.horizon.years == 1:
            ead_input = Input(
                value=ead,
                source="manual",
                status="user_supplied",
                methodology=facility.provenance,
            )
            loss = single_period_expected_loss(
                ead=ead_input,
                pd=risk.pd[0],
                lgd_manual=risk.lgd[0] if not collateral else None,
                collateral=collateral,
            ).expected_loss
        else:
            loss = multi_period_expected_loss(
                exposures=exposures,
                pd_values=pd_values,
                pd_basis=risk.horizon.pd_basis,
                lgd_values=lgd_values,
            ).total_undiscounted_el
    if ead is None:
        missing.append("ead")
    if not pd_values:
        missing.append("pd")
    if not lgd_values:
        missing.append("lgd_or_collateral")
    if risk and risk.horizon.years > 1 and not full_curve:
        missing.append("future_ead")
    if recovery is None and ead:
        missing.append("collateral_coverage")

    schedule = facility.schedule
    usable = _usable_schedule(facility, as_of)
    pricing = None
    econ = facility.economics
    if (
        econ
        and schedule
        and usable
        and schedule.terms.origination_date == as_of
        and schedule.terms.tenure_months % 12 == 0
        and len(econ.pd_values) == len(schedule.annual_summary)
        and all(_known_input(value) for _, value in econ if isinstance(value, Input))
    ):
        # Imported payment rows can remain usable for maturity even when the pricing
        # model cannot establish a compatible origination/annual summary.
        standard = build_amortization_schedule(schedule.terms)
        if (
            schedule.rows == standard.rows
            and schedule.annual_summary == standard.annual_summary
        ):
            pricing = evaluate_loan_profitability(standard, econ)
    if not usable and facility.outstanding:
        missing.append("reconciled_schedule")
    if pricing is None:
        missing.append("compatible_pricing")
    return FacilityResult(
        facility=facility,
        fx_factor=factor,
        horizon=risk.horizon if risk else None,
        exposure=Exposure(
            committed=facility.committed * factor,
            outstanding=facility.outstanding * factor,
            undrawn=facility.undrawn * factor,
            ead=ead * factor if ead is not None else None,
            known_ead=(ead or ZERO) * factor,
            missing_ead_committed=facility.committed * factor if ead is None else ZERO,
        ),
        expected_loss=loss * factor if loss is not None else None,
        pd=pd,
        lgd=lgd,
        collateral_recovery=recovery * factor if recovery is not None else None,
        missing=tuple(missing),
        pricing=pricing,
    )


def _ids(rows: Iterable[FacilityResult]) -> tuple[str, ...]:
    return tuple(row.facility.facility_id for row in rows)


def _groups(rows, classification, measure, denominator):
    categorized = defaultdict(list)
    for row in rows:
        categorized[classification(row.facility)].append(row)
    entries = []
    for category, members in sorted(
        categorized.items(), key=lambda pair: (pair[0] is None, pair[0] or "")
    ):
        exposure = _exposure(members)
        entries.append(
            ExposureGroup(
                category=category,
                facility_ids=_ids(members),
                exposure=exposure,
                share=_ratio(getattr(exposure, measure), denominator),
            )
        )
    return tuple(entries)


def _bucket(request: PortfolioRequest, due: date | None) -> str | None:
    if due is None:
        return None
    if due <= request.valuation_date:
        return "due_or_past"
    return next(
        (bucket.label for bucket in request.maturity_buckets if due <= bucket.through),
        "later",
    )


def _concentration(borrowers, top_n):
    ranked = sorted(
        (group for group in borrowers if group.share),
        key=lambda group: (-group.share, group.category),
    )
    top = ranked[:top_n]
    hhi = _sum(group.share**2 for group in ranked) if ranked else None
    return Concentration(
        top_n_borrowers=tuple(group.category for group in top),
        top_n_share=_sum(group.share for group in top) if top else None,
        hhi_0_to_1=hhi,
        hhi_0_to_10000=hhi * 10000 if hhi is not None else None,
        effective_borrower_count=_ratio(ONE, hhi),
    )


def _loss_coverage(rows, exposure, horizon):
    compatible = [
        row for row in rows if row.horizon == horizon and row.exposure.ead is not None
    ]
    known = [row for row in compatible if row.expected_loss is not None]
    # A zero EAD facility contributes no one-year loss. For longer horizons its
    # future draw profile must still be checked before it is considered complete.
    known_ids = set(_ids(known))
    uncovered = [
        row
        for row in rows
        if row.facility.facility_id not in known_ids
        and (row.exposure.ead != ZERO or horizon.years > 1)
    ]
    known_exposure = _sum(row.exposure.known_ead for row in known)
    known_loss = _sum(row.expected_loss for row in known) if known else None
    total_loss = None if uncovered else known_loss if known_loss is not None else ZERO
    pd_rows = [row for row in compatible if row.pd is not None]
    lgd_rows = [row for row in compatible if row.lgd is not None]
    pd_ead = _sum(row.exposure.known_ead for row in pd_rows)
    lgd_ead = _sum(row.exposure.known_ead for row in lgd_rows)
    return LossCoverage(
        expected_loss=total_loss,
        known_loss=known_loss,
        known_exposure=known_exposure,
        missing_risk_exposure=_sum(row.exposure.known_ead for row in uncovered),
        missing_ead_committed=exposure.missing_ead_committed,
        coverage=_ratio(known_exposure, exposure.ead),
        loss_to_ead=_ratio(total_loss, exposure.ead),
        weighted_pd=_ratio(
            _sum(row.pd * row.exposure.known_ead for row in pd_rows), pd_ead
        ),
        weighted_lgd=_ratio(
            _sum(row.lgd * row.exposure.known_ead for row in lgd_rows), lgd_ead
        ),
        pd_covered_ead=pd_ead,
        lgd_covered_ead=lgd_ead,
        uncovered_facility_ids=_ids(uncovered),
    )


def _profitability(rows):
    active = [row for row in rows if row.exposure.committed or row.exposure.known_ead]
    missing = _ids(row for row in active if row.pricing is None)
    priced = [row for row in active if row.pricing is not None]
    ends = {row.facility.schedule.rows[-1].payment_date for row in priced}
    windows = {len(row.pricing.years) for row in priced}
    conventions = {
        (row.pricing.profit_basis, row.facility.economics.pd_basis) for row in priced
    }
    aligned = bool(priced) and not missing and len(ends) == len(windows) == 1
    compatible = aligned and len(conventions) == 1

    def aggregate(field, eligible=aligned):
        if not eligible:
            return None
        return _total(
            value * row.fx_factor
            if (value := getattr(row.pricing, field)) is not None
            else None
            for row in priced
        )

    economic_profit = aggregate("total_economic_profit", compatible)
    capital_years = aggregate("total_allocated_capital", compatible)
    profit = aggregate("total_risk_adjusted_profit", compatible)
    return Profitability(
        compatible=compatible,
        horizon_end=next(iter(ends)) if aligned else None,
        profit_basis=next(iter(conventions))[0] if compatible else None,
        interest=aggregate("total_interest_income"),
        fees=aggregate("total_fee_income"),
        funding_cost=aggregate("total_funding_expense"),
        operating_cost=aggregate("total_operating_expense"),
        pricing_expected_loss=aggregate("total_expected_credit_loss", compatible),
        risk_adjusted_profit=profit,
        allocated_capital_years=capital_years,
        average_allocated_capital=_ratio(capital_years, Decimal(next(iter(windows))))
        if compatible
        else None,
        economic_capital=_total(
            row.facility.economic_capital * row.fx_factor
            if row.facility.economic_capital is not None
            else None
            for row in active
        )
        if active
        else None,
        economic_profit=economic_profit,
        raroc=_ratio(profit, capital_years),
        missing_facility_ids=missing,
    )


def _maturity(request, rows, groups, basis):
    repayments = []
    missing = ZERO
    bullet_by_bucket = defaultdict(lambda: ZERO)
    unknown = ZERO
    for row in rows:
        facility = row.facility
        schedule = facility.schedule
        structure = (
            schedule.terms.structure if schedule else facility.repayment_structure
        )
        if structure == "interest_only_bullet":
            bullet_by_bucket[_bucket(request, facility.maturity) or "unknown"] += (
                row.exposure.outstanding
            )
        if structure is None:
            unknown += row.exposure.outstanding
        if not _usable_schedule(facility, request.valuation_date):
            missing += row.exposure.outstanding
            continue
        repayments.extend(
            Repayment(
                facility_id=facility.facility_id,
                date=item.payment_date,
                principal=item.principal * row.fx_factor,
                interest=item.interest * row.fx_factor,
            )
            for item in schedule.rows
            if item.payment_date > request.valuation_date
        )
    repayments.sort(key=lambda item: (item.date, item.facility_id))
    principal = defaultdict(lambda: ZERO)
    interest = defaultdict(lambda: ZERO)
    for item in repayments:
        bucket = _bucket(request, item.date)
        principal[bucket] += item.principal
        interest[bucket] += item.interest
    large = None
    if request.large_repayment_basis == basis:
        large = tuple(
            item
            for item in repayments
            if item.principal and item.principal >= request.large_repayment_threshold
        )
    bullet = _sum(bullet_by_bucket.values())
    return MaturityResult(
        groups=groups,
        scheduled_repayments=tuple(repayments),
        principal_by_bucket=dict(principal),
        interest_by_bucket=dict(interest),
        large_repayments=large,
        schedule_missing_outstanding=missing,
        bullet_outstanding=bullet,
        bullet_outstanding_by_bucket=dict(bullet_by_bucket),
        unknown_structure_outstanding=unknown,
        bullet_share=_ratio(bullet, _exposure(rows).outstanding)
        if not unknown
        else None,
    )


def _policy(
    limit,
    request,
    exposure,
    groups,
    rows,
    money,
    risk,
    profitability,
    currency_comparable,
):
    measure = (
        "outstanding" if limit.target == "maturity" else request.concentration_measure
    )
    denominator = getattr(exposure, measure)
    category = limit.category
    affected = None
    actual = None
    ids = _ids(rows)
    reason = None
    if limit.money and limit.money != money:
        return PolicyResult(
            limit=limit,
            status="not_applicable",
            category=category,
            reason="monetary_basis_mismatch",
            actual=None,
            headroom=None,
            relative_headroom=None,
            affected_exposure=None,
            facility_ids=(),
        )

    if limit.target == "raroc":
        actual = profitability.raroc
        affected = exposure.ead
    elif limit.target == "expected_loss":
        actual = risk.expected_loss if limit.measure == "amount" else risk.loss_to_ead
        affected = exposure.ead
    else:
        dimension = "security" if limit.target == "unsecured" else limit.target
        entries = groups[dimension]
        if limit.target == "unsecured":
            category = "unsecured"
        known = [
            group
            for group in entries
            if group.category is not None
            and (category is None or group.category == category)
        ]
        selected = max(
            known,
            key=lambda group: getattr(group.exposure, measure) or ZERO,
            default=None,
        )
        unknown = next((group for group in entries if group.category is None), None)
        if selected:
            category = selected.category
            affected = getattr(selected.exposure, measure)
            ids = selected.facility_ids
        elif category is not None:
            affected = ZERO
            ids = ()
        if (
            limit.target == "currency"
            and limit.measure == "share"
            and not currency_comparable
        ):
            reason = "currency_comparison_requires_complete_conversion"
        else:
            actual = (
                affected if limit.measure == "amount" else _ratio(affected, denominator)
            )
            if unknown and getattr(unknown.exposure, measure) != ZERO:
                reason = "missing_classification"
                ids = tuple(dict.fromkeys((*ids, *unknown.facility_ids)))
            if denominator is None:
                reason = "missing_exposure"
    if actual is None:
        status = (
            "not_applicable"
            if denominator == ZERO and limit.measure != "amount" and reason is None
            else "incomplete"
        )
        headroom = None
    else:
        headroom = (
            actual - limit.threshold
            if limit.target == "raroc"
            else limit.threshold - actual
        )
        if headroom < ZERO and reason != "missing_exposure":
            status = "breached"
        elif reason:
            status = "incomplete"
        else:
            status = "satisfied"
    return PolicyResult(
        limit=limit,
        status=status,
        category=category,
        actual=actual,
        headroom=headroom,
        relative_headroom=_ratio(headroom, abs(limit.threshold)),
        affected_exposure=affected,
        facility_ids=ids,
        reason=reason or ("metric_unavailable" if status == "incomplete" else None),
    )


def _slice(request, kind, money, rows, *, converted, currency_comparable):
    measure = request.concentration_measure
    exposure = _exposure(rows)
    denom = getattr(exposure, measure)
    attributes = {
        "borrower": "borrower_id",
        "group": "group_id",
        "sector": "sector",
        "geography": "geography",
        "security": "security",
    }
    groups = {
        key: _groups(rows, attrgetter(attribute), measure, denom)
        for key, attribute in attributes.items()
    }
    groups["currency"] = _groups(
        rows,
        lambda facility: facility.money.currency,
        measure,
        denom if currency_comparable else None,
    )
    groups["maturity"] = _groups(
        rows,
        lambda facility: _bucket(request, facility.maturity),
        "outstanding",
        exposure.outstanding,
    )
    members = defaultdict(list)
    for row in rows:
        members[row.facility.borrower_id].append(row)
    risk = _loss_coverage(rows, exposure, request.risk_horizon)
    profitability = _profitability(rows)
    recovery_rows = [row for row in rows if row.collateral_recovery is not None]
    known_recovery = (
        _sum(row.collateral_recovery for row in recovery_rows)
        if recovery_rows
        else None
    )
    recovery_ead = _sum(row.exposure.known_ead for row in recovery_rows)
    return PortfolioSlice(
        money=money,
        kind=kind,
        converted=converted,
        facilities=rows,
        exposure=exposure,
        groups=groups,
        concentration=_concentration(groups["borrower"], request.top_n),
        borrower_risk={
            name: _loss_coverage(items, _exposure(items), request.risk_horizon)
            for name, items in sorted(members.items())
        },
        risk=risk,
        credit_classes=_groups(
            rows, lambda facility: facility.risk_class, "ead", exposure.ead
        ),
        collateral_coverage=_ratio(known_recovery, exposure.ead)
        if recovery_ead == exposure.ead
        else None,
        known_collateral_recovery=known_recovery,
        collateral_covered_ead=recovery_ead,
        profitability=profitability,
        maturity=_maturity(request, rows, groups["maturity"], money),
        policies=tuple(
            _policy(
                limit,
                request,
                exposure,
                groups,
                rows,
                money,
                risk,
                profitability,
                currency_comparable,
            )
            for limit in request.limits
        ),
    )


def analyze_portfolio(request: PortfolioRequest) -> PortfolioResult:
    """Report separate native views and, when fully sourced, a translated view per exposure kind."""
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        groups = defaultdict(list)
        kinds = defaultdict(list)
        for item in sorted(request.facilities, key=lambda item: item.facility_id):
            groups[item.kind, item.money].append(item)
            kinds[item.kind].append(item)
        currencies = {
            kind: {item.money.currency for item in items}
            for kind, items in kinds.items()
        }
        native = tuple(
            _slice(
                request,
                kind,
                basis,
                tuple(_facility(item, request.valuation_date, ONE) for item in items),
                converted=False,
                currency_comparable=len(currencies[kind]) == 1,
            )
            for (kind, basis), items in sorted(
                groups.items(),
                key=lambda entry: (
                    entry[0][0],
                    entry[0][1].currency,
                    entry[0][1].scale,
                ),
            )
        )
        converted = []
        unavailable = []
        if request.conversion:
            target = request.conversion.target
            quotes = {
                quote.source_currency: quote.rate for quote in request.conversion.quotes
            } | {target.currency: ONE}
            for kind, items in sorted(kinds.items()):
                missing = [
                    item.facility_id
                    for item in items
                    if item.money.scale not in SCALE
                    or item.money.currency not in quotes
                ]
                if missing:
                    unavailable.extend(missing)
                    continue
                rows = tuple(
                    _facility(
                        item,
                        request.valuation_date,
                        quotes[item.money.currency]
                        * SCALE[item.money.scale]
                        / SCALE[target.scale],
                    )
                    for item in items
                )
                converted.append(
                    _slice(
                        request,
                        kind,
                        target,
                        rows,
                        converted=True,
                        currency_comparable=True,
                    )
                )
        return PortfolioResult(
            valuation_date=request.valuation_date,
            concentration_measure=request.concentration_measure,
            risk_horizon=request.risk_horizon,
            native=native,
            converted=tuple(converted),
            pro_forma=_slice(
                request,
                "pro_forma",
                request.pro_forma_basis,
                tuple(
                    sorted(
                        (row for view in native for row in view.facilities),
                        key=lambda row: row.facility.facility_id,
                    )
                ),
                converted=False,
                currency_comparable=True,
            )
            if request.pro_forma_basis
            else None,
            conversion=request.conversion,
            conversion_unavailable=tuple(unavailable),
            maturity_buckets=request.maturity_buckets,
            empty_policies=tuple(
                PolicyResult(
                    limit=limit,
                    status="not_applicable",
                    category=limit.category,
                    actual=None,
                    headroom=None,
                    relative_headroom=None,
                    affected_exposure=None,
                    facility_ids=(),
                    reason="empty_portfolio",
                )
                for limit in request.limits
            )
            if not native
            else (),
        )
