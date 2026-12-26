"""Deterministic constraint diagnostics and bounded counterfactual deal review."""

from collections import Counter
from collections.abc import Callable
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from itertools import combinations
from math import prod
from typing import Literal

from pydantic import Field, ValidationInfo, field_validator, model_validator

from backend.app.analysis.deal_structuring import (
    MAX_EVALUATIONS,
    ConstraintCheck,
    DealCandidate,
    DealGrid,
    DealSearch,
    GridRange,
    evaluate_deal,
    evaluate_deal_point,
)
from backend.app.analysis.forecast import (
    ZERO,
    Amount,
    HistoricalInputs,
    Input,
    anniversary,
)
from backend.app.analysis.forecast_scenarios import compare_scenarios
from backend.app.analysis.loan_structuring import LoanTerms
from backend.app.schemas.catalog import Contract, Text

Lever = Literal[
    "principal",
    "annual_interest_rate",
    "tenure_months",
    "frequency",
    "structure",
    "grace_periods",
    "upfront_fee",
    "annual_commitment_fee",
    "collateral_share",
]
LEVER_NAMES: tuple[Lever, ...] = (
    "principal",
    "annual_interest_rate",
    "tenure_months",
    "frequency",
    "structure",
    "grace_periods",
    "upfront_fee",
    "annual_commitment_fee",
    "collateral_share",
)
OperationalAssumption = Literal[
    "revenue_growth",
    "operating_margin_before_depreciation",
    "receivable_days",
    "inventory_days",
    "payable_days",
    "capex_share",
]
BORROWER_CHECKS = ("dscr", "interest_coverage", "leverage", "cash_buffer")
BANK_CHECKS = ("min_raroc", "min_economic_profit", "max_ecl")


class OperationalCase(Contract):
    """Absolute, explicitly hypothetical forecast assumptions, keyed by scenario and year."""

    name: Text
    rationale: Text
    overrides: dict[str, dict[date, dict[OperationalAssumption, Input]]] = Field(
        default_factory=dict
    )
    opening_equity: Input | None = None

    @model_validator(mode="after")
    def validate_assumptions(self):
        entries = [
            item
            for years in self.overrides.values()
            for inputs in years.values()
            for item in inputs.values()
        ]
        if not entries and self.opening_equity is None:
            raise ValueError(
                "Supply operating changes or a funded opening equity contribution"
            )
        if self.opening_equity is not None:
            if self.opening_equity.value <= ZERO:
                raise ValueError("Opening equity contribution must be positive")
            entries.append(self.opening_equity)
        if any(item.source != "manual" for item in entries):
            raise ValueError("Operational changes require explicit manual provenance")
        return self


class AdvisorRequest(Contract):
    assessment: DealSearch
    original_terms: LoanTerms
    original_collateral_share: Amount | None = Field(default=None, ge=0, le=1)
    # These are replacement choices, not an instruction to change every grid axis.
    permitted: DealGrid | None = None
    locked: tuple[Lever, ...] = ()
    max_changes: int = Field(default=1, ge=1, le=len(LEVER_NAMES))
    evaluation_limit: int = Field(default=100, ge=1, le=MAX_EVALUATIONS)
    change_costs: dict[Lever, Amount] | None = None
    operational_cases: tuple[OperationalCase, ...] = Field(default=(), max_length=12)

    @model_validator(mode="after")
    def validate_preferences(self):
        if self.change_costs is not None and any(
            cost <= ZERO for cost in self.change_costs.values()
        ):
            raise ValueError("Supplied change costs must be positive")
        if len({case.name for case in self.operational_cases}) != len(
            self.operational_cases
        ):
            raise ValueError("Operational case names must be unique")
        return self


class ConstraintDiagnostic(Contract):
    check: ConstraintCheck
    scenario: str | None
    period_end: date | None
    absolute_shortfall: Amount | None
    relative_shortfall: Amount | None
    evidence: dict[str, Amount | None]
    missing: tuple[str, ...]
    unavailable_reason: str | None = None
    potentially_adjustable: bool


