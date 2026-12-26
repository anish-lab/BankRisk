"""Bounded, explainable allocation of new corporate lending commitments."""

from collections import Counter, defaultdict
from collections.abc import Callable
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction as Rational
from itertools import islice
from math import ceil, floor, prod
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from backend.app.analysis.credit import ExistingDebtSchedule
from backend.app.analysis.deal_structuring import GridRange, nondominated_costs
from backend.app.analysis.forecast import ZERO, Amount
from backend.app.analysis.forecast_scenarios import ScenarioResult as BorrowerScenario
from backend.app.analysis.loan_structuring import (
    AffordabilityResult,
    assess_loan_affordability,
    build_amortization_schedule,
)
from backend.app.analysis.portfolio_risk import (
    SCALE,
    Facility,
    Fraction,
    MonetaryBasis,
    Nonnegative,
    PolicyLimit,
    PortfolioRequest,
    PortfolioSlice,
    Status,
    analyze_portfolio,
)
from backend.app.analysis.portfolio_stress import (
    BorrowerForecastInput,
    ScenarioResult,
    StressRequest,
    StressScenario,
    StressTerms,
    compare_stress,
)
from backend.app.schemas.catalog import Contract, Text

Scope = Literal["total", "new"]
Objective = Literal[
    "risk_adjusted_profit",
    "economic_profit",
    "raroc",
    "expected_loss",
    "concentration",
    "stressed_expected_loss",
    "deployment",
]
CandidateStatus = Literal["feasible", "infeasible", "incomplete", "invalid"]
MAXIMIZE = {"risk_adjusted_profit", "economic_profit", "raroc", "deployment"}
PRICING_OBJECTIVES = {"risk_adjusted_profit", "economic_profit", "raroc"}


class Refinance(Contract):
    facility_id: Text
    transaction: Literal["renewal", "refinance"]
    permission_ref: Text


class Opportunity(Contract):
    opportunity_id: Text
    facility: Facility
    allocations: GridRange
    provenance: Text
    locked: Nonnegative | None = None
    minimum_funding: Nonnegative = ZERO
    minimum_net_funding: Nonnegative | None = None
    allow_partial: bool = True
    sizing: Literal["exact_snapshot", "fully_drawn_term_loan"] = "exact_snapshot"
    capital_rate: Fraction | None = None
    capital_convention: Text | None = None
    refinancing: Refinance | None = None
    require_affordability: bool = False

    @model_validator(mode="after")
    def validate_offer(self):
        if (
            self.facility.kind != "hypothetical"
            or self.facility.contract_ref
            or not self.facility.committed
        ):
            raise ValueError(
                "An opportunity requires positive hypothetical terms without an executed contract reference"
            )
        last = (
            self.allocations.stop
            if self.allocations.stop is not None
            else self.allocations.start
        )
        if self.minimum_funding > last:
            raise ValueError("Minimum funding exceeds maximum grid allocation")
        if self.locked is not None:
            grid = self.allocations
            if not grid.start <= self.locked <= last or (
                grid.step
                and (Rational(self.locked) - Rational(grid.start)) % Rational(grid.step)
            ):
                raise ValueError(
                    "Locked allocation must be a point on the declared grid"
                )
        if self.capital_rate is not None and (
            not self.capital_convention or self.sizing != "fully_drawn_term_loan"
        ):
            raise ValueError(
                "A modeled capital rate needs a named convention and supported sizing"
            )
        if self.sizing == "fully_drawn_term_loan":
            item = self.facility
            if (
                not item.schedule
                or item.committed != item.outstanding
                or item.outstanding != item.ead
                or item.undrawn != ZERO
                or item.schedule.terms.principal != item.committed
                or item.collateral
                or item.risk
                and item.risk.horizon.years != 1
            ):
                raise ValueError(
                    "Resizable term loans require fully drawn principal=EAD, a standard schedule, and no collateral or multi-year EAD"
                )
            standard = build_amortization_schedule(item.schedule.terms)
            if (
                standard.rows != item.schedule.rows
                or standard.annual_summary != item.schedule.annual_summary
            ):
                raise ValueError("A custom payment schedule cannot be resized")
            if (
                self.capital_rate is not None
                and item.economic_capital is not None
                and item.economic_capital != self.capital_rate * item.committed
            ):
                raise ValueError(
                    "Source economic capital conflicts with the declared capital rate"
                )
        return self

    @property
    def count(self) -> int:
        return 1 if self.locked is not None else self.allocations.size

    def amount(self, index: int) -> Decimal:
        return self.allocations.at(index) if self.locked is None else self.locked


class ScopedPolicy(Contract):
    limit: PolicyLimit
    scope: Scope = "total"
    scenario: Text | None = None


class FinancialLimit(Contract):
    limit_id: Text
    metric: Literal["economic_capital", "risk_adjusted_profit"]
    threshold: Amount
    scope: Scope = "total"
    scenario: Text | None = None
    provenance: Text

    @model_validator(mode="after")
    def valid_threshold(self):
        if (
            not self.threshold.is_finite()
            or self.metric == "economic_capital"
            and self.threshold < ZERO
        ):
            raise ValueError(
                "Financial limits require finite thresholds and nonnegative capital"
            )
        return self


