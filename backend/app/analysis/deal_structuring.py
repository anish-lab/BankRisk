"""Bounded, explainable search over corporate loan structures."""

from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, DecimalException, localcontext
from fractions import Fraction
from itertools import combinations
from math import prod
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from backend.app.analysis.credit import ExistingDebtSchedule
from backend.app.analysis.credit_risk import (
    CollateralInput,
    MultiPeriodEclResult,
    PdBasis,
    compute_collateral_recovery,
    multi_period_expected_loss,
)
from backend.app.analysis.forecast import ONE, ZERO, Amount, Input, anniversary
from backend.app.analysis.forecast_scenarios import ScenarioResult
from backend.app.analysis.loan_pricing import (
    BankEconomicsInput,
    LoanProfitabilityResult,
    evaluate_loan_profitability,
)
from backend.app.analysis.loan_structuring import (
    AffordabilityResult,
    Frequency,
    LoanSchedule,
    LoanStructure,
    LoanTerms,
    assess_loan_affordability,
    build_amortization_schedule,
)
from backend.app.schemas.catalog import Contract, Text

MAX_EVALUATIONS = 1_000
MAX_SCENARIOS = 12
CandidateStatus = Literal["feasible", "infeasible", "incomplete", "invalid"]
Objective = Literal["borrower_cost", "raroc", "dscr_headroom", "ecl", "maturity_share"]
OBJECTIVES: tuple[Objective, ...] = (
    "borrower_cost",
    "raroc",
    "dscr_headroom",
    "ecl",
    "maturity_share",
)
MAXIMIZE = {"raroc", "dscr_headroom"}


class GridRange(Contract):
    """Inclusive exact range. Omit step to fix the value."""

    start: Amount = Field(ge=0)
    stop: Amount | None = Field(default=None, ge=0)
    step: Amount | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_range(self):
        # Bound input precision independently of grid cardinality and the Decimal context.
        for value in (self.start, self.stop, self.step):
            if value is not None and (
                value.adjusted() > 24 or value.as_tuple().exponent < -18
            ):
                raise ValueError(
                    "Grid amounts support up to 25 integer and 18 fractional digits"
                )
        if self.stop is None:
            if self.step is not None:
                raise ValueError("A fixed value must omit step")
        elif (
            self.stop < self.start
            or self.step is None
            or (Fraction(self.stop) - Fraction(self.start)) % Fraction(self.step)
        ):
            raise ValueError(
                "An inclusive range requires a positive step landing on stop"
            )
        return self

    @property
    def size(self) -> int:
        if self.stop is None:
            return 1
        assert self.step is not None
        return (
            int((Fraction(self.stop) - Fraction(self.start)) / Fraction(self.step)) + 1
        )

    def at(self, index: int) -> Decimal:
        return self.start if self.step is None else self.start + index * self.step


class DealGrid(Contract):
    principal: GridRange
    rate: GridRange
    tenure_months: GridRange
    frequencies: tuple[Frequency, ...] = Field(
        default=("annual",), min_length=1, max_length=4
    )
    structures: tuple[LoanStructure, ...] = Field(
        default=("equal_principal",),
        min_length=1,
        max_length=3,
    )
    grace_periods: GridRange = GridRange(start=0)
    upfront_fee: GridRange = GridRange(start=0)
    annual_commitment_fee: GridRange = GridRange(start=0)
    collateral_share: GridRange | None = None

    @model_validator(mode="after")
    def validate_terms(self):
        if self.principal.start <= ZERO:
            raise ValueError("Principal must be positive")
        for axis, low, high in (
            (self.tenure_months, 1, 360),
            (self.grace_periods, 0, 359),
        ):
            end = axis.stop if axis.stop is not None else axis.start
            if (
                axis.start < low
                or end > high
                or any(
                    value != int(value) for value in (axis.start, end, axis.step or ONE)
                )
            ):
                raise ValueError(
                    "Tenure and grace ranges require whole contractual periods within bounds"
                )
        share = self.collateral_share
        if (
            share is not None
            and (share.stop if share.stop is not None else share.start) > ONE
        ):
            raise ValueError("Collateral allocation share must be between zero and one")
        if len(set(self.frequencies)) != len(self.frequencies) or len(
            set(self.structures)
        ) != len(self.structures):
            raise ValueError("Frequency and structure choices must be unique")
        return self

    def candidates(self, limit: int):
        # Mixed-radix unranking avoids materializing a large Cartesian product.
        axes = self._axes()
        sizes = tuple(
            axis.size if isinstance(axis, GridRange) else len(axis) for axis in axes
        )
        for ordinal in range(min(prod(sizes), limit)):
            position, values = ordinal, []
            for axis, size in reversed(tuple(zip(axes, sizes, strict=True))):
                position, index = divmod(position, size)
                value = axis.at(index) if isinstance(axis, GridRange) else axis[index]
                values.append(value)
            yield tuple(reversed(values))

    @property
    def size(self) -> int:
        return prod(
            axis.size if isinstance(axis, GridRange) else len(axis)
            for axis in self._axes()
        )

    def _axes(self):
        return (
            self.principal,
            self.rate,
            self.tenure_months,
            self.frequencies,
            self.structures,
            self.grace_periods,
            self.upfront_fee,
            self.annual_commitment_fee,
            self.collateral_share or (None,),
        )


