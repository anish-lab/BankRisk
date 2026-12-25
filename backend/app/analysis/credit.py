"""Deterministic corporate creditworthiness, debt servicing and borrowing-capacity engine (Phase 4 Block A)."""

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, model_validator

from backend.app.analysis.forecast import ONE, ZERO, Amount, Input
from backend.app.analysis.forecast_scenarios import ScenarioResult
from backend.app.schemas.analysis import Basis
from backend.app.schemas.catalog import Contract
from backend.app.schemas.ratios import RatioResult
from backend.app.schemas.trends import TrendReport
from backend.app.schemas.warnings import WarningSignal
from backend.app.schemas.working_capital import WorkingCapitalResult

CREDIT_DISCLAIMER = (
    "Illustrative corporate-banking review aid only. NOT a validated credit rating, "
    "calibrated PD, LGD/ECL estimate, JPMorgan credit policy, or lending approval."
)
DEFAULT_CREDIT_CONFIG = Path(__file__).resolve().parents[3] / "config" / "credit_thresholds.yaml"

RepaymentConvention = Literal["straight_line_annual", "interest_only_bullet"]
DimensionStatus = Literal["assessed", "partial", "insufficient_data"]
AggregateStatus = Literal["complete", "provisional", "incomplete"]
CapacityStatus = Literal["computed", "provisional", "conditional_incomplete", "unavailable"]


class MetricBand(Contract):
    direction: Literal["higher", "lower"]
    bands: tuple[Amount, Amount, Amount, Amount]


class CreditThresholds(Contract):
    version: str
    disclaimer: str
    dimension_weights: dict[str, Amount]
    material_coverage_min: Amount = Field(gt=0, le=1)
    required_dimensions: tuple[str, ...]
    metric_bands: dict[str, MetricBand]
    review_tier_cutoffs: dict[str, Amount]
    default_borrowing_constraints: dict[str, Amount]

    @model_validator(mode="after")
    def check_weights_sum(self):
        with localcontext() as ctx:
            ctx.prec = 60
            total = sum(self.dimension_weights.values(), ZERO)
            if total != ONE:
                raise ValueError(f"Dimension weights must sum to 1 (got {total})")
        return self


def load_credit_thresholds(path: Path | None = None) -> CreditThresholds:
    target = path or DEFAULT_CREDIT_CONFIG
    raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    return CreditThresholds.model_validate(raw)


def _score_metric(value: Decimal, band: MetricBand) -> int:
    s5, s4, s3, s2 = band.bands
    if band.direction == "higher":
        if value >= s5:
            return 5
        if value >= s4:
            return 4
        if value >= s3:
            return 3
        if value >= s2:
            return 2
        return 1
    if value <= s5:
        return 5
    if value <= s4:
        return 4
    if value <= s3:
        return 3
    if value <= s2:
        return 2
    return 1


class MetricEvidence(Contract):
    metric_code: str
    value: Amount | None
    score: int | None = None
    status: Literal["assessed", "missing", "invalid_denominator"]
    is_proxy: bool = False
    data_quality: str = "unavailable"
    source_note: str = ""
    observation_ids: tuple[str, ...] = ()


class DimensionAssessment(Contract):
    dimension: str
    weight: Amount
    status: DimensionStatus
    score: Amount | None = None
    metrics: tuple[MetricEvidence, ...] = ()
    missing_inputs: tuple[str, ...] = ()
    triggered_thresholds: tuple[str, ...] = ()
    explanation: str


class DataQualityAssessment(Contract):
    status: Literal["adequate", "provisional", "deficient"]
    data_quality_warning_count: int
    provisional_item_count: int
    missing_metric_count: int
    standard_unconfirmed: bool
    lease_accounting_provisional: bool
    issues: tuple[str, ...] = ()


class ProposedFacility(Contract):
    annual_interest_rate: Input
    tenure_years: int = Field(ge=1, le=30)
    repayment_convention: RepaymentConvention = "straight_line_annual"

    @model_validator(mode="after")
    def validate_rate(self):
        if self.annual_interest_rate.value < ZERO:
            raise ValueError("Proposed facility interest rate must be non-negative")
        return self

    def annual_debt_service_factor(self) -> Decimal:
        """Peak Year-1 annual debt-service factor per unit of new principal."""
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.rounding = ROUND_HALF_EVEN
            if self.repayment_convention == "straight_line_annual":
                return (ONE / Decimal(self.tenure_years)) + self.annual_interest_rate.value
            return self.annual_interest_rate.value

    def maturity_year_debt_service_factor(self) -> Decimal:
        """Final-year debt-service factor including bullet principal repayment at maturity."""
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.rounding = ROUND_HALF_EVEN
            if self.repayment_convention == "interest_only_bullet":
                return ONE + self.annual_interest_rate.value
            return (ONE / Decimal(self.tenure_years)) + self.annual_interest_rate.value