class AffordabilityInput(Contract):
    forecasts: tuple[BorrowerScenario, ...] = Field(min_length=1)
    existing_debt: ExistingDebtSchedule
    source_ref: Text
    # The forecast and existing service schedule must exclude all proposed loans at entry.
    excludes_proposed_debt: Literal[True]
    min_dscr: Nonnegative = Decimal("1.25")
    min_interest_coverage: Nonnegative = Decimal("2.50")
    max_leverage: Nonnegative = Decimal("3.50")
    minimum_cash: Nonnegative = ZERO


class OptimizationOptions(Contract):
    money: MonetaryBasis
    opportunities: tuple[Opportunity, ...]
    new_lending_budget: Nonnegative
    minimum_deployment: Nonnegative = ZERO
    require_full_deployment: bool = False
    economic_capital_budget: Nonnegative | None = None
    capital_scope: Scope = "total"
    capital_convention: Text | None = None
    existing_capital_conventions: dict[Text, Text] = Field(default_factory=dict)
    policies: tuple[ScopedPolicy, ...] = ()
    financial_limits: tuple[FinancialLimit, ...] = ()
    affordability: dict[Text, AffordabilityInput] = Field(default_factory=dict)
    stresses: tuple[StressScenario, ...] = ()
    required_stresses: tuple[Text, ...] = ()
    stress_terms: dict[Text, StressTerms] = Field(default_factory=dict)
    stress_forecasts: dict[Text, BorrowerForecastInput] = Field(default_factory=dict)
    objectives: tuple[Objective, ...] = (
        "risk_adjusted_profit",
        "expected_loss",
        "deployment",
    )
    objective_scope: Scope = "total"
    preferences: dict[Objective, Nonnegative] | None = None
    evaluation_limit: int = Field(default=250, ge=1, le=1000)
    provenance: Text


class OptimizationRequest(OptimizationOptions):
    portfolio: PortfolioRequest

    @model_validator(mode="after")
    def compatible_request(self):
        if self.money.scale not in SCALE:
            raise ValueError("Optimization requires a recognized monetary scale")
        if len(self.opportunities) > 100:
            raise ValueError(
                "Discrete search supports at most 100 opportunities per request"
            )
        existing = {item.facility_id: item for item in self.portfolio.facilities}
        offered = {item.facility.facility_id: item for item in self.opportunities}
        if (
            len(offered) != len(self.opportunities)
            or existing.keys() & offered.keys()
            or len({item.opportunity_id for item in self.opportunities})
            != len(self.opportunities)
        ):
            raise ValueError(
                "Opportunity and facility IDs must be unique across existing and proposed lending"
            )
        if (
            self.portfolio.conversion
            or any(
                item.money != self.money
                for item in (
                    *existing.values(),
                    *(offer.facility for offer in self.opportunities),
                )
            )
            or self.portfolio.pro_forma_basis not in (None, self.money)
        ):
            raise ValueError(
                "Optimization requires one shared native currency and scale; FX conversion is outside the search"
            )
        if self.minimum_deployment > self.new_lending_budget:
            raise ValueError("Minimum deployment exceeds lending budget")
        if (
            self.economic_capital_budget is not None
            or any(item.metric == "economic_capital" for item in self.financial_limits)
        ) and not self.capital_convention:
            raise ValueError(
                "Capital limits require an explicit shared capital convention"
            )
        if set(self.existing_capital_conventions) - existing.keys() or set(
            self.stress_terms
        ) - (existing.keys() | offered.keys()):
            raise ValueError(
                "Capital and stress metadata must reference known facilities"
            )
        if not self.objectives or len(set(self.objectives)) != len(self.objectives):
            raise ValueError("Choose distinct optimization objectives")
        if self.preferences is not None and (
            set(self.preferences) - set(self.objectives)
            or not any(self.preferences.values())
        ):
            raise ValueError(
                "Balanced preferences require positive weight on at least one selected objective"
            )
        stress_names = {item.name for item in self.stresses}
        if (
            len(stress_names) != len(self.stresses)
            or "Baseline" in stress_names
            or any(item.kind == "baseline" for item in self.stresses)
        ):
            raise ValueError("Supply distinct named adverse scenarios")
        if "stressed_expected_loss" in self.objectives and not stress_names:
            raise ValueError("The stressed loss objective needs at least one scenario")
        if (
            set(self.required_stresses)
            | {
                item.scenario
                for item in (*self.policies, *self.financial_limits)
                if item.scenario
            }
        ) - stress_names:
            raise ValueError("Scenario constraints must reference configured stresses")
        if any(
            item.money not in (None, self.money)
            for item in (
                *self.portfolio.limits,
                *(policy.limit for policy in self.policies),
            )
        ):
            raise ValueError(
                "Monetary policy limits must share the lending budget basis"
            )
        ids = [item.limit_id for item in self.portfolio.limits] + [
            item.limit.limit_id for item in self.policies
        ]
        ids += [item.limit_id for item in self.financial_limits]
        if len(set(ids)) != len(ids) or set(ids) & {
            "lending_budget",
            "minimum_deployment",
            "economic_capital_budget",
        }:
            raise ValueError(
                "Policy and financial limit IDs must be unique and avoid internal budget IDs"
            )
        all_facilities = (
            *existing.values(),
            *(offer.facility for offer in self.opportunities),
        )
        borrowers = {item.borrower_id for item in all_facilities}
        sectors = {item.sector for item in all_facilities}
        if (
            set(self.affordability) - borrowers
            or set(self.stress_forecasts) - borrowers
            or any(
                set(item.borrowers) - borrowers or set(item.sectors) - sectors
                for item in self.stresses
            )
        ):
            raise ValueError(
                "Scenario and forecast selectors must reference the configured inventory"
            )
        refinanced = [
            item.refinancing.facility_id
            for item in self.opportunities
            if item.refinancing
        ]
        if len(refinanced) != len(set(refinanced)):
            raise ValueError("One opportunity may refinance a given contract")
        for item in self.opportunities:
            if item.refinancing:
                original = existing.get(item.refinancing.facility_id)
                if (
                    original is None
                    or original.kind != "contractual"
                    or original.undrawn
                    or original.maturity != self.portfolio.valuation_date
                    or not original.outstanding
                    or original.borrower_id != item.facility.borrower_id
                ):
                    raise ValueError(
                        "Refinancing requires permission for a matched contractual facility due on valuation date without undrawn funds"
                    )
        return self

    @property
    def deployment_floor(self):
        return (
            self.new_lending_budget
            if self.require_full_deployment
            else self.minimum_deployment
        )


