"""Deterministic scenario stress over the existing portfolio and borrower engines."""

from collections.abc import Callable
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction as Rational
from itertools import product
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from backend.app.analysis.credit import ExistingDebtSchedule
from backend.app.analysis.credit_risk import compute_collateral_recovery
from backend.app.analysis.forecast import (
    ONE,
    ZERO,
    Amount,
    Forecast,
    HistoricalInputs,
    Input,
    forecast,
    valid_assumption,
)
from backend.app.analysis.forecast_scenarios import funding_requirements
from backend.app.analysis.loan_structuring import (
    build_amortization_schedule,
    debt_service_ratios,
)
from backend.app.analysis.portfolio_risk import (
    Facility,
    FacilityRisk,
    Fraction,
    LossCoverage,
    MonetaryBasis,
    Nonnegative,
    PolicyResult,
    PortfolioRequest,
    PortfolioResult,
    PortfolioSlice,
    SliceKind,
    Status,
    _exposure,
    _loss_coverage,
    analyze_portfolio,
)
from backend.app.schemas.catalog import Contract, Text

Parameter = Literal[
    "revenue_growth",
    "operating_margin_before_depreciation",
    "receivable_days",
    "inventory_days",
    "payable_days",
    "borrower_interest_rate",
    "facility_coupon",
    "funding_cost_rate",
    "collateral_value",
    "recovery_costs",
    "pd",
    "lgd",
    "undrawn_utilization",
    "economic_capital_ratio",
]
Operation = Literal["absolute", "percentage_points", "relative"]
ScenarioKind = Literal[
    "baseline",
    "moderate_recession",
    "severe_recession",
    "interest_rates",
    "sector_downturn",
    "collateral_depreciation",
    "liquidity_utilization",
    "combined_adverse",
    "custom",
]
Scope = Literal["portfolio", "sector", "borrower"]
RankMetric = Literal["expected_loss", "loss_to_ead", "raroc"]
FORECAST_PARAMETERS = {
    "revenue_growth": "revenue_growth",
    "operating_margin_before_depreciation": "operating_margin_before_depreciation",
    "receivable_days": "receivable_days",
    "inventory_days": "inventory_days",
    "payable_days": "payable_days",
    "borrower_interest_rate": "interest_rate",
}
LEVELS = {
    "receivable_days",
    "inventory_days",
    "payable_days",
    "collateral_value",
    "recovery_costs",
}
MAX_SWEEP_CELLS = 100


class Shock(Contract):
    parameter: Parameter
    operation: Operation
    change: Amount

    @model_validator(mode="after")
    def compatible_unit(self):
        if not self.change.is_finite():
            raise ValueError("Shock must be finite")
        if self.operation == "relative" and self.change < -ONE:
            raise ValueError("Relative shocks must be at least -100%")
        if self.parameter == "undrawn_utilization":
            if self.operation != "percentage_points" or not ZERO <= self.change <= ONE:
                raise ValueError(
                    "Utilization is an incremental share of undrawn, from zero to one"
                )
        elif self.operation != "relative" and (self.parameter in LEVELS) != (
            self.operation == "absolute"
        ):
            raise ValueError(
                "Use absolute changes for amounts or days, percentage points for rates"
            )
        return self

    def apply(self, value: Decimal) -> Decimal:
        return (
            value * (ONE + self.change)
            if self.operation == "relative"
            else value + self.change
        )