class BorrowerConstraints(Contract):
    minimum_net_funding: Amount = Field(ge=0)
    maximum_requested_facility: Amount = Field(gt=0)
    min_dscr: Amount = Field(default=Decimal("1.25"), ge=0)
    min_interest_coverage: Amount = Field(default=Decimal("2.50"), ge=0)
    max_debt_to_ebitda: Amount = Field(default=Decimal("3.50"), ge=0)
    min_operating_cash: Amount = Field(default=ZERO, ge=0)
    required_scenarios: tuple[Text, ...] = ()
    require_adverse: bool = False
    allow_cfads_proxy: bool = True

    @model_validator(mode="after")
    def validate_funding(self):
        if self.minimum_net_funding > self.maximum_requested_facility:
            raise ValueError(
                "Net funding requirement exceeds maximum requested principal"
            )
        if len(set(self.required_scenarios)) != len(self.required_scenarios):
            raise ValueError("Required scenario names must be distinct")
        return self


class BankConstraints(Contract):
    methodology: Text
    min_raroc: Amount | None = None
    min_economic_profit: Amount | None = None
    max_ecl: Amount | None = Field(default=None, ge=0)
    max_exposure: Amount | None = Field(default=None, gt=0)
    min_collateral_coverage: Amount | None = Field(default=None, ge=0, le=1)
    min_rate: Amount | None = Field(default=None, ge=0)
    max_rate: Amount | None = Field(default=None, ge=0)
    max_tenure_months: int | None = Field(default=None, ge=1, le=360)
    maturity_principal_share_cap: Amount | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def validate_rate_bounds(self):
        if (
            self.min_rate is not None
            and self.max_rate is not None
            and self.min_rate > self.max_rate
        ):
            raise ValueError("Minimum policy rate exceeds the maximum")
        return self


class RiskCurve(Contract):
    methodology: Text
    provenance: Literal["sourced", "illustrative"]
    pd_values: tuple[Amount, ...] = Field(min_length=1, max_length=30)
    pd_basis: PdBasis = "conditional_hazard"
    lgd_values: tuple[Amount, ...] = Field(default=(), max_length=30)

    @model_validator(mode="after")
    def validate_risk(self):
        if any(not ZERO <= item <= ONE for item in (*self.pd_values, *self.lgd_values)):
            raise ValueError("PD and LGD must be in [0, 1]")
        if self.pd_basis == "marginal" and sum(map(Fraction, self.pd_values)) > 1:
            raise ValueError("Marginal PDs must sum to at most one")
        if (
            self.pd_basis == "cumulative"
            and tuple(sorted(self.pd_values)) != self.pd_values
        ):
            raise ValueError("Cumulative PD must be nondecreasing")
        return self