class ExistingDebtSchedule(Contract):
    """Explicit annual debt service obligations; never inferred from net debt changes."""

    principal_repayments: dict[date, Input] = Field(default_factory=dict)
    interest_payments: dict[date, Input] = Field(default_factory=dict)
    lease_obligations: dict[date, Input] = Field(default_factory=dict)
    leases_already_in_principal_or_interest: bool = False
    source_note: str = "Explicitly supplied debt schedule"


class DebtServicingYear(Contract):
    scenario_name: str
    scenario_kind: str
    end: date
    existing_principal: Amount | None
    existing_interest: Amount | None
    lease_obligations: Amount | None
    total_existing_debt_service: Amount | None
    proposed_new_debt_service: Amount | None
    total_debt_service: Amount | None
    cfads_amount: Amount | None
    cfads_is_proxy: bool
    dscr: Amount | None
    dscr_status: Literal[
        "computed",
        "not_applicable_zero_debt_service",
        "missing_debt_schedule",
        "missing_cfads",
    ]
    notes: tuple[str, ...] = ()


def assess_debt_servicing(
    scenario_results: Sequence[ScenarioResult],
    schedule: ExistingDebtSchedule | None = None,
    *,
    proposed_amount: Decimal | None = None,
    proposed_facility: ProposedFacility | None = None,
    explicit_cfads: Mapping[date, Input] | None = None,
) -> tuple[DebtServicingYear, ...]:
    """Evaluate annual debt servicing across scenarios without inferring repayment schedules."""
    sched = schedule or ExistingDebtSchedule()
    cfads_override = explicit_cfads or {}
    new_ds: Decimal | None = None
    if proposed_amount is not None and proposed_facility is not None:
        if proposed_amount < ZERO:
            raise ValueError("Proposed borrowing amount must be non-negative")
        with localcontext() as ctx:
            ctx.prec = 60
            new_ds = proposed_amount * proposed_facility.annual_debt_service_factor()

    rows: list[DebtServicingYear] = []
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        for sr in scenario_results:
            for yr in sr.funding.years:
                notes: list[str] = []
                p_in = sched.principal_repayments.get(yr.end)
                i_in = sched.interest_payments.get(yr.end)
                l_in = sched.lease_obligations.get(yr.end)

                principal = p_in.value if p_in is not None else None
                interest = i_in.value if i_in is not None else None
                lease = l_in.value if l_in is not None else None

                if principal is None:
                    notes.append("Scheduled principal repayment missing (never inferred from net debt movement)")
                if interest is None:
                    notes.append("Explicit interest payment missing")
                if sched.leases_already_in_principal_or_interest:
                    if lease not in (None, ZERO):
                        raise ValueError(
                            "Lease obligations would be double counted; set lease_obligations to 0 or disable flag"
                        )
                    lease = ZERO
                    notes.append("Lease obligations already included in principal/interest schedule (no double count)")
                elif lease is None:
                    notes.append("Explicit lease obligation missing (provisional Ind AS 116 simplification)")

                existing_ds = (
                    None
                    if None in (principal, interest, lease)
                    else principal + interest + lease
                )
                total_ds = (
                    None
                    if existing_ds is None
                    else (existing_ds + new_ds if new_ds is not None else existing_ds)
                )

                if yr.end in cfads_override:
                    cfads_val = cfads_override[yr.end].value
                    cfads_is_proxy = False
                else:
                    cfads_val = yr.cfads_proxy
                    cfads_is_proxy = True
                    notes.append("Using cfads_proxy (retains interest tax shield when tax > 0)")

                if cfads_val is None:
                    dscr, dscr_status = None, "missing_cfads"
                elif total_ds is None:
                    dscr, dscr_status = None, "missing_debt_schedule"
                elif total_ds == ZERO:
                    dscr, dscr_status = None, "not_applicable_zero_debt_service"
                else:
                    dscr, dscr_status = cfads_val / total_ds, "computed"

                rows.append(
                    DebtServicingYear(
                        scenario_name=sr.scenario.name,
                        scenario_kind=sr.scenario.kind,
                        end=yr.end,
                        existing_principal=principal,
                        existing_interest=interest,
                        lease_obligations=lease,
                        total_existing_debt_service=existing_ds,
                        proposed_new_debt_service=new_ds,
                        total_debt_service=total_ds,
                        cfads_amount=cfads_val,
                        cfads_is_proxy=cfads_is_proxy,
                        dscr=dscr,
                        dscr_status=dscr_status,
                        notes=tuple(notes),
                    )
                )
    return tuple(rows)