class IsolatedRequirement(Contract):
    constraint: str
    context: str | None = None
    action: str
    amount: Amount | None
    unit: str
    methodology: str


class InformationRequest(Contract):
    code: str
    evidence_requested: str
    why_it_matters: str
    blocks: tuple[str, ...]
    contexts: tuple[str, ...]
    blocked_checks: int


class LeverChange(Contract):
    lever: Lever
    original: str | Amount | None
    revised: str | Amount | None
    normalized_distance: Amount

    @field_validator("original", "revised", mode="before")
    @classmethod
    def parse_numeric_lever(cls, value, info: ValidationInfo):
        if info.data.get("lever") not in {"frequency", "structure"} and isinstance(
            value, str
        ):
            return Decimal(value)
        return value


class Counterfactual(Contract):
    candidate: DealCandidate
    changes: tuple[LeverChange, ...] = ()
    change_cost: Amount | None = None
    resolved: tuple[str, ...]
    remaining_failed: tuple[str, ...]
    newly_failed: tuple[str, ...]
    remaining_unavailable: tuple[str, ...]
    newly_unavailable: tuple[str, ...]
    combined_net_funding: Amount | None
    original_funding_requirement: Amount
    origination_equity_financing_cash_flow: Amount | None = None
    operational_case: OperationalCase | None = None
    revised_assessment: DealSearch | None = None


class AdvisorResult(Contract):
    request: AdvisorRequest
    original: DealCandidate
    diagnostics: tuple[ConstraintDiagnostic, ...]
    isolated_requirements: tuple[IsolatedRequirement, ...]
    information_requests: tuple[InformationRequest, ...]
    deal_alternatives: tuple[Counterfactual, ...]
    operational_alternatives: tuple[Counterfactual, ...]
    feasible_deal_order: tuple[int, ...]
    total_alternatives: int
    evaluated: int
    coverage: Amount
    truncated: bool
    scope: str = "Illustrative isolated requirements and evaluated alternatives; no lending decision."


def _context(check: ConstraintCheck) -> tuple[str | None, date | None]:
    if check.context is None:
        return None, None
    scenario, end = check.context.rsplit(":", 1)
    return scenario, date.fromisoformat(end)


def _checks_for_advice(
    assessment: DealSearch, candidate: DealCandidate
) -> tuple[ConstraintCheck, ...]:
    if candidate.schedule is None:
        return candidate.checks
    policy = assessment.borrower
    names = {item.scenario.name for item in assessment.scenarios} | set(
        policy.required_scenarios
    )
    if not any(item.scenario.kind == "base" for item in assessment.scenarios):
        names.add("Required base forecast")
    if policy.require_adverse and not any(
        item.scenario.kind == "pessimistic" for item in assessment.scenarios
    ):
        names.add("Required adverse forecast")
    observed = {(check.name, check.context) for check in candidate.checks}
    absent = []
    for name in sorted(names):
        for year in candidate.schedule.annual_summary:
            end = anniversary(
                candidate.schedule.terms.origination_date, year.year_index
            )
            context = f"{name}:{end.isoformat()}"
            for key, bound, relation in (
                ("dscr", policy.min_dscr, "minimum"),
                ("interest_coverage", policy.min_interest_coverage, "minimum"),
                ("leverage", policy.max_debt_to_ebitda, "maximum"),
                ("cash_buffer", policy.min_operating_cash, "minimum"),
            ):
                if (key, context) not in observed:
                    absent.append(
                        ConstraintCheck(
                            name=key,
                            actual=None,
                            limit=bound,
                            relation=relation,
                            headroom=None,
                            status="unavailable",
                            context=context,
                        )
                    )
    return candidate.checks + tuple(absent)