class DealSearch(Contract):
    grid: DealGrid
    origination_date: date
    monetary_quantum: Amount = Decimal("0.01")
    amount_unit: Text
    assumptions: Text
    borrower: BorrowerConstraints
    bank: BankConstraints
    scenarios: tuple[ScenarioResult, ...] = Field(default=(), max_length=MAX_SCENARIOS)
    existing_debt: ExistingDebtSchedule | None = None
    # Scenario-specific overrides: a value for one scenario does not apply to another.
    explicit_cfads: dict[str, dict[date, Input]] = Field(default_factory=dict)
    risk: RiskCurve | None = None
    economics: BankEconomicsInput | None = None
    collateral: CollateralInput | None = None
    # False/unknown blocks overlays. Existing-debt cash flows stay in the baseline.
    forecast_excludes_facility: bool | None = None
    unresolved_inputs: tuple[Text, ...] = ()
    weights: dict[Objective, Amount] | None = None
    evaluation_limit: int = Field(default=100, ge=1, le=MAX_EVALUATIONS)

    @model_validator(mode="after")
    def validate_context(self):
        if len({item.scenario.name for item in self.scenarios}) != len(self.scenarios):
            raise ValueError("Scenario names must be distinct")
        if len(self.scenarios) and any(
            item.forecast.basis != self.scenarios[0].forecast.basis
            for item in self.scenarios
        ):
            raise ValueError("Scenarios must share a reporting basis and currency")
        if self.weights is not None and (
            not any(weight > ZERO for weight in self.weights.values())
            or any(weight < ZERO for weight in self.weights.values())
        ):
            raise ValueError(
                "Preference weights must be nonnegative with at least one positive weight"
            )
        if not Decimal("0.000000000000000001") <= self.monetary_quantum <= ONE or (
            self.monetary_quantum.normalize().as_tuple().digits != (1,)
        ):
            raise ValueError(
                "Monetary quantum must be a power of ten between 1e-18 and 1"
            )
        if self.origination_date.year > 9969:
            raise ValueError("Origination date must allow up to 30 annual periods")
        return self


class ConstraintCheck(Contract):
    name: str
    actual: Amount | None
    limit: Amount
    relation: Literal["minimum", "maximum"]
    headroom: Amount | None
    status: Literal["pass", "fail", "unavailable"]
    context: str | None = None


class DealCandidate(Contract):
    ordinal: int
    status: CandidateStatus
    terms: LoanTerms | None = None
    collateral_share: Amount | None = None
    net_funding: Amount | None = None
    funding_status: Literal["full", "partial", "none"] | None = None
    borrower_cost: Amount | None = None
    maturity_share: Amount | None = None
    schedule: LoanSchedule | None = None
    affordability: tuple[AffordabilityResult, ...] = ()
    risk: MultiPeriodEclResult | None = None
    profitability: LoanProfitabilityResult | None = None
    checks: tuple[ConstraintCheck, ...] = ()
    missing: tuple[str, ...] = ()
    invalid_reason: str | None = None
    objectives: dict[Objective, Amount] = Field(default_factory=dict)


class DealAlternative(Contract):
    purpose: Literal["borrower_cost", "bank_return", "risk", "balanced"]
    candidate_ordinal: int
    trade_offs: dict[Objective, Amount]
    binding_constraints: tuple[str, ...]
    scenario_names: tuple[str, ...]


class DealSearchResult(Contract):
    inputs: DealSearch
    candidates: tuple[DealCandidate, ...]
    total_search_space: int
    evaluated: int
    evaluation_limit: int
    coverage: Amount
    truncated: bool
    counts: dict[CandidateStatus, int]
    rejection_counts: dict[str, int]
    missing_counts: dict[str, int]
    frontier: tuple[int, ...]
    frontier_size: int
    alternatives: tuple[DealAlternative, ...]
    scope: str = "Evaluated discrete grid only. Illustrative decision support, never credit approval."


def _check(name, actual, limit, relation="minimum", context=None) -> ConstraintCheck:
    headroom = (
        None
        if actual is None
        else (actual - limit if relation == "minimum" else limit - actual)
    )
    return ConstraintCheck(
        name=name,
        actual=actual,
        limit=limit,
        relation=relation,
        headroom=headroom,
        status="unavailable"
        if headroom is None
        else "fail"
        if headroom < ZERO
        else "pass",
        context=context,
    )