class ConstraintLimit(Contract):
    constraint: str
    scenario: Literal["base", "adverse"]
    threshold: Amount | None
    raw_limit: Amount | None
    limit_amount: Amount | None
    status: Literal["evaluated", "unconstrained", "unavailable"]
    reason: str | None = None
    uses_proxy: bool = False


class BorrowingCapacityInput(Contract):
    min_dscr: Input
    min_interest_coverage: Input
    max_debt_to_ebitda: Input
    min_operating_cash: Input
    proposed_facility: ProposedFacility
    existing_debt: Input | None = None
    existing_principal_service: Input | None = None
    existing_interest_service: Input | None = None
    existing_lease_obligations: Input | None = None
    cfads_amount: Input | None = None
    cfads_is_proxy: bool = True
    ebitda_amount: Input | None = None
    ebitda_is_proxy: bool = True
    ebit_amount: Input | None = None
    projected_closing_cash_before_new_debt: Input | None = None
    financing_requirement: Input | None = None
    # Optional adverse-scenario stress inputs
    adverse_cfads: Input | None = None
    adverse_ebitda: Input | None = None
    adverse_ebit: Input | None = None
    adverse_closing_cash: Input | None = None

    @model_validator(mode="after")
    def check_positive_constraints(self):
        for name in ("min_dscr", "min_interest_coverage", "max_debt_to_ebitda"):
            if getattr(self, name).value <= ZERO:
                raise ValueError(f"{name} must be strictly positive")
        if self.min_operating_cash.value < ZERO:
            raise ValueError("min_operating_cash must be non-negative")
        return self


class BorrowingCapacityResult(Contract):
    status: CapacityStatus
    repayment_convention: RepaymentConvention
    annual_debt_service_factor: Amount
    constraints: tuple[ConstraintLimit, ...]
    binding_constraint: str | None
    max_affordable_borrowing: Amount | None
    financing_requirement: Amount | None
    funding_exceeds_capacity: bool | None
    cash_buffer_headroom: Amount | None
    missing_inputs: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    disclaimer: str = CREDIT_DISCLAIMER


