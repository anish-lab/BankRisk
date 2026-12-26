"""Bounded financing comparison on an explicitly facility-excluding forecast."""

from collections import Counter
from collections.abc import Callable
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, DecimalException, localcontext
from itertools import combinations
from math import prod
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from backend.app.analysis.credit import assess_debt_servicing
from backend.app.analysis.credit_risk import MultiPeriodEclResult
from backend.app.analysis.deal_structuring import (
    MAX_EVALUATIONS,
    CandidateStatus,
    ConstraintCheck,
    DealSearch,
    GridRange,
    _check,
    evaluate_deal,
)
from backend.app.analysis.forecast import (
    ONE,
    ZERO,
    Amount,
    Input,
    add,
    anniversary,
    subtract,
)
from backend.app.analysis.loan_pricing import LoanProfitabilityResult
from backend.app.analysis.loan_structuring import (
    PAYMENTS_PER_YEAR,
    Frequency,
    LoanSchedule,
    LoanTerms,
    build_amortization_schedule,
    debt_service_ratios,
)
from backend.app.analysis.valuation import WaccInputs, WaccResult, compute_wacc
from backend.app.schemas.catalog import Contract, Text

Instrument = Literal["loan", "bond", "equity"]
INSTRUMENTS: tuple[Instrument, ...] = ("loan", "bond", "equity")
Objective = Literal["dilution", "leverage", "cash_buffer"]
OBJECTIVES: tuple[Objective, ...] = ("dilution", "leverage", "cash_buffer")
BANK_CHECKS = {
    "min_raroc",
    "min_economic_profit",
    "max_ecl",
    "max_exposure",
    "min_collateral_coverage",
    "min_rate",
    "max_rate",
    "max_tenure",
    "max_maturity_share",
}


class FundingRequirement(Contract):
    net_amount: Amount = Field(gt=0)
    date: date
    currency: Text
    amount_unit: Text
    purpose: Text
    comparison_years: int = Field(ge=1, le=5)
    permitted: tuple[Instrument, ...] = Field(min_length=1, max_length=3)
    eligibility: dict[Instrument, Literal["eligible", "ineligible", "unconfirmed"]] = (
        Field(default_factory=dict)
    )
    methodology: Text

    @model_validator(mode="after")
    def validate_context(self):
        if len(set(self.permitted)) != len(self.permitted):
            raise ValueError("Permitted instruments must be distinct")
        return self