class Allocation(Contract):
    opportunity_id: str
    facility_id: str
    commitment: Amount
    net_funding: Amount | None = None
    proposed: Facility | None
    refinanced_facility_id: str | None = None
    permission_ref: str | None = None
    provenance: str


class ConstraintCheck(Contract):
    code: str
    metric: str
    scope: Scope
    scenario: str | None = None
    threshold: Amount | None
    actual: Amount | None
    headroom: Amount | None
    relative_headroom: Amount | None
    status: Status
    facility_ids: tuple[str, ...] = ()
    provenance: str
    reason: str | None = None
    indicative_additional_exposure: Amount | None = None


class AffordabilityCheck(Contract):
    borrower_id: str
    facility_ids: tuple[str, ...]
    source_ref: str | None
    status: Status
    assessment: AffordabilityResult | None = None
    reason: str | None = None


class Candidate(Contract):
    ordinal: int
    status: CandidateStatus
    allocations: tuple[Allocation, ...]
    deployment: Amount
    unallocated_budget: Amount
    total: PortfolioSlice | None
    new: PortfolioSlice | None
    existing_comparison_basis: MonetaryBasis
    checks: tuple[ConstraintCheck, ...]
    affordability: tuple[AffordabilityCheck, ...]
    total_stresses: tuple[ScenarioResult, ...]
    new_stresses: tuple[ScenarioResult, ...]
    objectives: dict[Objective, Amount | None]
    capital_usage: dict[Scope, Amount | None] = Field(default_factory=dict)
    missing: tuple[str, ...]
    binding: tuple[str, ...]


class SelectedAllocation(Contract):
    purpose: str
    candidate_ordinal: int
    objective_values: dict[Objective, Amount | None]
    normalized_score: Amount | None = None


class Frontier(Contract):
    pricing_end: str | None
    profit_basis: str | None
    ordinals: tuple[int, ...]
    selections: tuple[SelectedAllocation, ...]


class SearchCoverage(Contract):
    grid_size: int
    evaluated: int
    safely_pruned: int
    unevaluated: int
    evaluated_share: Amount
    accounted_for_share: Amount
    truncated: bool
    pruning_reasons: dict[str, int]


class OptimizationResult(Contract):
    request: OptimizationRequest
    existing: PortfolioSlice
    candidates: tuple[Candidate, ...]
    search: SearchCoverage
    status_counts: dict[CandidateStatus, int]
    frontiers: tuple[Frontier, ...]
    objective_directions: dict[Objective, Literal["maximize", "minimize"]]
    failed_checks: dict[str, int]
    missing_evidence: dict[str, int]
    indicative_additional: dict[str, Amount]
    disclaimer: str = "Illustrative alternatives within the evaluated discrete grid. Proposals are unexecuted and require analyst approval."


def _inventory(request, facilities, limits=()):
    return PortfolioRequest.model_validate(
        dict(request.portfolio)
        | {
            "facilities": tuple(facilities),
            "limits": tuple(limits),
            "pro_forma_basis": request.money,
        }
    )