def _eval_constraint_set(
    label: Literal["base", "adverse"],
    inp: BorrowingCapacityInput,
    *,
    cfads: Input | None,
    ebitda: Input | None,
    ebit: Input | None,
    factor: Decimal,
) -> tuple[list[ConstraintLimit], list[str]]:
    limits: list[ConstraintLimit] = []
    missing: list[str] = []
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN

        # 1. Minimum DSCR constraint
        if None in (
            cfads,
            inp.existing_principal_service,
            inp.existing_interest_service,
            inp.existing_lease_obligations,
        ):
            miss = [
                n
                for n, v in (
                    (f"{label}.cfads", cfads),
                    ("existing_principal_service", inp.existing_principal_service),
                    ("existing_interest_service", inp.existing_interest_service),
                    ("existing_lease_obligations", inp.existing_lease_obligations),
                )
                if v is None
            ]
            missing.extend(miss)
            limits.append(
                ConstraintLimit(
                    constraint="min_dscr",
                    scenario=label,
                    threshold=inp.min_dscr.value,
                    raw_limit=None,
                    limit_amount=None,
                    status="unavailable",
                    reason=f"Missing: {', '.join(miss)}",
                    uses_proxy=inp.cfads_is_proxy,
                )
            )
        elif factor == ZERO:
            limits.append(
                ConstraintLimit(
                    constraint="min_dscr",
                    scenario=label,
                    threshold=inp.min_dscr.value,
                    raw_limit=None,
                    limit_amount=None,
                    status="unconstrained",
                    reason="Zero annual debt service factor",
                    uses_proxy=inp.cfads_is_proxy,
                )
            )
        else:
            existing_ds = (
                inp.existing_principal_service.value
                + inp.existing_interest_service.value
                + inp.existing_lease_obligations.value
            )
            raw = ((cfads.value / inp.min_dscr.value) - existing_ds) / factor
            limits.append(
                ConstraintLimit(
                    constraint="min_dscr",
                    scenario=label,
                    threshold=inp.min_dscr.value,
                    raw_limit=raw,
                    limit_amount=max(ZERO, raw),
                    status="evaluated",
                    uses_proxy=inp.cfads_is_proxy,
                )
            )

        # 2. Minimum interest coverage constraint
        rate = inp.proposed_facility.annual_interest_rate.value
        if ebit is None or inp.existing_interest_service is None:
            miss = [
                n
                for n, v in (
                    (f"{label}.ebit", ebit),
                    ("existing_interest_service", inp.existing_interest_service),
                )
                if v is None
            ]
            missing.extend(miss)
            limits.append(
                ConstraintLimit(
                    constraint="min_interest_coverage",
                    scenario=label,
                    threshold=inp.min_interest_coverage.value,
                    raw_limit=None,
                    limit_amount=None,
                    status="unavailable",
                    reason=f"Missing: {', '.join(miss)}",
                )
            )
        elif rate == ZERO:
            limits.append(
                ConstraintLimit(
                    constraint="min_interest_coverage",
                    scenario=label,
                    threshold=inp.min_interest_coverage.value,
                    raw_limit=None,
                    limit_amount=None,
                    status="unconstrained",
                    reason="Proposed interest rate is zero",
                )
            )
        else:
            raw = (
                (ebit.value / inp.min_interest_coverage.value)
                - inp.existing_interest_service.value
            ) / rate
            limits.append(
                ConstraintLimit(
                    constraint="min_interest_coverage",
                    scenario=label,
                    threshold=inp.min_interest_coverage.value,
                    raw_limit=raw,
                    limit_amount=max(ZERO, raw),
                    status="evaluated",
                )
            )

        # 3. Maximum leverage (Debt / EBITDA) constraint
        if ebitda is None or inp.existing_debt is None:
            miss = [
                n
                for n, v in (
                    (f"{label}.ebitda", ebitda),
                    ("existing_debt", inp.existing_debt),
                )
                if v is None
            ]
            missing.extend(miss)
            limits.append(
                ConstraintLimit(
                    constraint="max_debt_to_ebitda",
                    scenario=label,
                    threshold=inp.max_debt_to_ebitda.value,
                    raw_limit=None,
                    limit_amount=None,
                    status="unavailable",
                    reason=f"Missing: {', '.join(miss)}",
                    uses_proxy=inp.ebitda_is_proxy,
                )
            )
        elif ebitda.value <= ZERO:
            limits.append(
                ConstraintLimit(
                    constraint="max_debt_to_ebitda",
                    scenario=label,
                    threshold=inp.max_debt_to_ebitda.value,
                    raw_limit=ZERO,
                    limit_amount=ZERO,
                    status="evaluated",
                    reason="Non-positive EBITDA supports zero leverage-based borrowing",
                    uses_proxy=inp.ebitda_is_proxy,
                )
            )
        else:
            raw = inp.max_debt_to_ebitda.value * ebitda.value - inp.existing_debt.value
            limits.append(
                ConstraintLimit(
                    constraint="max_debt_to_ebitda",
                    scenario=label,
                    threshold=inp.max_debt_to_ebitda.value,
                    raw_limit=raw,
                    limit_amount=max(ZERO, raw),
                    status="evaluated",
                    uses_proxy=inp.ebitda_is_proxy,
                )
            )
    return limits, missing