def _evidence(assessment: DealSearch, deal: DealCandidate, check: ConstraintCheck):
    scenario, end = _context(check)
    if scenario is None:
        profitability = deal.profitability
        return {
            "net_loan_proceeds": deal.net_funding,
            "initial_exposure": deal.terms.principal if deal.terms else None,
            "annualized_raroc": profitability.raroc if profitability else None,
            "economic_profit": profitability.total_economic_profit
            if profitability
            else None,
            "profit_after_applicable_tax": profitability.total_risk_adjusted_profit
            if profitability
            else None,
            "allocated_capital_years": profitability.total_allocated_capital
            if profitability
            else None,
            "undiscounted_lifetime_ecl": deal.risk.total_undiscounted_el
            if deal.risk
            else None,
        }
    for result in deal.affordability:
        for row in result.years:
            if row.scenario_name == scenario and row.end == end:
                break
        else:
            continue
        break
    else:
        return {}
    forecast = next(
        item.forecast for item in assessment.scenarios if item.scenario.name == scenario
    )
    year = next(item for item in forecast.years if item.end == end)
    index = forecast.years.index(year)
    opening = deal.schedule.annual_summary[index]
    debt = assessment.existing_debt
    existing_interest = debt.interest_payments.get(end) if debt else None
    interest = (
        None
        if existing_interest is None
        or existing_interest.value < ZERO
        or existing_interest.status == "provisional"
        else existing_interest.value + row.proposed_interest
    )
    ebit = year.income_statement["operating_profit"]
    depreciation = year.income_statement["depreciation"]
    baseline_debt = year.balance_sheet["debt"]
    return {
        "cfads": row.cfads_amount,
        "combined_debt_service": row.combined_debt_service,
        "ebit": ebit,
        "combined_interest": interest,
        "ebitda_proxy": None
        if ebit is None or depreciation is None
        else ebit + depreciation,
        "closing_debt": None
        if baseline_debt is None
        else baseline_debt + opening.closing_principal,
        "closing_cash_after_service": row.cash_after_proposed_service,
    }


_INFO = {
    "principal_repayments": (
        "Contractual principal repayments by fiscal year, with maturity and amortization schedules.",
        "Separates gross debt service from net borrowing.",
        ("dscr",),
    ),
    "interest_payments": (
        "Contractual interest obligations by fiscal year and rate reset assumptions.",
        "Supports combined debt service and interest coverage.",
        ("dscr", "interest_coverage"),
    ),
    "lease_obligations": (
        "Lease service by fiscal year and reconciliation to the debt schedule.",
        "Identifies separate lease obligations without counting included leases twice.",
        ("dscr",),
    ),
    "forecast": (
        "Basis-aligned linked statements and a funding forecast through contractual maturity; identify the proposed facility separately.",
        "Establishes the period, cash and operating inputs required to evaluate repayment capacity.",
        BORROWER_CHECKS,
    ),
    "cfads": (
        "Annual scenario-specific CFADS bridge and its financial statement or forecast support.",
        "Makes the debt service denominator comparable to supported cash available for debt service.",
        ("dscr",),
    ),
    "pd": (
        "Approved PD assessment or rating methodology with its mapping and full-horizon probability curve.",
        "Supports a defensible default probability basis and lifetime loss.",
        BANK_CHECKS,
    ),
    "lgd": (
        "Documented LGD or eligible collateral recoveries, lien priority, haircuts, costs and timing.",
        "Supports loss severity and the lender return after expected loss.",
        BANK_CHECKS,
    ),
    "collateral": (
        "Valuation date, independent appraisal, enforceability, ranking and recovery cost evidence.",
        "Supports effective pledged recovery and any coverage limit.",
        ("min_collateral_coverage", *BANK_CHECKS),
    ),
    "economics": (
        "Funding, operating cost, tax and economic-capital assumptions with their reporting basis.",
        "Supports risk-adjusted profitability and capital allocation.",
        ("min_raroc", "min_economic_profit"),
    ),
    "stub": (
        "Supported stub-year exposure, loss and capital weighting.",
        "Full-year lender economics cannot establish stub-year thresholds.",
        BANK_CHECKS,
    ),
    "other": (
        "Source statements, contractual terms or approved assumptions for the unresolved item.",
        "Missing or unsupported evidence prevents a conclusive assessment.",
        (),
    ),
}