def _value_check(
    code,
    metric,
    scope,
    threshold,
    actual,
    provenance,
    *,
    maximum,
    ids=(),
    scenario=None,
    reason=None,
):
    gap = (
        None
        if actual is None
        else threshold - actual
        if maximum
        else actual - threshold
    )
    return ConstraintCheck(
        code=code,
        metric=metric,
        scope=scope,
        scenario=scenario,
        threshold=threshold,
        actual=actual,
        headroom=gap,
        relative_headroom=gap / abs(threshold)
        if gap is not None and threshold
        else None,
        status="incomplete"
        if gap is None
        else "breached"
        if gap < ZERO
        else "satisfied",
        facility_ids=ids,
        provenance=provenance,
        reason=reason if gap is None else None,
    )


def _proposal(offer, amount, original):
    if amount == ZERO:
        return None, None, None
    source = offer.facility
    if (
        amount < offer.minimum_funding
        or not offer.allow_partial
        and amount != source.committed
    ):
        return None, "invalid", "minimum_or_full_opportunity_funding"
    if original and amount != original.outstanding:
        return None, "invalid", "refinancing_must_replace_exact_outstanding_principal"
    if amount == source.committed and offer.capital_rate is None:
        return source, None, None
    if offer.sizing != "fully_drawn_term_loan":
        return None, "incomplete", "unsupported_proportional_facility_sizing"
    terms = source.schedule.terms
    if amount % terms.monetary_quantum:
        return None, "invalid", "allocation_does_not_match_loan_quantum"
    schedule = (
        source.schedule
        if amount == source.committed
        else build_amortization_schedule(terms.model_copy(update={"principal": amount}))
    )
    try:
        row = Facility.model_validate(
            dict(source)
            | {
                "committed": amount,
                "outstanding": amount,
                "ead": amount,
                "schedule": schedule,
                "economic_capital": amount * offer.capital_rate
                if offer.capital_rate is not None
                else None,
            }
        )
    except ValidationError:
        return None, "invalid", "resized_facility_validation_failed"
    return row, None, None


def _index_at_least(offer, target):
    if offer.count == 1:
        return int(offer.amount(0) < target)
    return min(
        offer.count,
        max(
            0,
            ceil(
                (Rational(target) - Rational(offer.allocations.start))
                / Rational(offer.allocations.step)
            ),
        ),
    )


def _indices_at_most(offer, target):
    if offer.count == 1:
        return int(offer.amount(0) <= target)
    return min(
        offer.count,
        max(
            0,
            1
            + floor(
                (Rational(target) - Rational(offer.allocations.start))
                / Rational(offer.allocations.step)
            ),
        ),
    )


def _grid(request, offers, pruning):
    """Count entire infeasible subtrees using nonnegative size and budget bounds."""
    n = len(offers)
    suffix_grid = [1] * (n + 1)
    suffix_min = [ZERO] * (n + 1)
    suffix_max = [ZERO] * (n + 1)
    for i in reversed(range(n)):
        offer = offers[i]
        suffix_grid[i] = offer.count * suffix_grid[i + 1]
        suffix_min[i] = offer.amount(0) + suffix_min[i + 1]
        suffix_max[i] = offer.amount(offer.count - 1) + suffix_max[i + 1]

    def visit(index, spent, values):
        if index == n:
            yield values
            return
        offer = offers[index]
        stop = _indices_at_most(
            offer, request.new_lending_budget - spent - suffix_min[index + 1]
        )
        start = min(
            stop,
            _index_at_least(
                offer, request.deployment_floor - spent - suffix_max[index + 1]
            ),
        )
        pruning["lending_budget"] += (offer.count - stop) * suffix_grid[index + 1]
        pruning["minimum_deployment"] += start * suffix_grid[index + 1]
        for position in range(start, stop):
            amount = offer.amount(position)
            yield from visit(index + 1, spent + amount, (*values, amount))

    yield from visit(0, ZERO, ())


def _capital(view, tags, convention):
    active = [
        row.facility
        for row in view.facilities
        if row.exposure.committed or row.exposure.known_ead
    ]
    missing = tuple(
        sorted(
            item.facility_id
            for item in active
            if convention is None
            or tags.get(item.facility_id) != convention
            or item.economic_capital is None
        )
    )
    if missing:
        return None, missing
    return sum((item.economic_capital for item in active), ZERO), ()


def _policies(request):
    return (
        tuple(ScopedPolicy(limit=item) for item in request.portfolio.limits)
        + request.policies
    )


def _policy_check(item, view, request):
    limit = item.limit
    result = (
        next(
            (row for row in view.policies if row.limit.limit_id == limit.limit_id), None
        )
        if view
        else None
    )
    actual = result.actual if result else None
    status = result.status if result else "incomplete"
    if limit.target == "raroc" and status == "not_applicable":
        status = "incomplete"
    indicative = None
    if (
        result
        and status == "breached"
        and not result.reason
        and limit.threshold > ZERO
        and limit.measure == "share"
        and limit.target in ("borrower", "group", "sector", "geography")
        and result.affected_exposure is not None
    ):
        denominator = getattr(view.exposure, request.portfolio.concentration_measure)
        if denominator is not None:
            indicative = max(
                ZERO, result.affected_exposure / limit.threshold - denominator
            )
    return ConstraintCheck(
        code=limit.limit_id,
        metric=limit.target,
        scope=item.scope,
        scenario=item.scenario,
        threshold=limit.threshold,
        actual=actual,
        headroom=result.headroom if result else None,
        relative_headroom=result.relative_headroom if result else None,
        status=status,
        facility_ids=result.facility_ids if result else (),
        provenance=limit.provenance,
        reason=result.reason if result else "scenario_or_metric_unavailable",
        indicative_additional_exposure=indicative,
    )