def assess_borrowing_capacity(inp: BorrowingCapacityInput) -> BorrowingCapacityResult:
    """Compute constraint-specific sustainable borrowing limits and identify the binding constraint."""
    factor = inp.proposed_facility.annual_debt_service_factor()
    flags: list[str] = []
    if inp.proposed_facility.repayment_convention == "interest_only_bullet":
        flags.append("bullet_maturity_principal_due")
        flags.append("bullet_refinancing_risk_excluded")
    if inp.cfads_is_proxy:
        flags.append("cfads_proxy_used")
    if inp.ebitda_is_proxy:
        flags.append("ebitda_proxy_used")

    constraints, missing = _eval_constraint_set(
        "base",
        inp,
        cfads=inp.cfads_amount,
        ebitda=inp.ebitda_amount,
        ebit=inp.ebit_amount,
        factor=factor,
    )
    has_adverse = any(
        x is not None
        for x in (inp.adverse_cfads, inp.adverse_ebitda, inp.adverse_ebit)
    )
    if has_adverse:
        adv_limits, adv_miss = _eval_constraint_set(
            "adverse",
            inp,
            cfads=inp.adverse_cfads,
            ebitda=inp.adverse_ebitda,
            ebit=inp.adverse_ebit,
            factor=factor,
        )
        constraints.extend(adv_limits)
        missing.extend(adv_miss)

    cash_headroom: Decimal | None = None
    ref_cash = inp.adverse_closing_cash or inp.projected_closing_cash_before_new_debt
    if ref_cash is not None:
        cash_headroom = ref_cash.value - inp.min_operating_cash.value
        if cash_headroom < ZERO:
            flags.append("closing_cash_below_minimum_floor")
    else:
        missing.append("projected_closing_cash_before_new_debt")

    evaluated = [c for c in constraints if c.status == "evaluated" and c.limit_amount is not None]
    any_unavailable = any(c.status == "unavailable" for c in constraints)

    binding_name: str | None = None
    max_borrow: Decimal | None = None
    if evaluated:
        winner = min(evaluated, key=lambda c: c.limit_amount)
        binding_name = f"{winner.scenario}:{winner.constraint}"
        if not any_unavailable:
            max_borrow = winner.limit_amount

    status: CapacityStatus
    if not evaluated:
        status = "unavailable"
    elif any_unavailable:
        status = "conditional_incomplete"
        flags.append("material_constraint_unavailable")
    elif inp.cfads_is_proxy or inp.ebitda_is_proxy:
        status = "provisional"
    else:
        status = "computed"

    fin_req = inp.financing_requirement.value if inp.financing_requirement else None
    exceeds: bool | None = None
    if fin_req is not None and max_borrow is not None:
        exceeds = fin_req > max_borrow
        if exceeds:
            flags.append("financing_requirement_exceeds_borrowing_capacity")

    return BorrowingCapacityResult(
        status=status,
        repayment_convention=inp.proposed_facility.repayment_convention,
        annual_debt_service_factor=factor,
        constraints=tuple(constraints),
        binding_constraint=binding_name,
        max_affordable_borrowing=max_borrow,
        financing_requirement=fin_req,
        funding_exceeds_capacity=exceeds,
        cash_buffer_headroom=cash_headroom,
        missing_inputs=tuple(dict.fromkeys(missing)),
        flags=tuple(dict.fromkeys(flags)),
    )


class CreditReadiness(Contract):
    missing_historical_inputs: tuple[str, ...] = ()
    missing_forecast_inputs: tuple[str, ...] = ()
    missing_debt_schedule: tuple[str, ...] = ()
    missing_lending_assumptions: tuple[str, ...] = ()
    incompatible_basis_issues: tuple[str, ...] = ()
    provisional_inputs: tuple[str, ...] = ()
    unsupported_constraints: tuple[str, ...] = ()


class CreditAssessment(Contract):
    basis: Basis
    period_end: date
    threshold_version: str
    dimensions: tuple[DimensionAssessment, ...]
    data_quality: DataQualityAssessment
    aggregate_status: AggregateStatus
    aggregate_score: Amount | None
    illustrative_tier: str | None
    is_calibrated_rating: Literal[False] = False
    is_pd_estimate: Literal[False] = False
    financial_risk_warning_count: int
    debt_servicing: tuple[DebtServicingYear, ...] = ()
    borrowing_capacity: BorrowingCapacityResult | None = None
    readiness: CreditReadiness
    disclaimer: str = CREDIT_DISCLAIMER


def _tier_label(score: Decimal, cutoffs: Mapping[str, Decimal]) -> str:
    if score >= cutoffs["strong_profile"]:
        return "strong_profile"
    if score >= cutoffs["satisfactory_profile"]:
        return "satisfactory_profile"
    if score >= cutoffs["watch_profile"]:
        return "watch_profile"
    if score >= cutoffs["elevated_risk_profile"]:
        return "elevated_risk_profile"
    return "stressed_profile"