def _affordability(
    request: DealSearch,
    schedule: LoanSchedule,
    missing: set[str],
) -> tuple[tuple[AffordabilityResult, ...], list[ConstraintCheck]]:
    policy = request.borrower
    scenarios = request.scenarios
    names = {item.scenario.name for item in scenarios}
    missing.update(
        f"required_scenario:{name}" for name in set(policy.required_scenarios) - names
    )
    if not any(item.scenario.kind == "base" for item in scenarios):
        missing.add("base_forecast")
    if policy.require_adverse and not any(
        item.scenario.kind == "pessimistic" for item in scenarios
    ):
        missing.add("required_adverse_scenario")
    if request.forecast_excludes_facility is not True:
        missing.add("forecast_exclusion_of_facility_not_confirmed")
        return (), []
    n = len(schedule.annual_summary)
    debt = request.existing_debt
    usable_debt = (
        None
        if debt is None
        else debt.model_copy(
            update={
                leg: {
                    end: entry
                    for end, entry in getattr(debt, leg).items()
                    if entry.status != "provisional" and entry.value >= ZERO
                }
                for leg in (
                    "principal_repayments",
                    "interest_payments",
                    "lease_obligations",
                )
            }
        )
    )
    results, checks = [], []
    for item in scenarios:
        name = item.scenario.name
        years = item.forecast.years[:n]
        funding = item.funding.years[:n]
        origin = schedule.terms.origination_date
        if (
            item.forecast.opening_end != origin
            or len(years) != len(funding)
            or any(
                year.end != fund.end or year.end != anniversary(origin, i)
                for i, (year, fund) in enumerate(zip(years, funding, strict=True), 1)
            )
        ):
            missing.add(f"unaligned_forecast:{name}")
            continue
        if len(years) < n:
            missing.add(f"uncovered_loan_years:{name}")
        if any(year.status != "complete" for year in years):
            missing.add(f"incomplete_forecast:{name}")
        if any(
            assumption.status == "provisional"
            for year in years
            for assumption in year.assumptions.values()
        ) or any(
            value.status == "provisional" for value in item.forecast.opening.values()
        ):
            missing.add(f"provisional_forecast_inputs:{name}")
        covered = item.model_copy(
            update={
                "forecast": item.forecast.model_copy(update={"years": years}),
                "funding": item.funding.model_copy(update={"years": funding}),
            }
        )
        cfads = request.explicit_cfads.get(name, {})
        result = assess_loan_affordability(
            schedule,
            (covered,),
            usable_debt,
            min_dscr=policy.min_dscr,
            min_interest_coverage=policy.min_interest_coverage,
            max_debt_to_ebitda=policy.max_debt_to_ebitda,
            min_operating_cash=policy.min_operating_cash,
            explicit_cfads=cfads,
            carry_forward_proposed_cash=True,
        )
        results.append(result)
        for row in result.years:
            context = f"{name}:{row.end.isoformat()}"
            if row.existing_debt_service is None:
                missing.add(f"existing_debt_schedule:{context}")
            if debt is not None and any(
                leg[row.end].status == "provisional" or leg[row.end].value < ZERO
                for leg in (
                    debt.principal_repayments,
                    debt.interest_payments,
                    {}
                    if debt.leases_already_in_principal_or_interest
                    else debt.lease_obligations,
                )
                if row.end in leg
            ):
                missing.add(f"unusable_existing_debt_schedule:{context}")
            provisional_cfads = (
                row.end in cfads and cfads[row.end].status == "provisional"
            )
            if provisional_cfads:
                missing.add(f"provisional_explicit_cfads:{context}")
            dscr = (
                row.dscr
                if not provisional_cfads
                and (policy.allow_cfads_proxy or not row.cfads_is_proxy)
                else None
            )
            checks.extend(
                (
                    _check("dscr", dscr, policy.min_dscr, context=context),
                    _check(
                        "interest_coverage",
                        row.interest_coverage,
                        policy.min_interest_coverage,
                        context=context,
                    ),
                    _check(
                        "leverage",
                        row.post_loan_debt_to_ebitda_proxy,
                        policy.max_debt_to_ebitda,
                        "maximum",
                        context,
                    ),
                    _check(
                        "cash_buffer",
                        row.cash_after_proposed_service,
                        policy.min_operating_cash,
                        context=context,
                    ),
                )
            )
    return tuple(results), checks