def _stress_views(request, inventory):
    if not request.stresses:
        return ()
    ids = {item.facility_id for item in inventory.facilities}
    borrowers = {item.borrower_id for item in inventory.facilities}
    sectors = {item.sector for item in inventory.facilities}
    scenarios = tuple(
        item.model_copy(
            update={
                "borrowers": {
                    key: value
                    for key, value in item.borrowers.items()
                    if key in borrowers
                },
                "sectors": {
                    key: value for key, value in item.sectors.items() if key in sectors
                },
            }
        )
        for item in request.stresses
    )
    return compare_stress(
        StressRequest(
            portfolio=inventory,
            facility_terms={
                key: value for key, value in request.stress_terms.items() if key in ids
            },
            borrower_forecasts={
                key: value
                for key, value in request.stress_forecasts.items()
                if key in borrowers
            },
        ),
        scenarios,
    ).scenarios


def _affordability(request, proposals, offers):
    by_borrower = defaultdict(list)
    for offer, facility in zip(offers, proposals, strict=True):
        if facility:
            by_borrower[facility.borrower_id].append((offer, facility))
    checks = []
    for borrower, items in sorted(by_borrower.items()):
        if not any(offer.require_affordability for offer, _ in items):
            continue
        source = request.affordability.get(borrower)
        ids = tuple(item.facility_id for _, item in items)
        assessment = None
        reason = None
        if source is None:
            reason = "borrower_forecast_or_debt_schedule_unavailable"
        elif len(items) != 1 or items[0][0].refinancing:
            reason = (
                "combined_or_refinanced_affordability_requires_supported_debt_overlay"
            )
        elif (
            not items[0][1].schedule
            or items[0][1].schedule.terms.origination_date
            != request.portfolio.valuation_date
        ):
            reason = "proposal_schedule_unavailable_or_unaligned"
        elif request.money.scale != "units" or any(
            scenario.forecast.basis.currency != request.money.currency
            or scenario.forecast.opening_end != request.portfolio.valuation_date
            or any(year.status == "unbalanced" for year in scenario.forecast.years)
            for scenario in source.forecasts
        ):
            reason = "forecast_basis_or_reconciliation_incompatible"
        elif any(
            value.status == "provisional" or value.value < ZERO
            for amounts in (
                source.existing_debt.principal_repayments,
                source.existing_debt.interest_payments,
                source.existing_debt.lease_obligations,
            )
            for value in amounts.values()
        ) or any(
            value.status == "provisional"
            for scenario in source.forecasts
            for assumptions in (
                scenario.forecast.opening,
                *(year.assumptions for year in scenario.forecast.years),
            )
            for value in assumptions.values()
        ):
            reason = "borrower_evidence_provisional_or_invalid"
        else:
            assessment = assess_loan_affordability(
                items[0][1].schedule,
                source.forecasts,
                source.existing_debt,
                min_dscr=source.min_dscr,
                min_interest_coverage=source.min_interest_coverage,
                max_debt_to_ebitda=source.max_leverage,
                min_operating_cash=source.minimum_cash,
                carry_forward_proposed_cash=True,
            )
            if (
                assessment.uncovered_loan_years
                or not assessment.years
                or any(
                    None
                    in (
                        year.dscr,
                        year.interest_coverage,
                        year.post_loan_debt_to_ebitda_proxy,
                        year.cash_after_proposed_service,
                    )
                    for year in assessment.years
                )
            ):
                reason = "required_affordability_metrics_incomplete"
        breached = assessment and any(
            year.covenant_breaches for year in assessment.years
        )
        checks.append(
            AffordabilityCheck(
                borrower_id=borrower,
                facility_ids=ids,
                source_ref=source.source_ref if source else None,
                status="breached"
                if breached
                else "incomplete"
                if reason
                else "satisfied",
                assessment=assessment,
                reason=reason,
            )
        )
    return tuple(checks)


def _objectives(view, scenarios, deployment):
    stress_losses = [
        item.portfolio.pro_forma.risk.expected_loss
        if item.portfolio and item.portfolio.pro_forma
        else None
        for item in scenarios
    ]
    return {
        "risk_adjusted_profit": view.profitability.risk_adjusted_profit
        if view.facilities
        else ZERO,
        "economic_profit": view.profitability.economic_profit
        if view.facilities
        else ZERO,
        "raroc": view.profitability.raroc,
        "expected_loss": view.risk.expected_loss,
        "concentration": view.concentration.hhi_0_to_1,
        "stressed_expected_loss": max(stress_losses)
        if stress_losses and None not in stress_losses
        else None,
        "deployment": deployment,
    }