def _information(
    assessment: DealSearch, candidate: DealCandidate
) -> tuple[InformationRequest, ...]:
    requests: dict[str, set[str]] = {}

    def ask(code, context):
        requests.setdefault(code, set()).add(context)

    debt = assessment.existing_debt
    for item in candidate.missing:
        code, _, context = item.partition(":")
        if (
            code in {"existing_debt_schedule", "unusable_existing_debt_schedule"}
            and ":" in context
        ):
            try:
                end = date.fromisoformat(context.rsplit(":", 1)[1])
            except ValueError:
                ask("other", item)
                continue
            for leg in (
                "principal_repayments",
                "interest_payments",
                "lease_obligations",
            ):
                if (
                    leg == "lease_obligations"
                    and debt
                    and debt.leases_already_in_principal_or_interest
                ):
                    continue
                entry = getattr(debt, leg).get(end) if debt else None
                if entry is None or entry.status == "provisional" or entry.value < ZERO:
                    ask(leg, context)
        elif code == "actual_existing_debt_and_leases":
            for leg in (
                "principal_repayments",
                "interest_payments",
                "lease_obligations",
            ):
                ask(leg, item)
        elif code in {
            "actual_pd",
            "actual_rating",
            "pd_horizon",
            "documented_risk_provenance",
        }:
            ask("pd", item)
        elif code in {"actual_lgd", "lgd_horizon"}:
            ask("lgd", item)
        elif "collateral" in code:
            ask("collateral", item)
        elif "forecast" in code or code.startswith(("required_", "uncovered_")):
            ask("forecast", item)
        elif code in {
            "bank_economics",
            "provisional_bank_inputs",
            "economic_profit",
            "raroc",
        }:
            ask("economics", item)
        elif code == "stub_year_bank_economics_not_prorated":
            ask("stub", item)
        elif "cfads" in code:
            ask("cfads", item)
        elif code not in (*BORROWER_CHECKS, *BANK_CHECKS, "dscr_headroom", "ecl"):
            ask("other", item)
    checks = _checks_for_advice(assessment, candidate)
    for check in checks:
        if check.status != "unavailable":
            continue
        related = {
            code
            for code, (_, _, blocks) in _INFO.items()
            if check.name in blocks and code in requests
        }
        if not related:
            code = {"dscr": "cfads", "min_collateral_coverage": "collateral"}.get(
                check.name, "forecast" if check.context else "other"
            )
            ask(code, check.context or check.name)
    unavailable = Counter(
        check.name for check in checks if check.status == "unavailable"
    )
    output = []
    for code, contexts in requests.items():
        document, purpose, blocks = _INFO[code]
        output.append(
            InformationRequest(
                code=code,
                evidence_requested=document,
                why_it_matters=purpose,
                blocks=blocks,
                contexts=tuple(sorted(contexts)),
                blocked_checks=sum(unavailable[name] for name in blocks),
            )
        )
    return tuple(sorted(output, key=lambda item: (-item.blocked_checks, item.code)))