def _risk_and_pricing(request: DealSearch, schedule: LoanSchedule, share, missing):
    econ, risk = request.economics, request.risk
    exposures = tuple(year.opening_principal for year in schedule.annual_summary)
    n = len(exposures)
    pd_values = risk.pd_values if risk is not None else econ.pd_values if econ else ()
    lgd_values = (
        risk.lgd_values if risk is not None else econ.lgd_values if econ else ()
    )
    basis = (
        risk.pd_basis
        if risk is not None
        else econ.pd_basis
        if econ
        else "conditional_hazard"
    )
    if risk is None:
        missing.add("documented_risk_provenance")
    if econ is None:
        missing.add("bank_economics")
    elif any(
        isinstance(value, Input) and value.status == "provisional" for _, value in econ
    ):
        missing.add("provisional_bank_inputs")
    coverage = None
    if request.collateral is not None:
        collateral = request.collateral
        if any(
            isinstance(value, Input) and value.status == "provisional"
            for _, value in collateral
        ):
            missing.add("provisional_collateral")
        if share is not None:
            collateral = collateral.model_copy(
                update={
                    "market_value": collateral.market_value.model_copy(
                        update={
                            "value": collateral.market_value.value * share,
                        }
                    ),
                }
            )
        recoveries = tuple(
            compute_collateral_recovery(ead, collateral) for ead in exposures
        )
        coverage = recoveries[0].capped_recovery / schedule.terms.principal
        if share is not None or not lgd_values:
            # Zero remaining exposure implies zero loss regardless of LGD.
            lgd_values = tuple(
                row.implied_lgd if row.implied_lgd is not None else ZERO
                for row in recoveries
            )
    elif share is not None:
        missing.add("collateral_allocation_without_collateral")
    if len(pd_values) < n:
        missing.add("pd_horizon")
    if len(lgd_values) < n:
        missing.add("lgd_horizon")
    if len(pd_values) < n or len(lgd_values) < n:
        return None, None, coverage
    ecl = multi_period_expected_loss(
        exposures=exposures,
        pd_values=pd_values[:n],
        pd_basis=basis,
        lgd_values=lgd_values[:n],
        discount_rates=(econ.discount_rate.value,) * n
        if econ and econ.discount_rate
        else None,
    )
    profitability = (
        None
        if econ is None
        else evaluate_loan_profitability(
            schedule,
            econ.model_copy(
                update={
                    "pd_values": pd_values[:n],
                    "pd_basis": basis,
                    "lgd_values": lgd_values[:n],
                }
            ),
        )
    )
    return ecl, profitability, coverage