def _evaluate(request, offers, amounts, ordinal, policies):
    existing = {item.facility_id: item for item in request.portfolio.facilities}
    deployment = sum(amounts, ZERO)
    rows, allocations, missing = [], [], []
    funding_checks = []
    invalid = False
    for offer, amount in zip(offers, amounts, strict=True):
        refinance = offer.refinancing if amount else None
        original = existing[refinance.facility_id] if refinance else None
        row, status, reason = _proposal(offer, amount, original)
        if status:
            missing.append(f"{offer.opportunity_id}:{reason}")
            invalid |= status == "invalid"
        rows.append(row)
        net_funding = None
        if (
            row
            and row.schedule
            and row.schedule.terms.origination_date == request.portfolio.valuation_date
        ):
            net_funding = row.schedule.terms.principal - row.schedule.terms.upfront_fee
            if original:
                net_funding -= original.outstanding
        if amount and offer.minimum_net_funding is not None:
            funding_checks.append(
                _value_check(
                    f"net_funding:{offer.opportunity_id}",
                    "net_funding",
                    "new",
                    offer.minimum_net_funding,
                    net_funding,
                    offer.provenance,
                    maximum=False,
                    ids=(offer.facility.facility_id,),
                    reason="aligned_net_funding_unavailable",
                )
            )
        allocations.append(
            Allocation(
                opportunity_id=offer.opportunity_id,
                facility_id=offer.facility.facility_id,
                commitment=amount,
                net_funding=net_funding,
                proposed=row,
                refinanced_facility_id=refinance.facility_id if refinance else None,
                permission_ref=refinance.permission_ref if refinance else None,
                provenance=offer.provenance,
            )
        )
    budget = request.new_lending_budget
    budget_checks = (
        _value_check(
            "lending_budget",
            "committed",
            "new",
            budget,
            deployment,
            request.provenance,
            maximum=True,
        ),
        _value_check(
            "minimum_deployment",
            "committed",
            "new",
            request.deployment_floor,
            deployment,
            request.provenance,
            maximum=False,
        ),
        *funding_checks,
    )
    common = {
        "ordinal": ordinal,
        "allocations": tuple(allocations),
        "deployment": deployment,
        "unallocated_budget": budget - deployment,
        "existing_comparison_basis": request.money,
    }
    if missing:
        return Candidate(
            **common,
            status="invalid" if invalid else "incomplete",
            total=None,
            new=None,
            checks=budget_checks,
            affordability=(),
            total_stresses=(),
            new_stresses=(),
            objectives={"deployment": deployment},
            missing=tuple(missing),
            binding=tuple(item.code for item in budget_checks if item.headroom == ZERO),
        )
    for item in allocations:
        if item.refinanced_facility_id:
            del existing[item.refinanced_facility_id]
    proposed = tuple(row for row in rows if row is not None)
    try:
        total_config = _inventory(
            request,
            (*existing.values(), *proposed),
            (item.limit for item in policies if item.scope == "total"),
        )
        new_config = _inventory(
            request, proposed, (item.limit for item in policies if item.scope == "new")
        )
    except ValidationError as exc:
        return Candidate(
            **common,
            status="invalid",
            total=None,
            new=None,
            checks=budget_checks,
            affordability=(),
            total_stresses=(),
            new_stresses=(),
            objectives={"deployment": deployment},
            missing=(f"portfolio_validation:{exc.errors()[0]['msg']}",),
            binding=(),
        )
    total = analyze_portfolio(total_config).pro_forma
    new = analyze_portfolio(new_config).pro_forma
    scopes = {"total": total, "new": new}
    tags = request.existing_capital_conventions | {
        item.facility.facility_id: item.capital_convention for item in offers
    }
    stress_total = _stress_views(request, total_config)
    stress_new = (
        _stress_views(request, new_config)
        if (
            request.objective_scope == "new"
            or any(
                item.scope == "new" and item.scenario
                for item in (*policies, *request.financial_limits)
            )
        )
        else ()
    )
    stress_results = {"new": stress_new, "total": stress_total}
    stress_index = {
        (scope, item.scenario.name): item.portfolio.pro_forma
        if item.portfolio
        else None
        for scope, results in stress_results.items()
        for item in results
    }
    checks = [*budget_checks]
    for item in policies:
        view = (
            stress_index.get((item.scope, item.scenario))
            if item.scenario
            else scopes[item.scope]
        )
        checks.append(_policy_check(item, view, request))
    limits = request.financial_limits
    if request.economic_capital_budget is not None:
        limits = (
            *limits,
            FinancialLimit(
                limit_id="economic_capital_budget",
                metric="economic_capital",
                threshold=request.economic_capital_budget,
                scope=request.capital_scope,
                provenance=request.provenance,
            ),
        )
    for item in limits:
        view = (
            stress_index.get((item.scope, item.scenario))
            if item.scenario
            else scopes[item.scope]
        )
        actual, ids = None, ()
        if view is not None:
            if item.metric == "economic_capital":
                actual, ids = _capital(view, tags, request.capital_convention)
            else:
                actual = (
                    view.profitability.risk_adjusted_profit if view.facilities else ZERO
                )
            if not ids:
                ids = tuple(row.facility.facility_id for row in view.facilities)
        checks.append(
            _value_check(
                item.limit_id,
                item.metric,
                item.scope,
                item.threshold,
                actual,
                item.provenance,
                maximum=item.metric == "economic_capital",
                ids=ids,
                scenario=item.scenario,
                reason="missing_or_incompatible_financial_inputs",
            )
        )
    for name in request.required_stresses:
        view = stress_index.get(("total", name))
        checks.append(
            ConstraintCheck(
                code="required_stress_evidence",
                metric="expected_loss",
                scope="total",
                scenario=name,
                threshold=None,
                actual=view.risk.expected_loss if view else None,
                headroom=None,
                relative_headroom=None,
                status="satisfied"
                if view and view.risk.expected_loss is not None
                else "incomplete",
                facility_ids=view.risk.uncovered_facility_ids if view else (),
                provenance=request.provenance,
                reason=None
                if view and view.risk.expected_loss is not None
                else "complete_stressed_loss_unavailable",
            )
        )
    affordability = _affordability(request, rows, offers)
    objectives = _objectives(
        scopes[request.objective_scope],
        stress_results[request.objective_scope],
        deployment,
    )
    if total.risk.expected_loss is None:
        missing.extend(f"credit:{name}" for name in total.risk.uncovered_facility_ids)
        if not total.risk.uncovered_facility_ids:
            missing.append("complete_portfolio_expected_loss")
    missing.extend(
        f"constraint:{item.code}" for item in checks if item.status == "incomplete"
    )
    missing.extend(
        f"affordability:{item.borrower_id}"
        for item in affordability
        if item.status == "incomplete"
    )
    missing.extend(
        f"objective:{name}" for name in request.objectives if objectives[name] is None
    )
    constrained_stresses = set(request.required_stresses) | {
        item.scenario
        for item in (*policies, *request.financial_limits)
        if item.scenario
    }
    invalid_scenarios = sorted(
        {
            item.scenario.name
            for item in (*stress_total, *stress_new)
            if item.status == "invalid"
            and (
                item.scenario.name in constrained_stresses
                or "stressed_expected_loss" in request.objectives
            )
        }
    )
    missing.extend(f"invalid_stress:{item}" for item in invalid_scenarios)
    status = (
        "invalid"
        if invalid_scenarios
        else "infeasible"
        if any(item.status == "breached" for item in (*checks, *affordability))
        else "incomplete"
        if missing
        else "feasible"
    )
    return Candidate(
        **common,
        status=status,
        total=total,
        new=new,
        checks=tuple(checks),
        affordability=affordability,
        total_stresses=stress_total,
        new_stresses=stress_new,
        objectives=objectives,
        missing=tuple(missing),
        capital_usage={
            scope: _capital(view, tags, request.capital_convention)[0]
            for scope, view in scopes.items()
        },
        binding=tuple(item.code for item in checks if item.headroom == ZERO),
    )