def _diagnostics(assessment, original, information):
    adjustable = {
        *BORROWER_CHECKS,
        *BANK_CHECKS,
        "minimum_funding",
        "requested_facility",
        "max_exposure",
        "min_rate",
        "max_rate",
        "max_tenure",
        "max_maturity_share",
        "min_collateral_coverage",
    }
    rows = []
    for check in _checks_for_advice(assessment, original):
        if check.status == "pass":
            continue
        scenario, end = _context(check)
        gap = None if check.headroom is None else -check.headroom
        gaps = (
            tuple(
                item.code
                for item in information
                if check.name in item.blocks
                and (
                    check.context is None
                    or check.context in item.contexts
                    or item.code in {"forecast", "cfads"}
                )
            )
            if check.status == "unavailable"
            else ()
        )
        evidence = _evidence(assessment, original, check)
        reason = None
        if check.status == "unavailable":
            denominator = {
                "dscr": "combined_debt_service",
                "interest_coverage": "combined_interest",
                "leverage": "ebitda_proxy",
                "min_raroc": "allocated_capital_years",
            }.get(check.name)
            value = evidence.get(denominator) if denominator is not None else None
            if value is not None and value <= ZERO:
                reason = f"{denominator} must be positive for an interpretable ratio"
            elif check.context and not evidence:
                reason = "Required scenario or aligned forecast year is unavailable"
            else:
                reason = "Calculation inputs or supported methodology are unavailable"
        rows.append(
            ConstraintDiagnostic(
                check=check,
                scenario=scenario,
                period_end=end,
                absolute_shortfall=gap,
                relative_shortfall=gap / abs(check.limit)
                if gap is not None and check.limit
                else None,
                evidence=evidence,
                missing=gaps,
                unavailable_reason=reason,
                potentially_adjustable=check.name in adjustable,
            )
        )
    return tuple(rows)


def _requirements(diagnostics, alternatives, unit):
    requirements = []
    for diagnostic in diagnostics:
        check, gap, values = (
            diagnostic.check,
            diagnostic.absolute_shortfall,
            diagnostic.evidence,
        )
        if gap is None:
            continue

        def record(action, amount, methodology, units=unit, check=check):
            requirements.append(
                IsolatedRequirement(
                    constraint=check.name,
                    context=check.context,
                    action=action,
                    amount=amount,
                    unit=units,
                    methodology=methodology,
                )
            )

        if check.name == "dscr":
            service, cfads = values["combined_debt_service"], values["cfads"]
            if service is not None and service > ZERO and cfads is not None:
                record(
                    "additional_cfads",
                    check.limit * service - cfads,
                    "Target DSCR × positive debt service less current CFADS.",
                )
                if check.limit > ZERO and cfads > ZERO:
                    record(
                        "debt_service_reduction",
                        service - cfads / check.limit,
                        "Current service less positive CFADS divided by target DSCR.",
                    )
        elif check.name == "interest_coverage":
            interest, ebit = values["combined_interest"], values["ebit"]
            if interest is not None and interest > ZERO and ebit is not None:
                record(
                    "additional_ebit",
                    check.limit * interest - ebit,
                    "Target coverage × positive combined interest less current EBIT.",
                )
        elif check.name == "leverage":
            debt, ebitda = values["closing_debt"], values["ebitda_proxy"]
            if debt is not None and ebitda is not None and ebitda > ZERO:
                record(
                    "debt_reduction",
                    debt - check.limit * ebitda,
                    "Closing debt less permitted leverage × positive EBITDA proxy.",
                )
                if check.limit > ZERO:
                    record(
                        "additional_ebitda",
                        debt / check.limit - ebitda,
                        "Debt divided by maximum leverage less current EBITDA proxy.",
                    )
        elif check.name == "cash_buffer":
            record(
                "additional_closing_cash",
                gap,
                "Cash floor less modeled closing cash after service.",
            )
        elif (
            check.name == "min_collateral_coverage"
            and values["initial_exposure"] is not None
        ):
            record(
                "additional_effective_collateral",
                gap * values["initial_exposure"],
                "Coverage gap × opening exposure; requires documented eligible net recovery.",
            )
        elif check.name == "max_ecl":
            record(
                "required_ecl_reduction",
                gap,
                "Lifetime undiscounted ECL less limit; requires economic evidence, not a PD or LGD edit.",
            )
        elif check.name in {"min_raroc", "min_economic_profit"}:
            uplift = gap
            if check.name == "min_raroc":
                capital = values["allocated_capital_years"]
                uplift = None if capital is None or capital <= ZERO else gap * capital
                rates = [
                    alt.candidate.terms.annual_interest_rate
                    for alt in alternatives
                    if len(alt.changes) == 1
                    and alt.changes[0].lever == "annual_interest_rate"
                    and any(
                        c.name == "min_raroc" and c.status == "pass"
                        for c in alt.candidate.checks
                    )
                ]
                record(
                    "tested_rate_meeting_raroc",
                    min(rates, default=None),
                    "Lowest evaluated rate-only replacement meeting RAROC; other constraints and untested rates are separate.",
                    "rate fraction",
                )
            if uplift is not None:
                record(
                    "required_net_funding_or_operating_cost_savings",
                    uplift,
                    "Required aggregate profit uplift after applicable lender tax with capital and other inputs fixed. Pre-tax cost savings depend on timing and tax.",
                )
    return tuple(requirements)