def _evaluate(request: DealSearch, ordinal: int, values: tuple) -> DealCandidate:
    principal, rate, tenure, frequency, structure, grace, fee, annual_fee, share = (
        values
    )
    terms = None
    try:
        terms = LoanTerms(
            principal=principal,
            annual_interest_rate=rate,
            tenure_months=int(tenure),
            frequency=frequency,
            structure=structure,
            grace_periods=int(grace),
            origination_date=request.origination_date,
            upfront_fee=fee,
            annual_commitment_fee=annual_fee,
            monetary_quantum=request.monetary_quantum,
        )
        if fee >= principal:
            raise ValueError("Upfront fee must leave positive net proceeds")
        if any(
            value % request.monetary_quantum for value in (principal, fee, annual_fee)
        ):
            raise ValueError("Principal and fees must align with monetary quantum")
        schedule = build_amortization_schedule(terms)
        missing = set(request.unresolved_inputs)
        if terms.tenure_months % 12:
            missing.add("stub_year_bank_economics_not_prorated")
        affordability, checks = _affordability(request, schedule, missing)
        risk, profit, coverage = _risk_and_pricing(request, schedule, share, missing)
    except ValidationError as exc:
        reason = "; ".join(error["msg"] for error in exc.errors(include_input=False))
        return DealCandidate(
            ordinal=ordinal,
            status="invalid",
            terms=terms,
            collateral_share=share,
            invalid_reason=reason,
        )
    except (ValueError, DecimalException) as exc:
        return DealCandidate(
            ordinal=ordinal,
            status="invalid",
            terms=terms,
            collateral_share=share,
            invalid_reason=str(exc),
        )

    borrower, bank = request.borrower, request.bank
    funding = principal - fee
    cost = schedule.total_interest + schedule.total_fees
    maturity_share = schedule.annual_summary[-1].principal / principal
    checks.extend(
        (
            _check("minimum_funding", funding, borrower.minimum_net_funding),
            _check(
                "requested_facility",
                principal,
                borrower.maximum_requested_facility,
                "maximum",
            ),
        )
    )
    raroc = profit.raroc if profit else None
    economic_profit = profit.total_economic_profit if profit else None
    ecl = risk.total_undiscounted_el if risk else None
    full_year_bank_basis = terms.tenure_months % 12 == 0
    for name, actual, limit, relation in (
        (
            "min_raroc",
            raroc if full_year_bank_basis else None,
            bank.min_raroc,
            "minimum",
        ),
        (
            "min_economic_profit",
            economic_profit if full_year_bank_basis else None,
            bank.min_economic_profit,
            "minimum",
        ),
        ("max_ecl", ecl if full_year_bank_basis else None, bank.max_ecl, "maximum"),
        ("max_exposure", principal, bank.max_exposure, "maximum"),
        ("min_collateral_coverage", coverage, bank.min_collateral_coverage, "minimum"),
        ("min_rate", rate, bank.min_rate, "minimum"),
        ("max_rate", rate, bank.max_rate, "maximum"),
        ("max_tenure", tenure, bank.max_tenure_months, "maximum"),
        (
            "max_maturity_share",
            maturity_share,
            bank.maturity_principal_share_cap,
            "maximum",
        ),
    ):
        if limit is not None:
            checks.append(_check(name, actual, limit, relation))
    dscr_headroom = min(
        (
            check.headroom
            for check in checks
            if check.name == "dscr" and check.headroom is not None
        ),
        default=None,
    )
    objectives = {
        name: value
        for name, value in zip(
            OBJECTIVES,
            (cost, raroc, dscr_headroom, ecl, maturity_share),
            strict=True,
        )
        if value is not None
    }
    missing.update(check.name for check in checks if check.status == "unavailable")
    missing.update(set(OBJECTIVES) - objectives.keys())
    if economic_profit is None:
        missing.add("economic_profit")
    failed = any(check.status == "fail" for check in checks)
    return DealCandidate(
        ordinal=ordinal,
        status="infeasible" if failed else "incomplete" if missing else "feasible",
        terms=terms,
        collateral_share=share,
        net_funding=funding,
        funding_status="full" if funding >= borrower.minimum_net_funding else "partial",
        borrower_cost=cost,
        maturity_share=maturity_share,
        schedule=schedule,
        affordability=affordability,
        risk=risk,
        profitability=profit,
        checks=tuple(checks),
        missing=tuple(sorted(missing)),
        objectives=objectives,
    )


def _vector(candidate: DealCandidate) -> tuple[Decimal, ...]:
    return tuple(
        -candidate.objectives[name] if name in MAXIMIZE else candidate.objectives[name]
        for name in OBJECTIVES
    )


def _frontier(candidates: Iterable[DealCandidate]) -> tuple[DealCandidate, ...]:
    # One representative for each objective vector, chosen in enumeration order.
    entries = {}
    for candidate in candidates:
        if candidate.status == "feasible":
            entries.setdefault(_vector(candidate), candidate)
    return tuple(entries[vector] for vector in nondominated_costs(entries))


def nondominated_costs(
    vectors: Iterable[tuple[Decimal, ...]],
) -> tuple[tuple[Decimal, ...], ...]:
    """Keep the first occurrence of each nondominated vector of minimization objectives."""
    vectors = tuple(dict.fromkeys(vectors))
    dominated = set()
    for left, right in combinations(vectors, 2):
        if all(x <= y for x, y in zip(left, right, strict=True)):
            dominated.add(right)
        elif all(x >= y for x, y in zip(left, right, strict=True)):
            dominated.add(left)
    return tuple(vector for vector in vectors if vector not in dominated)