def _vector(candidate, objectives):
    return tuple(
        -candidate.objectives[name] if name in MAXIMIZE else candidate.objectives[name]
        for name in objectives
    )


def _frontiers(request, candidates):
    cohorts = defaultdict(list)
    for candidate in candidates:
        if candidate.status != "feasible":
            continue
        pricing = (
            candidate.total if request.objective_scope == "total" else candidate.new
        ).profitability
        key = (
            (
                pricing.horizon_end.isoformat() if pricing.horizon_end else None,
                pricing.profit_basis,
            )
            if PRICING_OBJECTIVES.intersection(request.objectives)
            else (None, None)
        )
        cohorts[key].append(candidate)
    labels = {
        "risk_adjusted_profit": "profit_focused",
        "economic_profit": "economic_profit_focused",
        "raroc": "return_focused",
        "expected_loss": "risk_focused",
        "concentration": "diversification_focused",
        "stressed_expected_loss": "stress_resilient",
        "deployment": "deployment_focused",
    }
    for (end, basis), feasible in sorted(
        cohorts.items(), key=lambda item: (item[0][0] or "", item[0][1] or "")
    ):
        # Include deployment as a visible trade-off when the analyst permits unallocated budget.
        objectives = request.objectives
        if (
            request.deployment_floor < request.new_lending_budget
            and "deployment" not in objectives
        ):
            objectives = (*objectives, "deployment")
        entries = {}
        for candidate in feasible:
            entries.setdefault(_vector(candidate, objectives), candidate)
        vectors = nondominated_costs(entries)
        frontier = tuple(entries[vector] for vector in vectors)
        selections = []
        for i, name in enumerate(objectives):
            solution = entries[
                min(vectors, key=lambda vector: (vector[i], entries[vector].ordinal))
            ]
            selections.append(
                SelectedAllocation(
                    purpose=labels[name],
                    candidate_ordinal=solution.ordinal,
                    objective_values=solution.objectives,
                )
            )
        if request.preferences:
            ideal = tuple(
                min(vector[i] for vector in vectors) for i in range(len(objectives))
            )
            worst = tuple(
                max(vector[i] for vector in vectors) for i in range(len(objectives))
            )
            weights = tuple(
                Rational(request.preferences.get(name, ZERO)) for name in objectives
            )
            total_weight = sum(weights)

            def score(
                vector,
                weights=weights,
                ideal=ideal,
                worst=worst,
                total_weight=total_weight,
            ):
                return (
                    sum(
                        weight
                        * (Rational(value) - Rational(lo))
                        / (Rational(hi) - Rational(lo))
                        for weight, value, lo, hi in zip(
                            weights, vector, ideal, worst, strict=True
                        )
                        if hi != lo
                    )
                    / total_weight
                )

            best = min(
                vectors, key=lambda vector: (score(vector), entries[vector].ordinal)
            )
            solution = entries[best]
            cost = Rational(score(best))
            selections.append(
                SelectedAllocation(
                    purpose="balanced",
                    candidate_ordinal=solution.ordinal,
                    objective_values=solution.objectives,
                    normalized_score=Decimal(cost.numerator)
                    / Decimal(cost.denominator),
                )
            )
        yield Frontier(
            pricing_end=end,
            profit_basis=basis,
            ordinals=tuple(item.ordinal for item in frontier),
            selections=tuple(selections),
        )