def _point(request: AdvisorRequest) -> tuple:
    return tuple(
        request.original_collateral_share
        if lever == "collateral_share"
        else getattr(request.original_terms, lever)
        for lever in LEVER_NAMES
    )


def _replacement_axes(request: AdvisorRequest, initial: tuple):
    grid = request.permitted
    if grid is None:
        return {}
    axes = (
        grid.principal,
        grid.rate,
        grid.tenure_months,
        grid.frequencies,
        grid.structures,
        grid.grace_periods,
        grid.upfront_fee,
        grid.annual_commitment_fee,
        grid.collateral_share or (None,),
    )
    output = {}
    for index, axis in enumerate(axes):
        if LEVER_NAMES[index] in request.locked:
            continue
        old = initial[index]
        if isinstance(axis, GridRange):
            size = axis.size
            skip = None
            if old is not None:
                if axis.step is None and old == axis.start:
                    skip = 0
                elif axis.step is not None:
                    offset = (Fraction(old) - Fraction(axis.start)) / Fraction(
                        axis.step
                    )
                    if offset.denominator == 1 and 0 <= offset < size:
                        skip = int(offset)
            if size > int(skip is not None):
                endpoint = axis.stop if axis.stop is not None else axis.start
                width = (
                    None
                    if old is None
                    else max(abs(axis.start - old), abs(endpoint - old))
                )
                output[index] = (axis, size - int(skip is not None), skip, width)
        elif choices := tuple(
            value for value in axis if value != old and value is not None
        ):
            output[index] = (choices, len(choices), None, None)
    return output


def _point_for(initial, axes, subset, position):
    values, changes = list(initial), []
    for index in reversed(subset):
        axis, size, skip, width = axes[index]
        position, offset = divmod(position, size)
        if skip is not None and offset >= skip:
            offset += 1
        value = axis.at(offset) if isinstance(axis, GridRange) else axis[offset]
        values[index] = value
        distance = Decimal(1) if width is None else abs(value - initial[index]) / width
        changes.append(
            LeverChange(
                lever=LEVER_NAMES[index],
                original=initial[index],
                revised=value,
                normalized_distance=distance,
            )
        )
    return tuple(values), tuple(reversed(changes))


def _fingerprint(check: ConstraintCheck) -> str:
    return check.name if check.context is None else f"{check.name}@{check.context}"


def _compare(request, original, revised, changes=(), case=None, context=None):
    before = {
        _fingerprint(row): row.status
        for row in _checks_for_advice(request.assessment, original)
    }
    after = {
        _fingerprint(row): row.status
        for row in _checks_for_advice(context or request.assessment, revised)
    }
    # A retired loan year or unavailable check is not evidence that a breach was cleared.
    resolved = tuple(
        sorted(
            key
            for key, state in before.items()
            if state != "pass" and after.get(key) == "pass"
        )
    )
    remaining = tuple(
        sorted(
            key
            for key, state in after.items()
            if state == "fail" and before.get(key) == "fail"
        )
    )
    newly = tuple(
        sorted(
            key
            for key, state in after.items()
            if state == "fail" and before.get(key) != "fail"
        )
    )
    unavailable = tuple(
        sorted(
            {key for key, state in after.items() if state == "unavailable"}
            | {
                key
                for key, state in before.items()
                if state != "pass" and key not in after
            }
        )
    )
    costs = request.change_costs
    cost = (
        None
        if costs is None or not changes
        else sum(
            (costs[item.lever] * item.normalized_distance for item in changes),
            ZERO,
        )
    )
    contribution = case.opening_equity.value if case and case.opening_equity else ZERO
    return Counterfactual(
        candidate=revised,
        changes=changes,
        change_cost=cost,
        resolved=resolved,
        remaining_failed=remaining,
        newly_failed=newly,
        remaining_unavailable=unavailable,
        newly_unavailable=tuple(
            key for key in unavailable if before.get(key) != "unavailable"
        ),
        combined_net_funding=None
        if revised.net_funding is None
        else revised.net_funding + contribution,
        original_funding_requirement=request.assessment.borrower.minimum_net_funding,
        origination_equity_financing_cash_flow=contribution
        if context is not None and case is not None and case.opening_equity is not None
        else None,
        operational_case=case,
        revised_assessment=context,
    )