def _alternatives(
    frontier: tuple[DealCandidate, ...], weights
) -> tuple[DealAlternative, ...]:
    if not frontier:
        return ()
    best = tuple(
        min(candidate.objectives[name] for candidate in frontier) for name in OBJECTIVES
    )
    worst = tuple(
        max(candidate.objectives[name] for candidate in frontier) for name in OBJECTIVES
    )
    ideal = dict(
        zip(
            OBJECTIVES,
            (
                hi if name in MAXIMIZE else lo
                for name, lo, hi in zip(OBJECTIVES, best, worst, strict=True)
            ),
            strict=True,
        )
    )
    selections = [
        (
            "borrower_cost",
            min(frontier, key=lambda c: (c.objectives["borrower_cost"], c.ordinal)),
        ),
        (
            "bank_return",
            min(frontier, key=lambda c: (-c.objectives["raroc"], c.ordinal)),
        ),
        (
            "risk",
            min(
                frontier,
                key=lambda c: (
                    c.objectives["ecl"],
                    c.objectives["maturity_share"],
                    c.ordinal,
                ),
            ),
        ),
    ]
    if weights:

        def score(candidate):
            return sum(
                (
                    Fraction(weights.get(name, ZERO))
                    * Fraction(abs(candidate.objectives[name] - ideal[name]))
                    / Fraction(hi - lo)
                    for name, lo, hi in zip(OBJECTIVES, best, worst, strict=True)
                    if hi != lo
                ),
                Fraction(0),
            )

        selections.append(
            ("balanced", min(frontier, key=lambda c: (score(c), c.ordinal)))
        )
    return tuple(
        DealAlternative(
            purpose=purpose,
            candidate_ordinal=candidate.ordinal,
            trade_offs={
                name: ideal[name] - candidate.objectives[name]
                if name in MAXIMIZE
                else candidate.objectives[name] - ideal[name]
                for name in OBJECTIVES
            },
            binding_constraints=tuple(
                sorted(
                    {check.name for check in candidate.checks if check.headroom == ZERO}
                )
            ),
            scenario_names=tuple(
                result.years[0].scenario_name
                for result in candidate.affordability
                if result.years
            ),
        )
        for purpose, candidate in selections
    )


def evaluate_deal(
    request: DealSearch,
    terms: LoanTerms,
    *,
    collateral_share: Amount | None = None,
) -> DealCandidate:
    """Evaluate one proposal against the same hard constraints as a grid point."""
    if (
        terms.origination_date != request.origination_date
        or terms.monetary_quantum != request.monetary_quantum
    ):
        raise ValueError(
            "Deal terms must match the assessment date and monetary quantum"
        )
    return evaluate_deal_point(
        request,
        (
            terms.principal,
            terms.annual_interest_rate,
            terms.tenure_months,
            terms.frequency,
            terms.structure,
            terms.grace_periods,
            terms.upfront_fee,
            terms.annual_commitment_fee,
            collateral_share,
        ),
    )


def evaluate_deal_point(
    request: DealSearch, values: tuple, *, ordinal: int = 1
) -> DealCandidate:
    """Evaluate one grid point, preserving diagnostics for incompatible terms."""
    if values[-1] is not None and not ZERO <= values[-1] <= ONE:
        raise ValueError("Collateral allocation share must be between zero and one")
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        return _evaluate(request, ordinal, values)


def search_deals(
    request: DealSearch,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> DealSearchResult:
    """Evaluate a deterministic prefix of the discrete grid and select feasible trade-offs."""
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        total = request.grid.size
        budget = min(total, request.evaluation_limit)
        candidates = []
        for ordinal, values in enumerate(
            request.grid.candidates(request.evaluation_limit), 1
        ):
            candidates.append(_evaluate(request, ordinal, values))
            if progress is not None:
                progress(ordinal, budget)
        frontier = _frontier(candidates)
        counts = Counter(candidate.status for candidate in candidates)
        rejections = Counter(
            reason
            for candidate in candidates
            for reason in {
                check.name for check in candidate.checks if check.status == "fail"
            }
            | ({candidate.invalid_reason} if candidate.invalid_reason else set())
        )
        missing = Counter(
            reason for candidate in candidates for reason in candidate.missing
        )
        return DealSearchResult(
            inputs=request,
            candidates=candidates,
            total_search_space=total,
            evaluated=len(candidates),
            evaluation_limit=request.evaluation_limit,
            coverage=Decimal(len(candidates)) / total,
            truncated=len(candidates) < total,
            counts={
                status: counts[status]
                for status in ("feasible", "infeasible", "incomplete", "invalid")
            },
            rejection_counts=dict(sorted(rejections.items())),
            missing_counts=dict(sorted(missing.items())),
            frontier=tuple(candidate.ordinal for candidate in frontier),
            frontier_size=len(frontier),
            alternatives=_alternatives(frontier, request.weights),
        )