def assess_creditworthiness(
    *,
    basis: Basis,
    period_end: date,
    ratios: Sequence[RatioResult] = (),
    working_capital: Sequence[WorkingCapitalResult] = (),
    trends: TrendReport | None = None,
    warnings: Sequence[WarningSignal] = (),
    scenario_results: Sequence[ScenarioResult] = (),
    debt_schedule: ExistingDebtSchedule | None = None,
    borrowing_input: BorrowingCapacityInput | None = None,
    direct_metrics: Mapping[str, tuple[Decimal | None, bool, str]] | None = None,
    thresholds: CreditThresholds | None = None,
    lease_accounting_provisional: bool = False,
) -> CreditAssessment:
    """Assess borrower creditworthiness across 8 financial dimensions + separate data quality."""
    cfg = thresholds or load_credit_thresholds()
    basis_issues: list[str] = []
    provisional_items: list[str] = []
    missing_hist: list[str] = []
    missing_fc: list[str] = []

    ratio_map: dict[str, RatioResult] = {}
    for r in ratios:
        if r.basis != basis:
            basis_issues.append(f"Ratio {r.metric_code} basis mismatch ({r.basis.company}/{r.basis.scope}/{r.basis.currency}/{r.basis.standard})")
            continue
        if r.end == period_end:
            ratio_map[r.metric_code] = r

    wc_map: dict[str, WorkingCapitalResult] = {}
    for w in working_capital:
        if w.basis != basis:
            basis_issues.append(f"WC {w.metric_code} basis mismatch")
            continue
        if w.end == period_end:
            wc_map[w.metric_code] = w

    direct = direct_metrics or {}
    ds_rows = assess_debt_servicing(
        scenario_results,
        debt_schedule,
        proposed_amount=None,
        proposed_facility=borrowing_input.proposed_facility if borrowing_input else None,
    )
    cap_res = (
        assess_borrowing_capacity(borrowing_input)
        if borrowing_input is not None
        else None
    )

    def lookup(code: str) -> MetricEvidence:
        if code in direct:
            val, is_px, note = direct[code]
            if val is None:
                return MetricEvidence(metric_code=code, value=None, status="missing", is_proxy=is_px, source_note=note)
            sc = _score_metric(val, cfg.metric_bands[code]) if code in cfg.metric_bands else None
            return MetricEvidence(
                metric_code=code, value=val, score=sc, status="assessed",
                is_proxy=is_px, data_quality="provisional" if is_px else "validated",
                source_note=note,
            )
        if code == "dscr":
            d_row = next((d for d in ds_rows if d.dscr_status == "computed" and d.dscr is not None), None)
            if d_row is None:
                return MetricEvidence(metric_code="dscr", value=None, status="missing", source_note="No computed DSCR available")
            sc = _score_metric(d_row.dscr, cfg.metric_bands["dscr"])
            return MetricEvidence(
                metric_code="dscr", value=d_row.dscr, score=sc, status="assessed",
                is_proxy=d_row.cfads_is_proxy,
                data_quality="provisional" if d_row.cfads_is_proxy else "validated",
                source_note=f"Scenario {d_row.scenario_name} ({d_row.end})",
            )
        src = ratio_map.get(code) or wc_map.get(code)
        if src is None or src.status != "COMPUTED" or src.value is None:
            return MetricEvidence(
                metric_code=code, value=None, status="missing",
                source_note=f"Unavailable ({src.status if src else 'not_provided'})",
            )
        if src.data_quality == "provisional":
            provisional_items.append(code)
        sc = _score_metric(src.value, cfg.metric_bands[code]) if code in cfg.metric_bands else None
        return MetricEvidence(
            metric_code=code, value=src.value, score=sc, status="assessed",
            is_proxy=src.is_proxy, data_quality=src.data_quality,
            source_note=src.formula_version,
            observation_ids=tuple(src.input_observation_ids),
        )

    def build_dim(name: str, codes: tuple[str, ...]) -> DimensionAssessment:
        evs = tuple(lookup(c) for c in codes)
        scored = [e for e in evs if e.score is not None]
        miss = tuple(e.metric_code for e in evs if e.status != "assessed")
        missing_hist.extend(miss)
        triggers = tuple(
            f"{e.metric_code}={e.value} (score {e.score}/5)"
            for e in scored
            if e.score is not None and e.score <= 2
        )
        if not scored:
            st: DimensionStatus = "insufficient_data"
            score = None
            expl = f"All {len(codes)} metrics unavailable."
        else:
            with localcontext() as ctx:
                ctx.prec = 60
                score = sum((Decimal(e.score) for e in scored if e.score is not None), ZERO) / Decimal(len(scored))
            st = "assessed" if not miss else "partial"
            expl = f"Scored {len(scored)}/{len(codes)} metrics (avg {score:.2f}/5)."
        return DimensionAssessment(
            dimension=name,
            weight=cfg.dimension_weights[name],
            status=st,
            score=score,
            metrics=evs,
            missing_inputs=miss,
            triggered_thresholds=triggers,
            explanation=expl,
        )

    dimensions: list[DimensionAssessment] = [
        build_dim("liquidity", ("current_ratio", "quick_ratio")),
        build_dim("leverage", ("debt_to_equity_incl_leases", "debt_to_ebitda_proxy", "net_debt_to_ebitda_proxy")),
        build_dim("profitability", ("net_profit_margin", "ebit_proxy_margin")),
        build_dim("cash_generation", ("cfo_to_pat", "cfo_to_debt")),
        build_dim("debt_servicing", ("interest_coverage_proxy", "dscr")),
    ]

    # Historical stability from Stage 3E trends (if supplied)
    if trends is not None and trends.cagrs:
        pos_cagrs = [c for c in trends.cagrs if c.basis == basis and c.metric_code == "revenue_operations" and c.status == "COMPUTED" and c.value is not None]
        if pos_cagrs:
            g = pos_cagrs[0].value
            sc = Decimal(5) if g >= Decimal("0.08") else Decimal(4) if g >= Decimal("0.04") else Decimal(3) if g >= ZERO else Decimal(2) if g >= Decimal("-0.05") else Decimal(1)
            dimensions.append(DimensionAssessment(
                dimension="historical_stability", weight=cfg.dimension_weights["historical_stability"],
                status="assessed", score=sc,
                explanation=f"Revenue CAGR {g:.4f} (score {sc}/5).",
            ))
        else:
            dimensions.append(DimensionAssessment(
                dimension="historical_stability", weight=cfg.dimension_weights["historical_stability"],
                status="insufficient_data", score=None,
                missing_inputs=("revenue_operations_cagr",),
                explanation="No eligible revenue CAGR on matching basis.",
            ))
    else:
        dimensions.append(DimensionAssessment(
            dimension="historical_stability", weight=cfg.dimension_weights["historical_stability"],
            status="insufficient_data", score=None,
            missing_inputs=("trends",),
            explanation="Historical trend report not provided.",
        ))

    # Forecast resilience across available scenarios
    if scenario_results:
        incomplete_scens = [s.scenario.name for s in scenario_results if not s.readiness.complete]
        if incomplete_scens:
            missing_fc.extend(incomplete_scens)
            dimensions.append(DimensionAssessment(
                dimension="forecast_resilience", weight=cfg.dimension_weights["forecast_resilience"],
                status="insufficient_data", score=None,
                missing_inputs=tuple(incomplete_scens),
                explanation="One or more scenarios have incomplete forecasts.",
            ))
        else:
            shortfalls = [s.funding.peak_requirement for s in scenario_results if s.funding.peak_requirement is not None]
            has_gap = any(v > ZERO for v in shortfalls)
            adverse_gap = any(s.funding.peak_requirement and s.funding.peak_requirement > ZERO for s in scenario_results if s.scenario.kind == "pessimistic")
            sc = Decimal(2) if adverse_gap else (Decimal(3) if has_gap else Decimal(5))
            dimensions.append(DimensionAssessment(
                dimension="forecast_resilience", weight=cfg.dimension_weights["forecast_resilience"],
                status="assessed", score=sc,
                triggered_thresholds=("adverse_scenario_funding_gap",) if adverse_gap else (),
                explanation=f"Evaluated {len(scenario_results)} complete scenario(s); peak shortfall {'present' if has_gap else 'none'}.",
            ))
    else:
        missing_fc.append("scenario_results")
        dimensions.append(DimensionAssessment(
            dimension="forecast_resilience", weight=cfg.dimension_weights["forecast_resilience"],
            status="insufficient_data", score=None,
            missing_inputs=("scenario_results",),
            explanation="No forecast scenarios provided.",
        ))

    # Separate Stage 3F financial_risk vs data_quality warnings!
    fin_warns = [w for w in warnings if w.signal_kind == "financial_risk" and w.status == "TRIGGERED"]
    dq_warns = [w for w in warnings if w.signal_kind == "data_quality" and w.status == "TRIGGERED"]
    high_or_crit = sum(1 for w in fin_warns if w.severity in ("high", "critical"))
    mod = sum(1 for w in fin_warns if w.severity == "moderate")
    if warnings:
        rw_score = Decimal(1) if high_or_crit >= 2 else Decimal(2) if high_or_crit == 1 else Decimal(3) if mod >= 2 else Decimal(4) if fin_warns else Decimal(5)
        dimensions.append(DimensionAssessment(
            dimension="risk_warnings", weight=cfg.dimension_weights["risk_warnings"],
            status="assessed", score=rw_score,
            triggered_thresholds=tuple(f"{w.rule_id}:{w.severity}" for w in fin_warns),
            explanation=f"{len(fin_warns)} triggered financial-risk warning(s) (data-quality warnings kept separate).",
        ))
    else:
        dimensions.append(DimensionAssessment(
            dimension="risk_warnings", weight=cfg.dimension_weights["risk_warnings"],
            status="insufficient_data", score=None,
            missing_inputs=("warning_signals",),
            explanation="Warning engine outputs not provided.",
        ))

    # Material coverage & aggregate scoring gate
    assessed_dims = [d for d in dimensions if d.score is not None]
    with localcontext() as ctx:
        ctx.prec = 60
        coverage = sum((d.weight for d in assessed_dims), ZERO)
    required_missing = [
        req
        for req in cfg.required_dimensions
        if not any(d.dimension == req and d.score is not None for d in assessed_dims)
    ]

    if basis_issues or coverage < cfg.material_coverage_min or required_missing:
        agg_status: AggregateStatus = "incomplete"
        agg_score: Decimal | None = None
        tier: str | None = None
    else:
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.rounding = ROUND_HALF_EVEN
            agg_score = sum((d.weight * d.score for d in assessed_dims if d.score is not None), ZERO) / coverage
        tier = _tier_label(agg_score, cfg.review_tier_cutoffs)
        agg_status = (
            "provisional"
            if (basis.standard is None or provisional_items or lease_accounting_provisional or coverage < ONE)
            else "complete"
        )

    # Separate Data Quality Assessment (never blended into financial score)
    dq_issues: list[str] = []
    if basis.standard is None:
        dq_issues.append("accounting_standard_unconfirmed")
    if lease_accounting_provisional:
        dq_issues.append("provisional_lease_accounting_simplification")
    if dq_warns:
        dq_issues.append(f"{len(dq_warns)}_data_quality_warnings_triggered")
    if required_missing:
        dq_issues.append(f"missing_required_dimensions:{','.join(required_missing)}")
    dq_status: Literal["adequate", "provisional", "deficient"] = (
        "deficient"
        if (required_missing or basis_issues or len(dq_warns) >= 3)
        else ("provisional" if dq_issues or provisional_items else "adequate")
    )

    missing_ds = tuple(
        dict.fromkeys(
            [
                n
                for d in ds_rows
                for n in d.notes
                if "missing" in n.lower()
            ]
        )
    )
    unsupported = tuple(
        c.constraint
        for c in (cap_res.constraints if cap_res else ())
        if c.status == "unavailable"
    )
    lending_miss = () if borrowing_input is not None else ("borrowing_capacity_inputs",)

    return CreditAssessment(
        basis=basis,
        period_end=period_end,
        threshold_version=cfg.version,
        dimensions=tuple(dimensions),
        data_quality=DataQualityAssessment(
            status=dq_status,
            data_quality_warning_count=len(dq_warns),
            provisional_item_count=len(set(provisional_items)),
            missing_metric_count=len(set(missing_hist)),
            standard_unconfirmed=basis.standard is None,
            lease_accounting_provisional=lease_accounting_provisional,
            issues=tuple(dq_issues),
        ),
        aggregate_status=agg_status,
        aggregate_score=agg_score,
        illustrative_tier=tier,
        financial_risk_warning_count=len(fin_warns),
        debt_servicing=ds_rows,
        borrowing_capacity=cap_res,
        readiness=CreditReadiness(
            missing_historical_inputs=tuple(dict.fromkeys(missing_hist)),
            missing_forecast_inputs=tuple(dict.fromkeys(missing_fc)),
            missing_debt_schedule=missing_ds,
            missing_lending_assumptions=lending_miss,
            incompatible_basis_issues=tuple(basis_issues),
            provisional_inputs=tuple(dict.fromkeys(provisional_items)),
            unsupported_constraints=unsupported,
        ),
    )