def _pro_forma_case(assessment: DealSearch, case: OperationalCase) -> DealSearch:
    names = {item.scenario.name for item in assessment.scenarios}
    if set(case.overrides) - names or not names:
        raise ValueError(
            "Operational changes must reference supplied forecast scenarios"
        )
    if assessment.forecast_excludes_facility is not True:
        raise ValueError(
            "Confirm that operating forecasts exclude the proposed facility"
        )
    revised, explicit_cfads = [], dict(assessment.explicit_cfads)
    contribution = case.opening_equity
    for item in assessment.scenarios:
        base = item.forecast
        overrides = case.overrides.get(item.scenario.name, {})
        if set(overrides) - {year.end for year in base.years}:
            raise ValueError(
                "Operational changes must reference actual forecast year ends"
            )
        if not overrides and contribution is None:
            revised.append(item)
            continue
        observed = {
            key: value
            for key, value in base.opening.items()
            if value.source == "observed"
        }
        manual = {
            key: value
            for key, value in base.opening.items()
            if value.source == "manual"
        }
        suggestions: dict[str, Input] = {}
        annual = []
        for year in base.years:
            changed = overrides.get(year.end, {})
            row = dict(changed)
            for key, value in year.assumptions.items():
                if key in changed:
                    continue
                if value.source == "manual":
                    row[key] = value
                elif value.source == "historical_suggestion":
                    if key in suggestions and suggestions[key] != value:
                        raise ValueError(
                            "Forecast uses inconsistent historical suggestions"
                        )
                    suggestions[key] = value
                else:
                    raise ValueError("Unsupported forecast assumption provenance")
            annual.append(row)
        scenario = item.scenario.model_copy(
            update={"annual": tuple(annual), "use_suggestions": bool(suggestions)}
        )
        if contribution is not None:
            for name in ("cash", "total_assets", "total_equity"):
                opening = base.opening.get(name)
                if opening is None or opening.status == "provisional":
                    raise ValueError(
                        f"Opening equity requires a supported {name} balance"
                    )
                manual[name] = contribution.model_copy(
                    update={
                        "value": opening.value + contribution.value,
                        "methodology": f"Pro forma {name}: original opening + explicit funding. {contribution.methodology}",
                    }
                )
        history = HistoricalInputs(
            basis=base.basis,
            end=base.opening_end,
            opening=observed,
            suggestions=suggestions,
            unavailable={},
        )
        # A suggestion used in one year must not silently fill a different missing year.
        if any(
            set(suggestions)
            - (year.assumptions.keys() | overrides.get(year.end, {}).keys())
            for year in base.years
        ):
            raise ValueError(
                "Forecast cannot be reproduced without filling missing assumptions"
            )
        (rerun,) = compare_scenarios(
            history,
            (scenario,),
            opening_overrides=manual,
            monetary_quantum=base.monetary_quantum,
            minimum_cash=tuple(year.minimum_cash for year in item.funding.years),
        )
        revised.append(rerun)
        if overrides:
            # The original external CFADS assumptions do not describe the changed operations.
            explicit_cfads.pop(item.scenario.name, None)
    borrower = assessment.borrower
    if contribution is not None:
        borrower = borrower.model_copy(
            update={
                "minimum_net_funding": max(
                    ZERO, borrower.minimum_net_funding - contribution.value
                ),
            }
        )
    return assessment.model_copy(
        update={
            "scenarios": tuple(revised),
            "borrower": borrower,
            "explicit_cfads": explicit_cfads,
        }
    )