class BondQuote(Contract):
    issue_price: Input  # fraction of par
    coupon_rate: Input
    frequency: Frequency
    maturity_months: int = Field(ge=1, le=360)
    issuance_cost: Input
    repayment: Literal["interest_only_bullet", "equal_principal"] = (
        "interest_only_bullet"
    )

    @model_validator(mode="after")
    def validate_terms(self):
        if (
            self.issue_price.value <= ZERO
            or min(self.coupon_rate.value, self.issuance_cost.value) < ZERO
        ):
            raise ValueError(
                "Bond price must be positive, and coupon and costs must be nonnegative"
            )
        if self.maturity_months % (12 // PAYMENTS_PER_YEAR[self.frequency]):
            raise ValueError("Bond maturity must be a whole number of coupon periods")
        return self


class EquityQuote(Contract):
    issuance_cost: Input
    pre_money: Input | None = None
    existing_shares: Input | None = None
    issue_price_per_share: Input | None = None
    required_return: Input | None = None

    @model_validator(mode="after")
    def validate_terms(self):
        if self.issuance_cost.value < ZERO or (
            self.required_return is not None and self.required_return.value < ZERO
        ):
            raise ValueError(
                "Equity issuance costs and required return must be nonnegative"
            )
        if any(
            item is not None and item.value <= ZERO
            for item in (
                self.pre_money,
                self.existing_shares,
                self.issue_price_per_share,
            )
        ):
            raise ValueError(
                "Equity valuation, share count and issue price must be positive"
            )
        return self


class AllocationGrid(Contract):
    notional: Amount = Field(gt=0)
    loan: GridRange = GridRange(start=0)
    bond: GridRange = GridRange(start=0)
    equity: GridRange = GridRange(start=0)

    @model_validator(mode="after")
    def check_ranges(self):
        for axis in self.axes():
            if (axis.stop if axis.stop is not None else axis.start) > ONE:
                raise ValueError("Allocation weights must be in [0, 1]")
        return self

    def axes(self) -> tuple[GridRange, ...]:
        return self.loan, self.bond, self.equity


class FinancingRequest(Contract):
    requirement: FundingRequirement
    assessment: DealSearch
    allocation: AllocationGrid
    loan_template: LoanTerms | None = None
    loan_collateral_share: Amount | None = Field(default=None, ge=0, le=1)
    bond_quote: BondQuote | None = None
    equity_quote: EquityQuote | None = None
    discount_rate: Input | None = None
    tax_treatment: Literal["no_incremental_tax_effect", "model_from_forecast"] = (
        "no_incremental_tax_effect"
    )
    wacc_tax_rate: Input | None = None
    max_dilution: Amount | None = Field(default=None, ge=0, le=1)
    max_maturity_concentration: Amount | None = Field(default=None, ge=0, le=1)
    weights: dict[Objective, Amount] | None = None
    evaluation_limit: int = Field(default=100, ge=1, le=MAX_EVALUATIONS)

    @model_validator(mode="after")
    def validate_context(self):
        requirement, assessment = self.requirement, self.assessment
        if (
            requirement.date != assessment.origination_date
            or requirement.amount_unit != assessment.amount_unit
            or any(
                item.forecast.basis.currency != requirement.currency
                for item in assessment.scenarios
            )
        ):
            raise ValueError(
                "Funding date, currency and unit must match the assessment basis"
            )
        if self.discount_rate is not None and self.discount_rate.value < ZERO:
            raise ValueError("Discount rate must be nonnegative")
        if (
            self.wacc_tax_rate is not None
            and not ZERO <= self.wacc_tax_rate.value <= ONE
        ):
            raise ValueError("WACC tax rate must be within [0, 1]")
        if self.weights is not None and (
            any(weight < ZERO for weight in self.weights.values())
            or not any(weight > ZERO for weight in self.weights.values())
        ):
            raise ValueError(
                "Preferences require nonnegative weights with at least one positive weight"
            )
        return self


class DebtIssue(Contract):
    instrument: Literal["loan", "bond"]
    schedule: LoanSchedule
    gross_proceeds: Amount
    issuance_cost: Amount
    net_proceeds: Amount
    contractual_outflows: Amount
    financing_cost: Amount
    effective_annual_yield: Amount | None


class EquityIssue(Contract):
    gross_proceeds: Amount
    issuance_cost: Amount
    net_proceeds: Amount
    pre_money: Amount | None
    post_money: Amount | None
    new_shares: Amount | None
    dilution: Amount | None
    required_return: Amount | None
    indicative_annual_equity_charge: Amount | None


class FinancingYear(Contract):
    scenario: str
    end: date
    principal_paid: Amount
    interest_paid: Amount
    recurring_fees: Amount
    issue_adjustment_amortization: Amount
    incremental_tax_savings: Amount | None
    terminal_new_debt_face: Amount
    new_debt_carrying: Amount
    income_statement: dict[str, Amount | None]
    balance_sheet: dict[str, Amount | None]
    cash_flow: dict[str, Amount | None]
    reconciliations: dict[str, Amount | None]
    annual_refinancing_gap: Amount | None


class BankLegEvaluation(Contract):
    profitability: LoanProfitabilityResult | None
    risk: MultiPeriodEclResult | None
    checks: tuple[ConstraintCheck, ...]
    missing: tuple[str, ...]


class FinancingCandidate(Contract):
    ordinal: int
    allocation: dict[Instrument, Amount]
    status: CandidateStatus
    loan: DebtIssue | None = None
    bond: DebtIssue | None = None
    equity: EquityIssue | None = None
    bank_evaluation: BankLegEvaluation | None = None
    gross_raised: Amount | None = None
    net_usable_proceeds: Amount | None = None
    funding_coverage: Amount | None = None
    new_debt_at_origination: Amount | None = None
    contributed_equity_at_origination: Amount | None = None
    total_debt_outflows: Amount | None = None
    total_contractual_financing_outflows: Amount | None = None
    debt_financing_cost: Amount | None = None
    effective_annual_borrowing_cost: Amount | None = None
    residual_debt_at_comparison_end: Amount | None = None
    pv_debt_outflows_including_residual: Amount | None = None
    maturity_concentration: Amount | None = None
    dilution: Amount | None = None
    wacc: WaccResult | None = None
    years: tuple[FinancingYear, ...] = ()
    checks: tuple[ConstraintCheck, ...] = ()
    missing: tuple[str, ...] = ()
    invalid_reason: str | None = None
    objectives: dict[Objective, Amount] = Field(default_factory=dict)


class FinancingAlternative(Contract):
    purpose: Literal[
        "lowest_debt_cost",
        "lowest_dilution",
        "lowest_leverage",
        "strongest_cash_buffer",
        "balanced",
    ]
    candidate_ordinal: int
    binding_constraints: tuple[str, ...]
    objective_gaps: dict[Objective, Amount]


class FinancingResult(Contract):
    inputs: FinancingRequest
    candidates: tuple[FinancingCandidate, ...]
    evaluated: int
    total_search_space: int
    coverage: Amount
    truncated: bool
    counts: dict[CandidateStatus, int]
    frontier: tuple[int, ...]
    alternatives: tuple[FinancingAlternative, ...]
    scope: str = "Illustrative results for the tested allocation grid; market access is not assured."


def _payments(schedule: LoanSchedule):
    months = 12 // PAYMENTS_PER_YEAR[schedule.terms.frequency]
    return tuple((row.period * months, row.total_debt_service) for row in schedule.rows)


def _pv(payments, monthly_factor):
    return sum((amount / monthly_factor**month for month, amount in payments), ZERO)


def _yield(net: Decimal, payments: tuple) -> Decimal | None:
    """Solve positive contractual debt service against net origination proceeds."""
    if net <= ZERO or not any(amount > ZERO for _, amount in payments):
        return None
    if sum((amount for _, amount in payments), ZERO) == net:
        return ZERO
    low, high = Decimal("0.1"), Decimal(4)
    if _pv(payments, low) < net or _pv(payments, high) > net:
        return None
    for _ in range(96):
        mid = (low + high) / 2
        if _pv(payments, mid) > net:
            low = mid
        else:
            high = mid
    return ((low + high) / 2) ** 12 - ONE


def _debt_issue(instrument, schedule, gross, costs) -> DebtIssue:
    net = gross - costs
    if net <= ZERO:
        raise ValueError(f"{instrument} issuance costs must leave positive proceeds")
    payments = _payments(schedule)
    outflows = sum((flow for _, flow in payments), ZERO)
    return DebtIssue(
        instrument=instrument,
        schedule=schedule,
        gross_proceeds=gross,
        issuance_cost=costs,
        net_proceeds=net,
        contractual_outflows=outflows,
        financing_cost=outflows - net,
        effective_annual_yield=_yield(net, payments),
    )


def _equity(quote: EquityQuote, gross: Decimal, missing: set[str]) -> EquityIssue:
    net = gross - quote.issuance_cost.value
    if net <= ZERO:
        raise ValueError("Equity issuance costs must leave positive proceeds")
    shares = quote.existing_shares.value if quote.existing_shares else None
    price = quote.issue_price_per_share.value if quote.issue_price_per_share else None
    pre_money = quote.pre_money.value if quote.pre_money else None
    if shares is not None and price is not None:
        if pre_money is not None and pre_money != shares * price:
            raise ValueError(
                "Issue price, existing shares and pre-money equity valuation disagree"
            )
        pre_money = shares * price
    if pre_money is None:
        missing.add("pre_money_valuation_or_ownership_basis")
    post_money = None if pre_money is None else pre_money + gross
    if price is None and pre_money is not None and shares is not None:
        new_shares = gross * shares / pre_money
    else:
        new_shares = None if price is None else gross / price
    required_return = quote.required_return.value if quote.required_return else None
    return EquityIssue(
        gross_proceeds=gross,
        issuance_cost=quote.issuance_cost.value,
        net_proceeds=net,
        pre_money=pre_money,
        post_money=post_money,
        new_shares=new_shares,
        dilution=None if post_money is None else gross / post_money,
        required_return=required_return,
        indicative_annual_equity_charge=None
        if required_return is None
        else gross * required_return,
    )


def _annual(issues, year: int, quantum):
    principal = interest = fees = face = carrying = amortized = opening_carrying = ZERO
    for issue in issues:
        terms = issue.schedule.terms
        if year > len(issue.schedule.annual_summary):
            continue
        row = issue.schedule.annual_summary[year - 1]
        term = terms.tenure_months
        adjustment = terms.principal - issue.net_proceeds
        recognized_before = (adjustment * (year - 1) * 12 / term).quantize(quantum)
        recognized = (adjustment * min(year * 12, term) / term).quantize(quantum)
        debt = row.closing_principal - adjustment + recognized
        if debt < ZERO:
            raise ValueError(
                "Straight-line issue adjustment exceeds contractual debt balance"
            )
        opening_carrying += row.opening_principal - adjustment + recognized_before
        carrying += debt
        face += row.closing_principal
        principal += row.principal
        interest += row.interest
        fees += row.fees
        amortized += recognized - recognized_before
    return principal, interest, fees, amortized, face, carrying, opening_carrying


def _check_or_inapplicable(
    name, actual, limit, relation, context, zero_denominator=False
):
    if zero_denominator:
        return ConstraintCheck(
            name=name,
            actual=None,
            limit=limit,
            relation=relation,
            headroom=None,
            status="pass",
            context=context,
        )
    return _check(name, actual, limit, relation, context)


def _lender(request, terms, missing):
    assessment = request.assessment
    bank = evaluate_deal(
        assessment, terms, collateral_share=request.loan_collateral_share
    )
    if bank.status == "invalid":
        raise ValueError(bank.invalid_reason or "Bank loan evaluation failed")
    unresolved = []
    for key in bank.missing:
        if key in BANK_CHECKS or key in {
            "documented_risk_provenance",
            "bank_economics",
            "provisional_bank_inputs",
            "provisional_collateral",
            "collateral_allocation_without_collateral",
            "pd_horizon",
            "lgd_horizon",
            "economic_profit",
            "raroc",
            "ecl",
            "stub_year_bank_economics_not_prorated",
        }:
            unresolved.append(f"loan:{key}")
    missing.update(unresolved)
    return bank.schedule, BankLegEvaluation(
        profitability=bank.profitability,
        risk=bank.risk,
        checks=tuple(check for check in bank.checks if check.name in BANK_CHECKS),
        missing=tuple(unresolved),
    )


def _project(request, scenarios, annual, net, net_equity, missing):
    assessment = request.assessment
    years, checks = [], []
    horizon = len(annual)
    for scenario, servicing in scenarios:
        model, name = scenario.forecast, scenario.scenario.name
        cash_delta, retained_delta = net, ZERO
        previous_retained = model.opening.get("retained_earnings")
        prior_retained = (
            previous_retained.value if previous_retained is not None else None
        )
        for index, (base, debt_service, schedule) in enumerate(
            zip(
                model.years[:horizon],
                servicing[:horizon],
                annual[: len(servicing)],
                strict=True,
            ),
            1,
        ):
            (
                principal,
                interest,
                fees,
                amortization,
                face,
                carrying,
                opening_carrying,
            ) = schedule
            source_is, source_bs, source_cf = (
                base.income_statement,
                base.balance_sheet,
                base.cash_flow,
            )
            cost = interest + fees + amortization
            pretax = subtract(source_is["pretax_profit"], cost)
            tax_savings = ZERO
            if request.tax_treatment == "model_from_forecast":
                tax_rate = base.assumptions.get("tax_rate")
                if cost == ZERO:
                    tax_savings = ZERO
                elif (
                    tax_rate is None
                    or tax_rate.status == "provisional"
                    or pretax is None
                ):
                    tax_savings = None
                else:
                    taxes = (max(ZERO, pretax) * tax_rate.value).quantize(
                        model.monetary_quantum
                    )
                    tax_savings = subtract(source_is["taxes"], taxes)
                if tax_savings is None:
                    missing.add(f"incremental_tax_inputs:{name}:{base.end}")
            income_delta = subtract(tax_savings, cost)
            retained_delta = add(retained_delta, income_delta)
            operating_delta = subtract(tax_savings, interest + fees)
            opening_cash = add(source_cf["opening_cash"], cash_delta)
            cash_delta = subtract(add(cash_delta, operating_delta), principal)
            cash = add(source_bs["cash"], cash_delta)
            assets = add(source_bs["total_assets"], cash_delta)
            liabilities = add(source_bs["total_liabilities"], carrying)
            equity = add(source_bs["total_equity"], net_equity, retained_delta)
            financing = subtract(source_cf["financing"], principal)
            combined_interest = add(debt_service.existing_interest, interest)
            service = add(debt_service.total_debt_service, principal, interest, fees)
            ebit, depreciation = (
                source_is["operating_profit"],
                source_is["depreciation"],
            )
            face_debt = add(source_bs["debt"], face)
            cfads = debt_service.cfads_amount
            if (
                debt_service.cfads_is_proxy
                and not assessment.borrower.allow_cfads_proxy
            ):
                cfads = None
            dscr, coverage, leverage = debt_service_ratios(
                cfads,
                service,
                ebit,
                combined_interest,
                add(ebit, depreciation),
                face_debt,
            )
            context = f"{name}:{base.end}"
            policy = assessment.borrower
            checks.extend(
                (
                    _check_or_inapplicable(
                        "dscr",
                        dscr,
                        policy.min_dscr,
                        "minimum",
                        context,
                        service == ZERO,
                    ),
                    _check_or_inapplicable(
                        "interest_coverage",
                        coverage,
                        policy.min_interest_coverage,
                        "minimum",
                        context,
                        combined_interest == ZERO,
                    ),
                    _check_or_inapplicable(
                        "leverage",
                        leverage,
                        policy.max_debt_to_ebitda,
                        "maximum",
                        context,
                        face_debt == ZERO and leverage is None,
                    ),
                    _check(
                        "cash_buffer", cash, policy.min_operating_cash, context=context
                    ),
                )
            )
            if debt_service.total_debt_service is None:
                missing.add(f"existing_debt_and_lease_schedule:{context}")
            if base.status != "complete" or any(
                value.status == "provisional" for value in base.assumptions.values()
            ):
                missing.add(f"unsupported_forecast:{context}")
            operating = add(source_cf["operating"], operating_delta)
            movement = add(operating, source_cf["investing"], financing)
            income = source_is | {
                "interest": add(source_is["interest"], interest),
                "incremental_financing_fees_and_amortization": fees + amortization,
                "pretax_profit": pretax,
                "taxes": subtract(source_is["taxes"], tax_savings),
                "net_income": add(source_is["net_income"], income_delta),
            }
            balance = source_bs | {
                "cash": cash,
                "debt": add(source_bs["debt"], carrying),
                "retained_earnings": add(
                    source_bs["retained_earnings"], retained_delta
                ),
                "other_equity": add(source_bs["other_equity"], net_equity),
                "total_assets": assets,
                "total_liabilities": liabilities,
                "total_equity": equity,
            }
            cash_flow = source_cf | {
                "opening_cash": opening_cash,
                "operating": operating,
                "financing": financing,
                "net_movement": movement,
                "closing_cash": cash,
            }
            dividends = base.schedules["retained_earnings"]["dividends"]
            reconciliation = {
                "balance_sheet": subtract(assets, add(liabilities, equity)),
                "cash": subtract(cash, add(opening_cash, movement)),
                "new_debt": carrying - (opening_carrying - principal + amortization),
                "retained_earnings": subtract(
                    balance["retained_earnings"],
                    subtract(add(prior_retained, income["net_income"]), dividends),
                ),
            }
            prior_retained = balance["retained_earnings"]
            if any(value != ZERO for value in reconciliation.values()):
                missing.add(f"unreconciled_projection:{context}")
            years.append(
                FinancingYear(
                    scenario=name,
                    end=base.end,
                    principal_paid=principal,
                    interest_paid=interest,
                    recurring_fees=fees,
                    issue_adjustment_amortization=amortization,
                    incremental_tax_savings=tax_savings,
                    terminal_new_debt_face=face,
                    new_debt_carrying=carrying,
                    income_statement=income,
                    balance_sheet=balance,
                    cash_flow=cash_flow,
                    reconciliations=reconciliation,
                    annual_refinancing_gap=None
                    if cash is None
                    else min(principal, max(ZERO, policy.min_operating_cash - cash)),
                )
            )
    return tuple(years), checks


def _scenarios(request: FinancingRequest):
    assessment = request.assessment
    policy = assessment.borrower
    names = {item.scenario.name for item in assessment.scenarios}
    missing = set(assessment.unresolved_inputs) | {
        f"required_scenario:{name}" for name in set(policy.required_scenarios) - names
    }
    if not any(item.scenario.kind == "base" for item in assessment.scenarios):
        missing.add("base_forecast")
    if policy.require_adverse and not any(
        item.scenario.kind == "pessimistic" for item in assessment.scenarios
    ):
        missing.add("required_adverse_scenario")
    if assessment.forecast_excludes_facility is not True:
        return (), missing | {"forecast_exclusion_of_financing_not_confirmed"}
    debt = assessment.existing_debt
    if debt is not None:
        debt = debt.model_copy(
            update={
                leg: {
                    end: item
                    for end, item in getattr(debt, leg).items()
                    if item.status != "provisional" and item.value >= ZERO
                }
                for leg in (
                    "principal_repayments",
                    "interest_payments",
                    "lease_obligations",
                )
            }
        )
    output = []
    for item in assessment.scenarios:
        name, model = item.scenario.name, item.forecast
        if (
            model.opening_end != request.requirement.date
            or len(model.years) != len(item.funding.years)
            or any(
                year.end != funding.end
                or year.end != anniversary(model.opening_end, index)
                for index, (year, funding) in enumerate(
                    zip(model.years, item.funding.years, strict=True), 1
                )
            )
        ):
            missing.add(f"unaligned_forecast:{name}")
            continue
        if any(entry.status == "provisional" for entry in model.opening.values()):
            missing.add(f"provisional_opening_inputs:{name}")
        cfads = {
            end: value
            for end, value in assessment.explicit_cfads.get(name, {}).items()
            if value.status != "provisional"
        }
        if len(cfads) != len(assessment.explicit_cfads.get(name, {})):
            missing.add(f"provisional_cfads:{name}")
        try:
            servicing = assess_debt_servicing((item,), debt, explicit_cfads=cfads)
        except ValueError:
            missing.add(f"inconsistent_existing_lease_schedule:{name}")
            continue
        output.append((item, servicing))
    return tuple(output), missing


def _valuation(request, issues, equity, net_debt, borrowing_yield):
    tax = request.wacc_tax_rate
    if (
        not issues
        or equity is None
        or equity.required_return is None
        or borrowing_yield is None
        or tax is None
    ):
        return None
    # New-money weights and explicit tax/return only. Negative debt yields
    # are supported by the bond IRR but outside the existing WACC contract.
    if borrowing_yield < ZERO or tax.status == "provisional":
        return None

    def derived(value, method):
        return Input(
            value=value, source="manual", status="user_supplied", methodology=method
        )

    debt_weight = net_debt / (net_debt + equity.net_proceeds)
    return compute_wacc(
        WaccInputs(
            debt_weight=derived(debt_weight, "Net debt proceeds / net new capital"),
            equity_weight=derived(
                ONE - debt_weight, "Net equity proceeds / net new capital"
            ),
            cost_of_debt=derived(
                borrowing_yield, "Effective yield of combined new debt"
            ),
            cost_of_equity=request.equity_quote.required_return,
            tax_rate=tax,
        )
    )


def _evaluate(request, weights, ordinal, scenarios, common_missing):
    allocation = dict(zip(INSTRUMENTS, weights, strict=True))
    blank = {"allocation": allocation, "ordinal": ordinal}
    if sum(weights) != ONE:
        return FinancingCandidate(
            **blank,
            status="invalid",
            invalid_reason="Allocation weights must sum to one",
        )
    requirement, assessment = request.requirement, request.assessment
    size = request.allocation.notional
    loan, bond, equity, bank = None, None, None, None
    missing, checks = set(common_missing), []
    if (
        request.discount_rate is not None
        and request.discount_rate.status == "provisional"
    ):
        missing.add("provisional_discount_rate")
    pieces = {
        name: size * weight for name, weight in allocation.items() if weight > ZERO
    }
    unavailable = False
    try:
        for name, amount in pieces.items():
            eligible = requirement.eligibility.get(name, "unconfirmed")
            if name not in requirement.permitted or eligible == "ineligible":
                checks.append(_check(f"{name}_eligibility", ZERO, ONE))
            elif eligible == "unconfirmed":
                missing.add(f"{name}_eligibility")
            if amount % assessment.monetary_quantum:
                raise ValueError(
                    f"{name} notional must align with the monetary quantum"
                )
            if name == "loan":
                template = request.loan_template
                if template is None:
                    missing.add("loan_terms")
                    unavailable = True
                    continue
                if (
                    template.origination_date != requirement.date
                    or template.monetary_quantum != assessment.monetary_quantum
                ):
                    raise ValueError(
                        "Loan dates and monetary quantum must match the assessment"
                    )
                terms = LoanTerms.model_validate(
                    template.model_dump() | {"principal": amount}
                )
                if (
                    terms.upfront_fee % assessment.monetary_quantum
                    or terms.annual_commitment_fee % assessment.monetary_quantum
                ):
                    raise ValueError("Loan fees must align with the monetary quantum")
                schedule, bank = _lender(request, terms, missing)
                checks.extend(bank.checks)
                loan = _debt_issue("loan", schedule, amount, terms.upfront_fee)
            elif name == "bond":
                quote = request.bond_quote
                if quote is None:
                    missing.add("bond_price_coupon_maturity_and_costs")
                    unavailable = True
                    continue
                if any(
                    isinstance(value, Input) and value.status == "provisional"
                    for _, value in quote
                ):
                    missing.add("provisional_bond_terms")
                terms = LoanTerms(
                    principal=amount,
                    annual_interest_rate=quote.coupon_rate.value,
                    tenure_months=quote.maturity_months,
                    origination_date=requirement.date,
                    frequency=quote.frequency,
                    structure=quote.repayment,
                    monetary_quantum=assessment.monetary_quantum,
                )
                gross = (amount * quote.issue_price.value).quantize(
                    assessment.monetary_quantum
                )
                if quote.issuance_cost.value % assessment.monetary_quantum:
                    raise ValueError(
                        "Bond issuance costs must align with the monetary quantum"
                    )
                bond = _debt_issue(
                    "bond",
                    build_amortization_schedule(terms),
                    gross,
                    quote.issuance_cost.value,
                )
            else:
                quote = request.equity_quote
                if quote is None:
                    missing.add("equity_issuance_terms")
                    unavailable = True
                    continue
                if any(
                    isinstance(value, Input) and value.status == "provisional"
                    for _, value in quote
                ):
                    missing.add("provisional_equity_terms")
                if quote.issuance_cost.value % assessment.monetary_quantum:
                    raise ValueError(
                        "Equity issuance costs must align with the monetary quantum"
                    )
                equity = _equity(quote, amount, missing)

        if unavailable:
            return FinancingCandidate(
                **blank,
                status="infeasible"
                if any(check.status == "fail" for check in checks)
                else "incomplete",
                loan=loan,
                bond=bond,
                equity=equity,
                bank_evaluation=bank,
                checks=tuple(checks),
                missing=tuple(sorted(missing)),
            )
        issues = tuple(issue for issue in (loan, bond) if issue is not None)
        net_equity = equity.net_proceeds if equity else ZERO
        net_debt = sum((issue.net_proceeds for issue in issues), ZERO)
        net = net_debt + net_equity
        maturity = max(
            (len(issue.schedule.annual_summary) for issue in issues), default=0
        )
        horizon = max(requirement.comparison_years, maturity)
        annual = tuple(
            _annual(issues, year, assessment.monetary_quantum)
            for year in range(1, horizon + 1)
        )
        for scenario, _ in scenarios:
            if len(scenario.forecast.years) < horizon:
                missing.add(
                    f"financing_outside_forecast_horizon:{scenario.scenario.name}"
                )
        years, borrower_checks = _project(
            request, scenarios, annual, net, net_equity, missing
        )
        checks.extend(borrower_checks)
    except (ValueError, ValidationError, DecimalException) as exc:
        reason = (
            "; ".join(error["msg"] for error in exc.errors(include_input=False))
            if isinstance(exc, ValidationError)
            else str(exc)
        )
        return FinancingCandidate(**blank, status="invalid", invalid_reason=reason)

    checks.append(_check("net_funding", net, requirement.net_amount))
    if loan is not None:
        checks.append(
            _check(
                "maximum_requested_loan",
                loan.schedule.terms.principal,
                assessment.borrower.maximum_requested_facility,
                "maximum",
            )
        )
    dilution = equity.dilution if equity else ZERO
    face = sum((issue.schedule.terms.principal for issue in issues), ZERO)
    concentration = (
        max((row[0] for row in annual), default=ZERO) / face if face else ZERO
    )
    if request.max_dilution is not None:
        checks.append(
            _check("ownership_dilution", dilution, request.max_dilution, "maximum")
        )
    if request.max_maturity_concentration is not None:
        checks.append(
            _check(
                "maturity_concentration",
                concentration,
                request.max_maturity_concentration,
                "maximum",
            )
        )
    missing.update(check.name for check in checks if check.status == "unavailable")
    status = (
        "infeasible"
        if any(check.status == "fail" for check in checks)
        else "incomplete"
        if missing
        else "feasible"
    )
    payments = tuple(
        payment for issue in issues for payment in _payments(issue.schedule)
    )
    borrowing_yield = (
        issues[0].effective_annual_yield
        if len(issues) == 1
        else _yield(net_debt, payments)
        if issues
        else None
    )
    comparison_month = requirement.comparison_years * 12
    residual = annual[requirement.comparison_years - 1][4]
    pv = None
    if (
        request.discount_rate is not None
        and request.discount_rate.status != "provisional"
    ):
        monthly_factor = (ONE + request.discount_rate.value) ** (ONE / Decimal(12))
        in_window = tuple(
            payment for payment in payments if payment[0] <= comparison_month
        )
        pv = _pv((*in_window, (comparison_month, residual)), monthly_factor)
    debt_outflows = sum((issue.contractual_outflows for issue in issues), ZERO)
    all_issuance_costs = sum(
        (issue.issuance_cost for issue in issues),
        equity.issuance_cost if equity else ZERO,
    )
    evaluation_end = anniversary(requirement.date, requirement.comparison_years)
    comparison_checks = tuple(
        check
        for check in borrower_checks
        if date.fromisoformat(check.context.rsplit(":", 1)[1]) <= evaluation_end
    )
    leverage = max(
        (
            check.actual
            for check in comparison_checks
            if check.name == "leverage" and check.actual is not None
        ),
        default=None,
    )
    cash = min(
        (
            check.headroom
            for check in comparison_checks
            if check.name == "cash_buffer" and check.headroom is not None
        ),
        default=None,
    )
    objectives = {
        name: value
        for name, value in zip(OBJECTIVES, (dilution, leverage, cash), strict=True)
        if value is not None
    }
    return FinancingCandidate(
        **blank,
        status=status,
        loan=loan,
        bond=bond,
        equity=equity,
        bank_evaluation=bank,
        gross_raised=sum(
            (issue.gross_proceeds for issue in issues),
            equity.gross_proceeds if equity else ZERO,
        ),
        net_usable_proceeds=net,
        funding_coverage=net / requirement.net_amount,
        new_debt_at_origination=net_debt,
        contributed_equity_at_origination=net_equity,
        total_debt_outflows=debt_outflows,
        debt_financing_cost=debt_outflows - net_debt,
        total_contractual_financing_outflows=debt_outflows + all_issuance_costs,
        effective_annual_borrowing_cost=borrowing_yield,
        residual_debt_at_comparison_end=residual,
        pv_debt_outflows_including_residual=pv,
        maturity_concentration=concentration,
        dilution=dilution,
        wacc=_valuation(request, issues, equity, net_debt, borrowing_yield),
        years=years,
        checks=tuple(checks),
        missing=tuple(sorted(missing)),
        objectives=objectives,
    )


def _frontier(candidates):
    unique = {}
    for candidate in candidates:
        if candidate.status != "feasible" or set(candidate.objectives) != set(
            OBJECTIVES
        ):
            continue
        values = candidate.objectives
        unique.setdefault(
            (values["dilution"], values["leverage"], -values["cash_buffer"]), candidate
        )
    dominated = set()
    for left, right in combinations(unique, 2):
        if all(a <= b for a, b in zip(left, right, strict=True)):
            dominated.add(right)
        elif all(a >= b for a, b in zip(left, right, strict=True)):
            dominated.add(left)
    return tuple(
        candidate for vector, candidate in unique.items() if vector not in dominated
    )


def _alternatives(candidates, frontier, weights):
    selections = []
    # Compare contractual debt costs only across complete debt-only plans,
    # on the same PV horizon and against their net financing proceeds.
    debt_only = [
        item
        for item in candidates
        if item.status == "feasible"
        and item.equity is None
        and item.pv_debt_outflows_including_residual is not None
    ]
    if debt_only:
        selections.append(
            (
                "lowest_debt_cost",
                min(
                    debt_only,
                    key=lambda item: (
                        item.pv_debt_outflows_including_residual
                        / item.net_usable_proceeds,
                        item.ordinal,
                    ),
                ),
            )
        )
    ideal = {}
    if frontier:
        best, worst = {}, {}
        for name, purpose in zip(
            OBJECTIVES,
            ("lowest_dilution", "lowest_leverage", "strongest_cash_buffer"),
            strict=True,
        ):
            value = lambda item, name=name: (
                -item.objectives[name]
                if name == "cash_buffer"
                else item.objectives[name]
            )
            selected = min(frontier, key=lambda item: (value(item), item.ordinal))
            best[name], worst[name] = value(selected), max(map(value, frontier))
            ideal[name] = selected.objectives[name]
            selections.append((purpose, selected))
        if weights:

            def score(item):
                return sum(
                    (
                        weights.get(name, ZERO)
                        * abs(item.objectives[name] - ideal[name])
                        / (worst[name] - best[name])
                        for name in OBJECTIVES
                        if worst[name] != best[name]
                    ),
                    ZERO,
                )

            selections.append(
                (
                    "balanced",
                    min(frontier, key=lambda item: (score(item), item.ordinal)),
                )
            )
    return tuple(
        FinancingAlternative(
            purpose=purpose,
            candidate_ordinal=item.ordinal,
            binding_constraints=tuple(
                sorted({check.name for check in item.checks if check.headroom == ZERO})
            ),
            objective_gaps={
                name: abs(item.objectives[name] - target)
                for name, target in ideal.items()
                if name in item.objectives
            },
        )
        for purpose, item in selections
    )


def compare_financing(
    request: FinancingRequest,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> FinancingResult:
    """Evaluate a bounded prefix of the declared Cartesian allocation grid."""
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 60, ROUND_HALF_EVEN
        axes = request.allocation.axes()
        sizes = tuple(axis.size for axis in axes)
        total = prod(sizes)
        scenarios, missing = _scenarios(request)
        candidates = []
        budget = min(total, request.evaluation_limit)
        for position in range(budget):
            ordinal = position + 1
            values = []
            for axis, size in reversed(tuple(zip(axes, sizes, strict=True))):
                position, index = divmod(position, size)
                values.append(axis.at(index))
            candidates.append(
                _evaluate(request, tuple(reversed(values)), ordinal, scenarios, missing)
            )
            if progress is not None:
                progress(ordinal, budget)
        frontier = _frontier(candidates)
        counts = Counter(item.status for item in candidates)
        return FinancingResult(
            inputs=request,
            candidates=tuple(candidates),
            evaluated=len(candidates),
            total_search_space=total,
            coverage=Decimal(len(candidates)) / total,
            truncated=len(candidates) < total,
            counts={
                status: counts[status]
                for status in ("feasible", "infeasible", "incomplete", "invalid")
            },
            frontier=tuple(item.ordinal for item in frontier),
            alternatives=_alternatives(candidates, frontier, request.weights),
        )