def optimize_portfolio(
    request: OptimizationRequest, *, on_candidate: Callable[[Candidate, int, int], None] | None = None
) -> OptimizationResult:
    """Enumerate and screen an explicitly bounded commitment grid."""
    with localcontext() as context:
        context.prec = 60
        context.rounding = ROUND_HALF_EVEN
        offers = tuple(
            sorted(request.opportunities, key=lambda item: item.opportunity_id)
        )
        grid_size = prod(item.count for item in offers)
        pruning = Counter()
        policies = _policies(request)
        existing = analyze_portfolio(
            _inventory(
                request,
                request.portfolio.facilities,
                (
                    item.limit
                    for item in policies
                    if item.scenario is None and item.scope == "total"
                ),
            )
        ).pro_forma
        grid = iter(_grid(request, offers, pruning))
        rows = []
        for number, vector in enumerate(islice(grid, request.evaluation_limit), 1):
            candidate = _evaluate(request, offers, vector, number, policies)
            if on_candidate is not None:
                on_candidate(candidate, number, min(grid_size, request.evaluation_limit))
            rows.append(candidate)
        candidates = tuple(rows)
        # Allow the search to account for trailing impossible subtrees. If a further
        # valid vector exists, it and its unvisited successors remain unevaluated.
        if len(candidates) == request.evaluation_limit:
            next(grid, None)
        safely_pruned = sum(pruning.values())
        unvisited = grid_size - len(candidates) - safely_pruned
        status_counts = Counter(item.status for item in candidates)
        failures = Counter(
            f"{check.code}@{check.scenario}" if check.scenario else check.code
            for item in candidates
            for check in item.checks
            if check.status == "breached"
        )
        failures.update(
            "borrower_affordability"
            for item in candidates
            for check in item.affordability
            if check.status == "breached"
        )
        missing = Counter(reason for item in candidates for reason in set(item.missing))
        indicative = {}
        for item in candidates:
            for check in item.checks:
                if check.status != "breached":
                    continue
                key = f"{check.code}@{check.scenario}" if check.scenario else check.code
                extra = check.indicative_additional_exposure
                if check.metric == "economic_capital" and check.headroom is not None:
                    extra = -check.headroom
                if extra is not None:
                    indicative[key] = min(indicative.get(key, extra), extra)
        unavoidable_budget_gap = (
            sum((item.amount(0) for item in offers), ZERO) - request.new_lending_budget
        )
        if unavoidable_budget_gap > ZERO:
            indicative["lending_budget"] = unavoidable_budget_gap
        objectives = request.objectives
        if (
            request.deployment_floor < request.new_lending_budget
            and "deployment" not in objectives
        ):
            objectives = (*objectives, "deployment")
        return OptimizationResult(
            request=request,
            existing=existing,
            candidates=candidates,
            search=SearchCoverage(
                grid_size=grid_size,
                evaluated=len(candidates),
                safely_pruned=safely_pruned,
                unevaluated=unvisited,
                evaluated_share=Decimal(len(candidates)) / grid_size,
                accounted_for_share=Decimal(len(candidates) + safely_pruned)
                / grid_size,
                truncated=bool(unvisited),
                pruning_reasons={key: count for key, count in pruning.items() if count},
            ),
            status_counts={
                status: status_counts[status]
                for status in ("feasible", "infeasible", "incomplete", "invalid")
            },
            frontiers=tuple(_frontiers(request, candidates)),
            objective_directions={
                name: "maximize" if name in MAXIMIZE else "minimize"
                for name in objectives
            },
            failed_checks=dict(sorted(failures.items())),
            missing_evidence=dict(sorted(missing.items())),
            indicative_additional=dict(sorted(indicative.items())),
        )