def _feasible_order(alternatives, weighted):
    eligible = [
        index
        for index, alt in enumerate(alternatives)
        if alt.candidate.status == "feasible"
    ]
    if weighted:
        return tuple(
            sorted(eligible, key=lambda index: (alternatives[index].change_cost, index))
        )
    vectors = {
        index: tuple(
            {
                change.lever: change.normalized_distance
                for change in alternatives[index].changes
            }.get(lever, ZERO)
            for lever in LEVER_NAMES
        )
        for index in eligible
    }
    dominated = set()
    for left, right in combinations(eligible, 2):
        x, y = vectors[left], vectors[right]
        if x != y and all(a <= b for a, b in zip(x, y, strict=True)):
            dominated.add(right)
        elif x != y and all(a >= b for a, b in zip(x, y, strict=True)):
            dominated.add(left)
    return tuple(index for index in eligible if index not in dominated)


def validate_change_costs(request: AdvisorRequest) -> None:
    axes = _replacement_axes(request, _point(request))
    if request.change_costs is not None and any(
        LEVER_NAMES[index] not in request.change_costs for index in axes
    ):
        raise ValueError(
            "Weighted search requires an explicit cost for each permitted unlocked lever"
        )


def advise_credit(
    request: AdvisorRequest,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> AdvisorResult:
    """Re-evaluate bounded changes separately from isolated constraint arithmetic."""
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        assessment = request.assessment
        original = evaluate_deal(
            assessment,
            request.original_terms,
            collateral_share=request.original_collateral_share,
        )
        initial = _point(request)
        axes = _replacement_axes(request, initial)
        validate_change_costs(request)
        subsets = [
            (subset, prod(axes[index][1] for index in subset))
            for size in range(1, min(request.max_changes, len(axes)) + 1)
            for subset in combinations(axes, size)
        ]
        total = sum(count for _, count in subsets) + len(request.operational_cases)
        budget = min(total, request.evaluation_limit)
        operational = []
        for case in request.operational_cases[: request.evaluation_limit]:
            try:
                context = _pro_forma_case(assessment, case)
                revised = evaluate_deal(
                    context,
                    request.original_terms,
                    collateral_share=request.original_collateral_share,
                )
            except ValueError as exc:
                context = None
                revised = DealCandidate(
                    ordinal=1, status="invalid", invalid_reason=str(exc)
                )
            operational.append(
                _compare(request, original, revised, case=case, context=context)
            )
            if progress is not None:
                progress(len(operational), budget)
        remaining = request.evaluation_limit - len(operational)
        alternatives = []
        for subset, count in subsets:
            for position in range(min(count, remaining)):
                values, changes = _point_for(initial, axes, subset, position)
                revised = evaluate_deal_point(
                    assessment, values, ordinal=len(alternatives) + 1
                )
                alternatives.append(_compare(request, original, revised, changes))
                if progress is not None:
                    progress(len(operational) + len(alternatives), budget)
                remaining -= 1
            if not remaining:
                break
        evaluated = len(alternatives) + len(operational)
        information = _information(assessment, original)
        diagnostics = _diagnostics(assessment, original, information)
        return AdvisorResult(
            request=request,
            original=original,
            diagnostics=diagnostics,
            isolated_requirements=_requirements(
                diagnostics, alternatives, assessment.amount_unit
            ),
            information_requests=information,
            deal_alternatives=tuple(alternatives),
            operational_alternatives=tuple(operational),
            feasible_deal_order=_feasible_order(
                alternatives, request.change_costs is not None
            ),
            total_alternatives=total,
            evaluated=evaluated,
            coverage=Decimal(evaluated) / total if total else Decimal(1),
            truncated=evaluated < total,
        )