class StressScenario(Contract):
    name: Text
    kind: ScenarioKind = "custom"
    methodology: Text
    portfolio: tuple[Shock, ...] = ()
    sectors: dict[Text, tuple[Shock, ...]] = Field(default_factory=dict)
    borrowers: dict[Text, tuple[Shock, ...]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def unique_parameters(self):
        for shocks in (
            self.portfolio,
            *self.sectors.values(),
            *self.borrowers.values(),
        ):
            if len({shock.parameter for shock in shocks}) != len(shocks):
                raise ValueError("A scope can specify each shock parameter only once")
        if self.kind == "baseline" and (
            self.portfolio or self.sectors or self.borrowers
        ):
            raise ValueError("Baseline must be unshocked")
        return self


def illustrative_scenarios(sector: str) -> tuple[StressScenario, ...]:
    """Named, editable starting assumptions with no empirical calibration."""

    def point(parameter, value):
        return Shock(parameter=parameter, operation="percentage_points", change=value)

    weak = (
        point("revenue_growth", "-.05"),
        point("operating_margin_before_depreciation", "-.03"),
        point("pd", ".01"),
        point("lgd", ".05"),
    )
    severe = (
        point("revenue_growth", "-.12"),
        point("operating_margin_before_depreciation", "-.08"),
        Shock(parameter="receivable_days", operation="absolute", change=20),
        point("pd", ".025"),
        point("lgd", ".15"),
    )
    rates = (
        point("borrower_interest_rate", ".02"),
        point("facility_coupon", ".02"),
        point("funding_cost_rate", ".02"),
    )
    collateral = (
        Shock(parameter="collateral_value", operation="relative", change="-.25"),
    )
    liquidity = (point("undrawn_utilization", ".5"),)
    return tuple(
        StressScenario(
            name=name,
            kind=kind,
            methodology="Illustrative editable assumptions. No economic or regulatory calibration.",
            portfolio=shocks,
            sectors=overrides,
        )
        for name, kind, shocks, overrides in (
            ("Baseline", "baseline", (), {}),
            ("Moderate recession", "moderate_recession", weak, {}),
            ("Severe recession", "severe_recession", severe, {}),
            ("Interest rate shock", "interest_rates", rates, {}),
            (f"{sector} downturn", "sector_downturn", (), {sector: weak}),
            ("Collateral depreciation", "collateral_depreciation", collateral, {}),
            ("Liquidity and utilization", "liquidity_utilization", liquidity, {}),
            (
                "Combined adverse",
                "combined_adverse",
                (*severe, *rates, *collateral, *liquidity),
                {},
            ),
        )
    )


class Repricing(Contract):
    mechanism: Literal["floating", "contractual_reset"]
    effective_date: date
    pass_through: Fraction
    provenance: Text


class Utilization(Contract):
    # The modeled draw stays within the facility and shares its contractual maturity.
    baseline_undrawn_ccf: Fraction
    remaining_undrawn_ccf: Fraction
    provenance: Text


class StressTerms(Contract):
    coupon_type: Literal["fixed", "floating"] | None = None
    repricing: Repricing | None = None
    utilization: Utilization | None = None
    capital_treatment: Literal["hold_ratio", "hold_ratio_and_snapshot"] | None = None
    pricing_lgd_basis: Literal["manual_curve", "collateral"] | None = None
    manual_lgd_independent_of_missing_collateral: bool = False
    provenance: Text

    @model_validator(mode="after")
    def compatible_coupon(self):
        if (
            self.coupon_type
            and self.repricing
            and (
                (self.coupon_type == "floating")
                != (self.repricing.mechanism == "floating")
            )
        ):
            raise ValueError(
                "Coupon type conflicts with the documented reset mechanism"
            )
        return self


class Covenants(Contract):
    min_dscr: Nonnegative | None = None
    min_interest_coverage: Nonnegative | None = None
    max_leverage: Nonnegative | None = None
    min_cash: Nonnegative | None = None


class BorrowerForecastInput(Contract):
    history: HistoricalInputs
    annual: tuple[dict[str, Input], ...] = Field(min_length=3, max_length=5)
    opening_overrides: dict[str, Input] = Field(default_factory=dict)
    use_suggestions: bool = False
    monetary_quantum: Nonnegative = Decimal(".01")
    existing_debt: ExistingDebtSchedule | None = None
    minimum_cash: tuple[Nonnegative, ...] | None = None
    borrower_rate_pass_through: Fraction | None = None
    covenants: Covenants = Field(default_factory=Covenants)
    source_ref: Text

    @model_validator(mode="after")
    def cash_floor_years(self):
        if self.minimum_cash is not None and len(self.minimum_cash) != len(self.annual):
            raise ValueError("Supply one minimum cash floor per forecast year")
        return self


class StressOptions(Contract):
    facility_terms: dict[Text, StressTerms] = Field(default_factory=dict)
    borrower_forecasts: dict[Text, BorrowerForecastInput] = Field(default_factory=dict)


class StressRequest(StressOptions):
    portfolio: PortfolioRequest

    @model_validator(mode="after")
    def matching_sources(self):
        if set(self.facility_terms) - {
            item.facility_id for item in self.portfolio.facilities
        }:
            raise ValueError("Stress terms must reference a portfolio facility")
        if set(self.borrower_forecasts) - {
            item.borrower_id for item in self.portfolio.facilities
        }:
            raise ValueError("Forecasts must reference a portfolio borrower")
        return self


class AppliedShock(Contract):
    scope: Scope
    selector: str | None = None
    shock: Shock


class FacilityStress(Contract):
    facility_id: str
    assessment_ref: str | None
    advisory_ref: str | None
    contract_ref: str | None
    source: str
    stress_terms: StressTerms | None
    resolved_shocks: tuple[AppliedShock, ...]
    modeled_draw: Amount | None
    baseline_ead: Amount | None
    stressed_ead: Amount | None
    baseline_coupon: Amount | None
    stressed_coupon: Amount | None
    issues: tuple[str, ...]
    treatments: tuple[str, ...]


class Change(Contract):
    baseline: Amount | None
    stressed: Amount | None
    absolute: Amount | None
    relative: Amount | None


class CovenantCheck(Contract):
    metric: str
    threshold: Amount
    actual: Amount | None
    headroom: Amount | None
    status: Status


class BorrowerYear(Contract):
    end: date
    revenue: Amount | None
    operating_profit: Amount | None
    operating_cash: Amount | None
    closing_cash: Amount | None
    cfads_proxy: Amount | None
    dscr: Amount | None
    interest_coverage: Amount | None
    leverage: Amount | None
    cash_shortfall: Amount | None
    covenants: tuple[CovenantCheck, ...]


class BorrowerStress(Contract):
    borrower_id: str
    source_ref: str | None
    methodology: Literal["forecast_backed", "direct_credit_only"]
    forecast: Forecast | None
    years: tuple[BorrowerYear, ...] = ()
    issues: tuple[str, ...] = ()
    resolved_shocks: tuple[AppliedShock, ...] = ()


class PolicyTransition(Contract):
    baseline: PolicyResult
    stressed: PolicyResult
    outcome: Literal[
        "newly_breached", "worsened", "resolved", "incomplete", "unchanged"
    ]


class CovenantTransition(Contract):
    baseline: CovenantCheck
    stressed: CovenantCheck
    outcome: Literal[
        "newly_breached", "worsened", "resolved", "incomplete", "unchanged"
    ]


class BorrowerComparison(Contract):
    borrower_id: str
    end: date
    metrics: dict[str, Change]
    covenants: tuple[CovenantTransition, ...]


class LossContribution(Contract):
    category: str | None
    facility_ids: tuple[str, ...]
    baseline: LossCoverage
    stressed: LossCoverage
    complete_loss: Change
    comparable_known_loss: Change


class SliceKey(Contract):
    basis: MonetaryBasis
    kind: SliceKind
    converted: bool


class SliceComparison(Contract):
    key: SliceKey
    metrics: dict[str, Change]
    losses: dict[str, tuple[LossContribution, ...]]
    material_facility_losses: tuple[str, ...]
    policies: tuple[PolicyTransition, ...]


class ScenarioResult(Contract):
    scenario: StressScenario
    status: Literal["complete", "incomplete", "invalid"]
    portfolio: PortfolioResult | None
    facilities: tuple[FacilityStress, ...] = ()
    borrowers: tuple[BorrowerStress, ...] = ()
    comparisons: tuple[SliceComparison, ...] = ()
    borrower_comparisons: tuple[BorrowerComparison, ...] = ()
    issues: tuple[str, ...] = ()


class ScenarioRank(Contract):
    key: SliceKey
    metric: RankMetric
    ranked_best_first: tuple[tuple[str, Amount], ...]
    worst: str | None
    unavailable: tuple[str, ...]


class StressComparison(Contract):
    baseline: ScenarioResult
    scenarios: tuple[ScenarioResult, ...]
    rankings: tuple[ScenarioRank, ...]


class InvalidShock(ValueError):
    """The requested shock cannot produce a financially valid scenario."""


def _resolved(scenario, borrower, sector):
    selected = {}
    for scope, selector, shocks in (
        ("portfolio", None, scenario.portfolio),
        ("sector", sector, scenario.sectors.get(sector, ())),
        ("borrower", borrower, scenario.borrowers.get(borrower, ())),
    ):
        selected.update(
            {
                item.parameter: AppliedShock(scope=scope, selector=selector, shock=item)
                for item in shocks
            }
        )
    return selected


def _value(shock: Shock, value: Decimal, low: Decimal, high: Decimal | None = None):
    result = shock.apply(value)
    if result < low or (high is not None and result > high):
        raise InvalidShock(f"{shock.parameter}: {result} outside allowed domain")
    return result


def _input(value, methodology):
    return Input(
        value=value, source="manual", status="user_supplied", methodology=methodology
    )


def _known(item: Input | None) -> bool:
    return item is not None and item.status != "provisional"


def _shock_input(shock, item, method, issues, low=ZERO, high=None):
    if not _known(item):
        issues.append(f"{shock.parameter}: missing or provisional baseline")
        return None
    return _input(
        _value(shock, item.value, low, high),
        f"{method} · baseline method: {item.methodology}",
    )


def _missing_collateral(facility, shocks, terms):
    return (
        facility.security != "unsecured"
        and facility.collateral is None
        and bool({"collateral_value", "recovery_costs"} & shocks.keys())
        and not (terms and terms.manual_lgd_independent_of_missing_collateral)
    )


def _risk(facility, shocks, terms, method, issues, treatments, drew):
    risk = facility.risk
    collateral = facility.collateral
    if collateral:
        changes = {}
        for parameter, field in (
            ("collateral_value", "market_value"),
            ("recovery_costs", "recovery_costs"),
        ):
            if parameter in shocks:
                changes[field] = _shock_input(
                    shocks[parameter], getattr(collateral, field), method, issues
                )
        if any(value is None for value in changes.values()):
            collateral = None
        elif changes:
            collateral = collateral.model_copy(update=changes)
        if "lgd" in shocks:
            treatments.append(
                "Direct LGD shock applies only to manual LGD; collateral recovery is the sole LGD method"
            )
    elif _missing_collateral(facility, shocks, terms):
        issues.append("Collateral shock: collateral evidence unavailable")
    if risk:
        changes = {}
        for parameter in ("pd", "lgd"):
            if parameter not in shocks or (parameter == "lgd" and facility.collateral):
                continue
            curve = getattr(risk, parameter)
            if not curve:
                issues.append(f"{parameter}: risk curve unavailable")
            values = tuple(
                _shock_input(shocks[parameter], value, method, issues, high=ONE)
                for value in curve
            )
            changes[parameter] = (
                values if all(value is not None for value in values) else ()
            )
        if drew and risk.horizon.years > 1:
            changes["future_ead"] = ()
            issues.append("Future EAD after utilization is unavailable")
        if _missing_collateral(facility, shocks, terms):
            changes["lgd"] = ()
        try:
            risk = FacilityRisk.model_validate(dict(risk) | changes)
        except ValidationError as exc:
            raise InvalidShock(
                "Stressed PD/LGD curve violates its declared convention"
            ) from exc
    elif "pd" in shocks or ("lgd" in shocks and not facility.collateral):
        issues.append("Facility credit inputs unavailable")
    return risk, collateral


def _draw(facility, shock, terms, issues):
    if shock is None or shock.change == ZERO or facility.undrawn == ZERO:
        return ZERO, facility.ead
    rule = terms.utilization if terms else None
    if rule is None or facility.maturity is None:
        issues.append(
            "Commitment draw requires a documented EAD rule and facility maturity"
        )
        return None, None
    implied = facility.outstanding + facility.undrawn * rule.baseline_undrawn_ccf
    if facility.ead != implied:
        issues.append("Supplied EAD does not reconcile to the documented starting CCF")
        return None, None
    draw = facility.undrawn * shock.change
    ead = (
        facility.outstanding
        + draw
        + (facility.undrawn - draw) * rule.remaining_undrawn_ccf
    )
    return draw, ead


def _coupon(facility, shock, terms, as_of, issues, treatments):
    schedule = facility.schedule
    coupon = schedule.terms.annual_interest_rate if schedule else facility.annual_rate
    if shock is None or shock.change == ZERO:
        return coupon, coupon, schedule
    rule = terms.repricing if terms else None
    if rule is None:
        if terms and terms.coupon_type == "floating":
            issues.append("Floating coupon requires contractual repricing assumptions")
            return coupon, None, None
        treatments.append(
            "Existing coupon retained; no documented contractual repricing"
        )
        return coupon, coupon, schedule
    if (
        rule.effective_date != as_of
        or not schedule
        or schedule.terms.origination_date != as_of
    ):
        issues.append(
            "Contractual repricing requires a supported schedule starting at the valuation date"
        )
        return coupon, None, None
    if schedule.rows != build_amortization_schedule(schedule.terms).rows:
        issues.append(
            "Custom repayment schedules cannot be rebuilt from portfolio terms"
        )
        return coupon, None, None
    changed = shock.apply(coupon)
    revised = coupon + (changed - coupon) * rule.pass_through
    if revised < ZERO:
        raise InvalidShock("Repriced contractual coupon cannot be negative")
    treatments.append(
        f"Documented {rule.mechanism} reset at valuation; shocked coupon held constant for pricing"
    )
    return (
        coupon,
        revised,
        build_amortization_schedule(
            schedule.terms.model_copy(update={"annual_interest_rate": revised})
        ),
    )


def _economics(
    facility, schedule, collateral, shocks, terms, method, issues, treatments
):
    economics = facility.economics
    if economics is None:
        if "funding_cost_rate" in shocks or "economic_capital_ratio" in shocks:
            issues.append("Bank pricing assumptions unavailable")
        return None
    if schedule is None or _missing_collateral(facility, shocks, terms):
        return None
    updates = {}
    if shock := shocks.get("funding_cost_rate"):
        updates["cost_of_funds_rate"] = _shock_input(
            shock, economics.cost_of_funds_rate, method, issues
        )
        if updates["cost_of_funds_rate"] is None:
            return None
    if shock := shocks.get("pd"):
        updates["pd_values"] = tuple(
            _value(shock, item, ZERO, ONE) for item in economics.pd_values
        )
    collateral_shock = (
        bool({"collateral_value", "recovery_costs"} & shocks.keys())
        and facility.collateral is not None
    )
    lgd_basis = terms.pricing_lgd_basis if terms else None
    if collateral_shock and lgd_basis is None:
        issues.append("Pricing LGD lineage unavailable for collateral transmission")
        return None
    if lgd_basis == "collateral" and (collateral_shock or "facility_coupon" in shocks):
        if collateral is None or not all(
            _known(value) for _, value in collateral if isinstance(value, Input)
        ):
            issues.append("Collateral recovery evidence unavailable for pricing LGD")
            return None
        updates["lgd_values"] = tuple(
            compute_collateral_recovery(year.opening_principal, collateral).implied_lgd
            or ZERO
            for year in schedule.annual_summary
        )
    if "lgd" in shocks and (
        lgd_basis == "manual_curve"
        or facility.collateral is None
        and lgd_basis != "collateral"
    ):
        updates["lgd_values"] = tuple(
            _value(shocks["lgd"], item, ZERO, ONE) for item in economics.lgd_values
        )
    if shock := shocks.get("economic_capital_ratio"):
        updates["economic_capital_ratio"] = _shock_input(
            shock, economics.economic_capital_ratio, method, issues, high=ONE
        )
    elif terms and terms.capital_treatment:
        if economics.economic_capital_ratio is not None:
            treatments.append(
                "Analyst explicitly retained the modeled economic capital ratio"
            )
    elif economics.economic_capital_ratio is not None:
        updates["economic_capital_ratio"] = None
        issues.append("Stressed economic capital ratio not specified")
    return economics.model_copy(update=updates)


def _stress_facility(facility, request, scenario, as_of, *, baseline=False):
    source = request.facility_terms.get(facility.facility_id)
    resolved = _resolved(scenario, facility.borrower_id, facility.sector)
    shocks = {
        key: value.shock
        for key, value in resolved.items()
        if value.shock.change != ZERO
    }
    issues = []
    treatments = []
    original_coupon = (
        facility.schedule.terms.annual_interest_rate
        if facility.schedule
        else facility.annual_rate
    )
    if baseline or not shocks:
        draw, revised = ZERO, facility
        coupon = original_coupon
    else:
        method = f"{scenario.name} · {scenario.methodology}"
        draw, ead = _draw(facility, shocks.get("undrawn_utilization"), source, issues)
        if draw and facility.maturity <= as_of:
            raise InvalidShock("Cannot model a draw on a facility at or past maturity")
        risk, collateral = _risk(
            facility, shocks, source, method, issues, treatments, bool(draw)
        )
        original_coupon, coupon, schedule = _coupon(
            facility, shocks.get("facility_coupon"), source, as_of, issues, treatments
        )
        if draw:
            # No incremental amortization or receipts can be inferred from a draw.
            schedule = None
            issues.append("Incremental draw repayment schedule unavailable")
        if draw is None:
            # The exposure uncertainty also prevents a complete stressed receipt forecast.
            schedule = None
        econ = _economics(
            facility, schedule, collateral, shocks, source, method, issues, treatments
        )
        capital = None
        if (
            source
            and source.capital_treatment == "hold_ratio_and_snapshot"
            and not draw
            and draw is not None
        ):
            capital = facility.economic_capital
            if capital is not None:
                treatments.append(
                    "Analyst explicitly retained the as-of economic capital snapshot"
                )
        elif facility.economic_capital is not None:
            issues.append("Stressed as-of economic capital unavailable")
        try:
            revised = Facility.model_validate(
                dict(facility)
                | {
                    "outstanding": facility.outstanding + (draw or ZERO),
                    "undrawn": facility.undrawn - (draw or ZERO),
                    "ead": ead,
                    "collateral": collateral,
                    "risk": risk,
                    "annual_rate": coupon,
                    "schedule": schedule,
                    "economics": econ,
                    "economic_capital": capital,
                    "repayment_structure": None
                    if draw
                    else facility.repayment_structure
                    or (
                        facility.schedule.terms.structure if facility.schedule else None
                    ),
                }
            )
        except ValidationError as exc:
            raise InvalidShock(
                f"{facility.facility_id}: shocked inputs violate the facility contract"
            ) from exc
    return revised, FacilityStress(
        facility_id=facility.facility_id,
        assessment_ref=facility.assessment_ref,
        advisory_ref=facility.advisory_ref,
        contract_ref=facility.contract_ref,
        source=facility.provenance,
        stress_terms=source,
        resolved_shocks=tuple(resolved.values()),
        modeled_draw=draw,
        baseline_ead=facility.ead,
        stressed_ead=revised.ead,
        baseline_coupon=original_coupon,
        stressed_coupon=coupon,
        issues=tuple(dict.fromkeys(issues)),
        treatments=tuple(treatments),
    )


def _covenants(covenants, dscr, coverage, leverage, cash):
    results = []
    for label, threshold, actual, minimum in (
        ("dscr", covenants.min_dscr, dscr, True),
        ("interest_coverage", covenants.min_interest_coverage, coverage, True),
        ("leverage", covenants.max_leverage, leverage, False),
        ("closing_cash", covenants.min_cash, cash, True),
    ):
        if threshold is not None:
            gap = (
                None
                if actual is None
                else actual - threshold
                if minimum
                else threshold - actual
            )
            results.append(
                CovenantCheck(
                    metric=label,
                    threshold=threshold,
                    actual=actual,
                    headroom=gap,
                    status="incomplete"
                    if gap is None
                    else "breached"
                    if gap < ZERO
                    else "satisfied",
                )
            )
    return tuple(results)


def _borrower_stress(borrower, facilities, source, scenario, as_of):
    sectors = {facility.sector for facility in facilities}
    sector = next(iter(sectors)) if len(sectors) == 1 else None
    resolved = _resolved(scenario, borrower, sector)
    shocks = {
        key: value.shock
        for key, value in resolved.items()
        if key in FORECAST_PARAMETERS and value.shock.change != ZERO
    }
    if source is None:
        return BorrowerStress(
            borrower_id=borrower,
            methodology="direct_credit_only",
            forecast=None,
            source_ref=None,
            resolved_shocks=tuple(resolved.values()),
            issues=("Compatible borrower forecast unavailable",) if shocks else (),
        )
    method = f"{scenario.name} · {scenario.methodology}"
    if source.history.end != as_of or source.history.basis.currency not in {
        item.money.currency for item in facilities
    }:
        return BorrowerStress(
            borrower_id=borrower,
            methodology="direct_credit_only",
            forecast=None,
            source_ref=source.source_ref,
            issues=("Borrower forecast date or currency incompatible",),
            resolved_shocks=tuple(resolved.values()),
        )
    if len(sectors) > 1 and any(
        shock.parameter in FORECAST_PARAMETERS
        for name in sectors
        for shock in scenario.sectors.get(name, ())
        if shock.parameter
        not in {item.parameter for item in scenario.borrowers.get(borrower, ())}
    ):
        return BorrowerStress(
            borrower_id=borrower,
            methodology="direct_credit_only",
            forecast=None,
            source_ref=source.source_ref,
            issues=(
                "Sector-specific operating shock requires an unambiguous borrower sector or borrower override",
            ),
            resolved_shocks=tuple(resolved.values()),
        )

    issues = []
    history = source.history
    annual = []
    omitted = set()
    if any(
        not _known(value)
        for value in (*history.opening.values(), *history.suggestions.values())
    ):
        issues.append("Provisional historical inputs excluded")
    for period in source.annual:
        changed = dict(period)
        for parameter, shock in shocks.items():
            field = FORECAST_PARAMETERS[parameter]
            assumption = period.get(field) or (
                history.suggestions.get(field) if source.use_suggestions else None
            )
            if not _known(assumption) or (
                parameter == "borrower_interest_rate"
                and source.borrower_rate_pass_through is None
            ):
                issues.append(
                    f"{parameter}: compatible baseline or borrower repricing evidence unavailable"
                )
                changed.pop(field, None)
                omitted.add(field)
                continue
            value = shock.apply(assumption.value)
            if parameter == "borrower_interest_rate":
                value = (
                    assumption.value
                    + (value - assumption.value) * source.borrower_rate_pass_through
                )
            if not valid_assumption(field, value):
                raise InvalidShock(
                    f"Borrower {borrower}: {field} outside forecast domain"
                )
            changed[field] = _input(
                value, f"{method} · baseline method: {assumption.methodology}"
            )
        annual.append(changed)
    history = history.model_copy(
        update={
            "opening": {
                key: value for key, value in history.opening.items() if _known(value)
            },
            "suggestions": {
                key: value
                for key, value in history.suggestions.items()
                if key not in omitted and _known(value)
            },
        }
    )
    try:
        model = forecast(
            history,
            annual,
            opening_overrides=source.opening_overrides,
            use_suggestions=source.use_suggestions,
            monetary_quantum=source.monetary_quantum,
        )
    except ValueError as exc:
        raise InvalidShock(
            f"Borrower {borrower}: incompatible forecast inputs"
        ) from exc
    funding = funding_requirements(model, source.minimum_cash)
    debt = source.existing_debt
    years = []
    for projected, funds in zip(model.years, funding.years, strict=True):
        end = projected.end
        income, balance = projected.income_statement, projected.balance_sheet
        interest = income["interest"]
        service = None
        if debt and interest is not None:
            principal = debt.principal_repayments.get(end)
            leases = debt.lease_obligations.get(end)
            if _known(principal) and (
                debt.leases_already_in_principal_or_interest or _known(leases)
            ):
                service = (
                    interest
                    + principal.value
                    + (
                        ZERO
                        if debt.leases_already_in_principal_or_interest
                        else leases.value
                    )
                )
        ebit = income["operating_profit"]
        dep = income["depreciation"]
        ebitda = None if ebit is None or dep is None else ebit + dep
        cfads, cash = funds.cfads_proxy, balance["cash"]
        if projected.status == "unbalanced":
            years.append(
                BorrowerYear(
                    end=end,
                    revenue=None,
                    operating_profit=None,
                    operating_cash=None,
                    closing_cash=None,
                    cfads_proxy=None,
                    dscr=None,
                    interest_coverage=None,
                    leverage=None,
                    cash_shortfall=None,
                    covenants=_covenants(source.covenants, None, None, None, None),
                )
            )
            issues.append("Unbalanced forecast year excluded from borrower diagnostics")
            continue
        dscr, coverage, leverage = debt_service_ratios(
            cfads, service, ebit, interest, ebitda, balance["debt"]
        )
        if service is None:
            issues.append("Complete borrower debt service schedule unavailable")
        if projected.status != "complete":
            issues.append("Forecast contains incomplete financial inputs")
        years.append(
            BorrowerYear(
                end=end,
                revenue=income["revenue"],
                operating_profit=ebit,
                operating_cash=projected.cash_flow["operating"],
                closing_cash=cash,
                cfads_proxy=cfads,
                dscr=dscr,
                interest_coverage=coverage,
                leverage=leverage,
                cash_shortfall=funds.annual_gap,
                covenants=_covenants(source.covenants, dscr, coverage, leverage, cash),
            )
        )
    return BorrowerStress(
        borrower_id=borrower,
        source_ref=source.source_ref,
        methodology="forecast_backed",
        forecast=model,
        years=tuple(years),
        issues=tuple(dict.fromkeys(issues)),
        resolved_shocks=tuple(resolved.values()),
    )


BASELINE = StressScenario(
    name="Baseline",
    kind="baseline",
    methodology="Original inputs and unshocked borrower forecasts",
)


def _change(baseline, stressed):
    delta = None if baseline is None or stressed is None else stressed - baseline
    return Change(
        baseline=baseline,
        stressed=stressed,
        absolute=delta,
        relative=None if delta is None or not baseline else delta / abs(baseline),
    )


def _slices(portfolio):
    return (
        {}
        if portfolio is None
        else {
            SliceKey(basis=view.money, kind=view.kind, converted=view.converted): view
            for view in (*portfolio.native, *portfolio.converted, portfolio.pro_forma)
            if view is not None
        }
    )


def _pricing_compatible(baseline, shocked):
    return (
        baseline.profitability.compatible
        and shocked.profitability.compatible
        and baseline.profitability.horizon_end == shocked.profitability.horizon_end
        and baseline.profitability.profit_basis == shocked.profitability.profit_basis
    )


def _transition(baseline, stressed):
    if "incomplete" in (baseline.status, stressed.status) or (
        baseline.status == "breached" and stressed.status == "not_applicable"
    ):
        outcome = "incomplete"
    elif stressed.status == "breached" and baseline.status != "breached":
        outcome = "newly_breached"
    elif stressed.status == "satisfied" and baseline.status == "breached":
        outcome = "resolved"
    elif (
        stressed.status == baseline.status == "breached"
        and stressed.headroom < baseline.headroom
    ):
        outcome = "worsened"
    else:
        outcome = "unchanged"
    return outcome


def _compare_borrowers(baseline, stressed):
    reference = {
        (item.borrower_id, year.end): year for item in baseline for year in item.years
    }
    for borrower in stressed:
        for year in borrower.years:
            original = reference.get((borrower.borrower_id, year.end), year)
            before = {item.metric: item for item in original.covenants}
            yield BorrowerComparison(
                borrower_id=borrower.borrower_id,
                end=year.end,
                metrics={
                    metric: _change(getattr(original, metric), getattr(year, metric))
                    for metric in (
                        "revenue",
                        "operating_profit",
                        "operating_cash",
                        "closing_cash",
                        "cfads_proxy",
                        "dscr",
                        "interest_coverage",
                        "leverage",
                        "cash_shortfall",
                    )
                },
                covenants=tuple(
                    CovenantTransition(
                        baseline=before[item.metric],
                        stressed=item,
                        outcome=_transition(before[item.metric], item),
                    )
                    for item in year.covenants
                    if item.metric in before
                ),
            )


def _known_change(before, after):
    # A smaller known sum is meaningful only when the covered facility set is unchanged.
    if before.uncovered_facility_ids != after.uncovered_facility_ids:
        return Change(
            baseline=before.known_loss,
            stressed=after.known_loss,
            absolute=None,
            relative=None,
        )
    return _change(before.known_loss, after.known_loss)


def _contributions(base, view, horizon):
    before = {row.facility.facility_id: row for row in base.facilities}
    after = {row.facility.facility_id: row for row in view.facilities}
    categories = {
        dimension: [
            (group.category, group.facility_ids) for group in view.groups[dimension]
        ]
        for dimension in ("borrower", "group", "sector")
    }
    categories["facility"] = [(key, (key,)) for key in after]
    contributions = {}
    for dimension, entries in categories.items():
        result = []
        for label, ids in entries:
            original = tuple(before[key] for key in ids)
            stressed = tuple(after[key] for key in ids)
            a = _loss_coverage(original, _exposure(original), horizon)
            b = _loss_coverage(stressed, _exposure(stressed), horizon)
            result.append(
                LossContribution(
                    category=label,
                    facility_ids=ids,
                    baseline=a,
                    stressed=b,
                    complete_loss=_change(a.expected_loss, b.expected_loss),
                    comparable_known_loss=_known_change(a, b),
                )
            )
        contributions[dimension] = tuple(result)
    return contributions


def _utilization(item):
    return (
        item.exposure.outstanding / item.exposure.committed
        if item.exposure.committed
        else None
    )


def _compare(key, base: PortfolioSlice, view: PortfolioSlice, request, unknown_draws):
    incomplete_draw = any(
        row.facility.facility_id in unknown_draws for row in view.facilities
    )
    incomplete_shares = incomplete_draw and request.concentration_measure in (
        "outstanding",
        "undrawn",
    )
    metrics = {
        "ead": _change(base.exposure.ead, view.exposure.ead),
        "outstanding": _change(
            base.exposure.outstanding,
            None if incomplete_draw else view.exposure.outstanding,
        ),
        "undrawn": _change(
            base.exposure.undrawn, None if incomplete_draw else view.exposure.undrawn
        ),
        "utilization": _change(
            _utilization(base), None if incomplete_draw else _utilization(view)
        ),
        "borrower_hhi": _change(
            base.concentration.hhi_0_to_1,
            None if incomplete_shares else view.concentration.hhi_0_to_1,
        ),
        "top_n_borrower_share": _change(
            base.concentration.top_n_share,
            None if incomplete_shares else view.concentration.top_n_share,
        ),
        "expected_loss": _change(base.risk.expected_loss, view.risk.expected_loss),
        "known_loss": _known_change(base.risk, view.risk),
        "loss_to_ead": _change(base.risk.loss_to_ead, view.risk.loss_to_ead),
        "credit_coverage": _change(base.risk.coverage, view.risk.coverage),
    }
    compatible = _pricing_compatible(base, view)
    for metric in (
        "interest",
        "fees",
        "funding_cost",
        "operating_cost",
        "pricing_expected_loss",
        "risk_adjusted_profit",
        "allocated_capital_years",
        "economic_capital",
        "economic_profit",
        "raroc",
    ):
        before, after = (
            getattr(base.profitability, metric),
            getattr(view.profitability, metric),
        )
        if (
            compatible
            or metric == "economic_capital"
            or (
                metric in {"interest", "fees", "funding_cost", "operating_cost"}
                and base.profitability.horizon_end == view.profitability.horizon_end
            )
        ):
            metrics[metric] = _change(before, after)
        else:
            metrics[metric] = Change(
                baseline=before, stressed=after, absolute=None, relative=None
            )
    losses = _contributions(base, view, request.risk_horizon)
    increases = [
        item
        for item in losses["facility"]
        if item.complete_loss.absolute is not None
        and item.complete_loss.absolute > ZERO
    ]
    increases.sort(key=lambda item: (-item.complete_loss.absolute, item.category))
    policies = {item.limit.limit_id: item for item in base.policies}
    return SliceComparison(
        key=key,
        metrics=metrics,
        losses=losses,
        material_facility_losses=tuple(item.category for item in increases),
        policies=tuple(
            PolicyTransition(
                baseline=policies[item.limit.limit_id],
                stressed=item,
                outcome=_transition(policies[item.limit.limit_id], item),
            )
            for item in view.policies
        ),
    )


def _flag_unknown_draw(view, ids, measure):
    if not any(row.facility.facility_id in ids for row in view.facilities):
        return view
    return view.model_copy(
        update={
            "policies": tuple(
                item.model_copy(
                    update={
                        "status": "incomplete",
                        "reason": "unresolved_stress_draw",
                        "actual": None,
                        "headroom": None,
                        "relative_headroom": None,
                    }
                )
                if item.status != "not_applicable"
                and (
                    item.limit.target == "maturity"
                    or measure in ("outstanding", "undrawn")
                    and item.limit.target not in ("raroc", "expected_loss")
                )
                else item
                for item in view.policies
            )
        }
    )


def _execute(request, scenario, baseline_result=None):
    if baseline_result is not None and baseline_result.portfolio is None:
        return ScenarioResult(
            scenario=scenario,
            status="invalid",
            portfolio=None,
            issues=("Baseline inputs failed validation",),
        )
    portfolio = request.portfolio
    baseline = scenario.kind == "baseline"
    by_borrower = {}
    for facility in sorted(portfolio.facilities, key=lambda item: item.facility_id):
        by_borrower.setdefault(facility.borrower_id, []).append(facility)
    try:
        if set(scenario.borrowers) - by_borrower.keys() or set(scenario.sectors) - {
            item.sector for item in portfolio.facilities
        }:
            raise InvalidShock(
                "Scenario override references an unknown borrower or sector"
            )
        revisions = tuple(
            _stress_facility(
                item, request, scenario, portfolio.valuation_date, baseline=baseline
            )
            for facilities in by_borrower.values()
            for item in facilities
        )
        diagnostics = tuple(item[1] for item in revisions)
        borrowers = tuple(
            _borrower_stress(
                name,
                facilities,
                request.borrower_forecasts.get(name),
                scenario,
                portfolio.valuation_date,
            )
            for name, facilities in sorted(by_borrower.items())
        )
        new_request = portfolio.model_copy(
            update={"facilities": tuple(item[0] for item in revisions)}
        )
        result = analyze_portfolio(new_request)
    except InvalidShock as exc:
        return ScenarioResult(
            scenario=scenario, status="invalid", portfolio=None, issues=(str(exc),)
        )
    unknown_draws = {
        item.facility_id for item in diagnostics if item.modeled_draw is None
    }
    if unknown_draws:
        result = result.model_copy(
            update={
                "native": tuple(
                    _flag_unknown_draw(
                        view, unknown_draws, portfolio.concentration_measure
                    )
                    for view in result.native
                ),
                "converted": tuple(
                    _flag_unknown_draw(
                        view, unknown_draws, portfolio.concentration_measure
                    )
                    for view in result.converted
                ),
                "pro_forma": _flag_unknown_draw(
                    result.pro_forma, unknown_draws, portfolio.concentration_measure
                )
                if result.pro_forma
                else None,
            }
        )
    baseline_view = _slices(baseline_result.portfolio) if baseline_result else {}
    views = _slices(result)
    comparisons = tuple(
        _compare(
            key,
            baseline_view.get(key, view),
            view,
            portfolio,
            unknown_draws,
        )
        for key, view in views.items()
    )
    borrower_reference = baseline_result.borrowers if baseline_result else borrowers
    incomplete = (
        any(item.issues for item in (*borrowers, *diagnostics))
        or any(
            check.status == "incomplete"
            for item in borrowers
            for year in item.years
            for check in year.covenants
        )
        or any(view.risk.expected_loss is None for view in views.values())
        or any(
            policy.status == "incomplete"
            for view in views.values()
            for policy in view.policies
        )
        or bool(result.conversion_unavailable)
    )
    return ScenarioResult(
        scenario=scenario,
        status="incomplete" if incomplete else "complete",
        portfolio=result,
        facilities=diagnostics,
        borrowers=borrowers,
        comparisons=comparisons,
        borrower_comparisons=tuple(_compare_borrowers(borrower_reference, borrowers)),
    )


def _rank(baseline, scenarios, metric):
    for key, base in _slices(baseline.portfolio).items():
        scores, unavailable = [], []
        for result in scenarios:
            view = _slices(result.portfolio).get(key)
            score = None
            if view is not None:
                if metric == "raroc":
                    score = (
                        view.profitability.raroc
                        if _pricing_compatible(base, view)
                        else None
                    )
                else:
                    score = getattr(view.risk, metric)
            if score is None:
                unavailable.append(result.scenario.name)
            else:
                scores.append((result.scenario.name, score))
        scores.sort(
            key=lambda item: (-item[1] if metric == "raroc" else item[1], item[0])
        )
        yield ScenarioRank(
            key=key,
            metric=metric,
            ranked_best_first=tuple(scores),
            worst=scores[-1][0] if scores else None,
            unavailable=tuple(unavailable),
        )


def compare_stress(
    request: StressRequest,
    scenarios: tuple[StressScenario, ...],
    *,
    metric: RankMetric = "expected_loss",
    on_scenario: Callable[[ScenarioResult, int, int], None] | None = None,
) -> StressComparison:
    """Rerun the financial engines from the same immutable baseline for each scenario."""
    selected_baselines = tuple(item for item in scenarios if item.kind == "baseline")
    if len(selected_baselines) > 1 or len({item.name for item in scenarios}) != len(
        scenarios
    ):
        raise ValueError(
            "Scenario names must be unique and at most one baseline may be supplied"
        )
    baseline = selected_baselines[0] if selected_baselines else BASELINE
    adverse = tuple(item for item in scenarios if item.kind != "baseline")
    if any(item.name == baseline.name for item in adverse):
        raise ValueError("Scenario names must be distinct from baseline")
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        reference = _execute(request, baseline)
        total = len(adverse) + 1
        if on_scenario is not None:
            on_scenario(reference, 1, total)
        results = []
        for index, scenario in enumerate(adverse, 2):
            result = _execute(request, scenario, reference)
            if on_scenario is not None:
                on_scenario(result, index, total)
            results.append(result)
        return StressComparison(
            baseline=reference,
            scenarios=tuple(results),
            rankings=tuple(_rank(reference, results, metric)),
        )


class SensitivityAxis(Contract):
    parameter: Parameter
    operation: Operation
    scope: Scope = "portfolio"
    selector: Text | None = None
    start: Amount
    stop: Amount
    step: Amount

    @model_validator(mode="after")
    def valid_grid(self):
        if (self.scope == "portfolio") != (self.selector is None):
            raise ValueError("Scoped sensitivity axes require exactly one selector")
        if any(
            not value.is_finite()
            or value.adjusted() > 24
            or value.as_tuple().exponent < -18
            for value in (self.start, self.stop, self.step)
        ):
            raise ValueError("Sensitivity grid exceeds supported decimal size")
        if (
            self.step <= ZERO
            or self.start > self.stop
            or (Rational(self.stop) - Rational(self.start)) % Rational(self.step)
        ):
            raise ValueError(
                "Sensitivity steps must be positive and land exactly on stop"
            )
        return self

    @property
    def size(self):
        return (
            int((Rational(self.stop) - Rational(self.start)) / Rational(self.step)) + 1
        )


class SensitivityCell(Contract):
    values: tuple[Amount, ...]
    result: ScenarioResult


class StressSensitivity(Contract):
    baseline: ScenarioResult
    axes: tuple[SensitivityAxis, ...]
    cells: tuple[SensitivityCell, ...]
    evaluated: int
    total_cells: int
    coverage: Fraction
    invalid: int
    incomplete: int
    rankings: tuple[ScenarioRank, ...]


def _grid_scenario(template, axes, values, index):
    updates = {
        "portfolio": template.portfolio,
        "sectors": dict(template.sectors),
        "borrowers": dict(template.borrowers),
    }
    for axis, value in zip(axes, values, strict=True):
        shock = Shock(parameter=axis.parameter, operation=axis.operation, change=value)
        field = {
            "portfolio": "portfolio",
            "sector": "sectors",
            "borrower": "borrowers",
        }[axis.scope]
        existing = (
            updates[field]
            if axis.scope == "portfolio"
            else updates[field].get(axis.selector, ())
        )
        replacement = (
            *[item for item in existing if item.parameter != axis.parameter],
            shock,
        )
        if axis.scope == "portfolio":
            updates[field] = replacement
        else:
            updates[field][axis.selector] = replacement
    return StressScenario.model_validate(
        dict(template)
        | updates
        | {"name": f"{template.name} · {index}", "kind": "custom"}
    )


def stress_sensitivity(
    request: StressRequest,
    template: StressScenario,
    axes: tuple[SensitivityAxis, ...],
    *,
    metric: RankMetric = "expected_loss",
    on_scenario: Callable[[ScenarioResult, int, int], None] | None = None,
) -> StressSensitivity:
    """Enumerate one or two axes, including invalid cells, with no untested truncation."""
    if not 1 <= len(axes) <= 2 or len({axis.parameter for axis in axes}) != len(axes):
        raise ValueError("Use one or two distinct sensitivity parameters")
    total = axes[0].size * (axes[1].size if len(axes) == 2 else 1)
    if total > MAX_SWEEP_CELLS:
        raise ValueError(f"Sensitivity grid is limited to {MAX_SWEEP_CELLS} cells")
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        baseline = _execute(request, BASELINE)
        if on_scenario is not None:
            on_scenario(baseline, 1, total + 1)
        cells = []
        for index, values in enumerate(
            product(
                *(
                    tuple(axis.start + axis.step * i for i in range(axis.size))
                    for axis in axes
                )
            ),
            1,
        ):
            try:
                scenario = _grid_scenario(template, axes, values, index)
            except ValidationError:
                attempted = template.model_copy(
                    update={"name": f"{template.name} · {index}", "kind": "custom"}
                )
                result = ScenarioResult(
                    scenario=attempted,
                    status="invalid",
                    portfolio=None,
                    issues=("Invalid sensitivity shock",),
                )
            else:
                result = _execute(request, scenario, baseline)
            if on_scenario is not None:
                on_scenario(result, index + 1, total + 1)
            cells.append(SensitivityCell(values=values, result=result))
        results = tuple(cell.result for cell in cells)
        return StressSensitivity(
            baseline=baseline,
            axes=axes,
            cells=tuple(cells),
            evaluated=total,
            total_cells=total,
            coverage=ONE,
            invalid=sum(item.status == "invalid" for item in results),
            incomplete=sum(item.status == "incomplete" for item in results),
            rankings=tuple(_rank(baseline, results, metric)),
        )
