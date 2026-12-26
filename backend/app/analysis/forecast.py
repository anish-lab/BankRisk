"""Deterministic, partial-capable three-statement forecast (Block A v1)."""

from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, DecimalException, localcontext
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, model_validator

from backend.app.analysis.preparation import exact_amount, is_usable
from backend.app.schemas.analysis import Basis, PreparedField
from backend.app.schemas.catalog import Contract, StatementType, Text


def _validate_amount(value):
    try:
        return exact_amount(value)
    except (DecimalException, TypeError) as exc:
        raise ValueError("Use an exact decimal string or integer") from exc


Amount = Annotated[
    Decimal, BeforeValidator(_validate_amount, json_schema_input_type=str | int)
]
ZERO = Decimal(0)
ONE = Decimal(1)

OPENING = {
    "revenue": "revenue_operations",
    "cash": "cash_cash_equivalents",
    "receivables": "trade_receivables",
    "inventory": "inventories",
    "fixed_assets": "property_plant_equipment",
    "payables": "trade_payables",
    "total_assets": "total_assets",
    "total_liabilities": "total_liabilities",
    "total_equity": "total_equity",
    "debt": None,
    "retained_earnings": None,
}
ASSUMPTIONS = (
    "revenue_growth",
    "operating_margin_before_depreciation",
    "cost_of_sales_share",
    "tax_rate",
    "capex_share",
    "depreciation_rate",
    "receivable_days",
    "inventory_days",
    "payable_days",
    "closing_debt",
    "interest_rate",
    "dividend_payout",
)


class Input(Contract):
    value: Amount
    source: Literal["observed", "historical_suggestion", "manual"]
    methodology: Text
    status: Literal["validated", "provisional", "user_supplied"]
    evidence: tuple[PreparedField, ...] = ()

    @model_validator(mode="after")
    def check_provenance(self):
        if self.source == "manual":
            if self.status != "user_supplied" or self.evidence:
                raise ValueError("Manual inputs require user-supplied status")
        elif not self.evidence or self.status == "user_supplied":
            raise ValueError("Historical inputs require evidence and source quality")
        return self


class HistoricalInputs(Contract):
    basis: Basis
    end: date
    opening: dict[str, Input]
    suggestions: dict[str, Input]
    unavailable: dict[str, str]

    @model_validator(mode="after")
    def check_basis(self):
        for inputs, source in (
            (self.opening, "observed"),
            (self.suggestions, "historical_suggestion"),
        ):
            for item in inputs.values():
                if item.source != source or any(
                    field.key.basis != self.basis
                    or field.key.end > self.end
                    or (source == "observed" and field.key.end != self.end)
                    for field in item.evidence
                ):
                    raise ValueError(
                        "Historical inputs must use the selected basis and eligible periods"
                    )
        return self


class ForecastYear(Contract):
    end: date
    assumptions: dict[str, Input]
    income_statement: dict[str, Amount | None]
    balance_sheet: dict[str, Amount | None]
    cash_flow: dict[str, Amount | None]
    schedules: dict[str, dict[str, Amount | None]]
    reconciliation: dict[str, Amount | None]
    funding_shortfall: Amount | None
    status: Literal["complete", "incomplete", "unbalanced"]
    diagnostics: tuple[str, ...]


class Forecast(Contract):
    basis: Basis
    opening_end: date
    opening: dict[str, Input]
    years: tuple[ForecastYear, ...]
    methodology: Literal["block-a-v1"] = "block-a-v1"
    monetary_quantum: Amount = Field(gt=0)


def anniversary(end: date, years: int) -> date:
    year = end.year + years
    if end.month == 2 and (end.day == 29):
        try:
            return end.replace(year=year)
        except ValueError:
            return date(year, 2, 28)
    return end.replace(year=year)


def historical_inputs(
    fields: Iterable[PreparedField], basis: Basis, end: date
) -> HistoricalInputs:
    """Select the exact basis and year. Ambiguous or ineligible values stay absent."""
    by_key: dict[tuple[str, date], list[PreparedField]] = {}
    for field in fields:
        key = field.key
        if key.basis != basis:
            continue
        if key.statement != StatementType.BALANCE and (
            key.start is None
            or key.start.toordinal() != anniversary(key.end, -1).toordinal() + 1
        ):
            continue
        by_key.setdefault((key.code, key.end), []).append(field)

    def observed(code, period=end):
        candidates = by_key.get((code, period), [])
        if len(candidates) != 1:
            return None
        field = candidates[0]
        selected = next(
            (e for e in field.evidence if e.observation_id == field.selected_id), None
        )
        if (
            field.status != "provisional"
            or field.value is None
            or selected is None
            or not is_usable(selected)
            or selected.normalized_value != field.value
        ):
            return None
        return field

    def provenance(source, method, value, evidence):
        validated = basis.standard is not None and all(
            any(
                e.observation_id == f.selected_id and e.source_check == "matched"
                for e in f.evidence
            )
            for f in evidence
        )
        return Input(
            value=value,
            source=source,
            methodology=method,
            status="validated" if validated else "provisional",
            evidence=evidence,
        )

    opening, suggestions, unavailable = {}, {}, {}
    for name, code in OPENING.items():
        field = observed(code) if code else None
        if field is not None:
            opening[name] = provenance("observed", code, field.value, (field,))
        else:
            unavailable[name] = (
                "No unique eligible observation"
                if code
                else "Explicit opening amount required by the model"
            )

    def suggest(name, numerator, denominator, method, *, factor=ONE, offset=ZERO):
        if numerator is None or denominator is None or denominator.value <= ZERO:
            return
        value = numerator.value * factor / denominator.value + offset
        if valid_assumption(name, value):
            suggestions[name] = provenance(
                "historical_suggestion", method, value, (numerator, denominator)
            )

    revenue = observed("revenue_operations")
    prior_end = anniversary(end, -1)
    days = Decimal((end - prior_end).days)
    costs = observed("cost_of_sales")
    with localcontext() as ctx:
        ctx.prec = 50
        ctx.rounding = ROUND_HALF_EVEN
        suggest(
            "revenue_growth",
            revenue,
            observed("revenue_operations", prior_end)
            if basis.standard is not None
            else None,
            "Latest revenue / prior-year revenue - 1",
            offset=-ONE,
        )
        suggest(
            "cost_of_sales_share",
            costs,
            revenue,
            "Reported cost of sales / revenue; verify consistency with pre-depreciation costs",
        )
        suggest(
            "tax_rate",
            observed("tax_expense"),
            observed("profit_before_tax"),
            "Reported tax expense / positive pretax profit",
        )
        suggest(
            "receivable_days",
            observed("trade_receivables"),
            revenue,
            "Closing receivables / revenue × actual days",
            factor=days,
        )
        suggest(
            "inventory_days",
            observed("inventories"),
            costs,
            "Closing inventory / reported cost of sales × actual days",
            factor=days,
        )
        suggest(
            "payable_days",
            observed("trade_payables"),
            costs,
            "Closing payables / reported cost of sales × actual days",
            factor=days,
        )
    for name in ASSUMPTIONS:
        if name not in suggestions:
            unavailable[name] = (
                "No supported historical suggestion; supply an explicit assumption"
            )
    return HistoricalInputs(
        basis=basis,
        end=end,
        opening=opening,
        suggestions=suggestions,
        unavailable=unavailable,
    )


def valid_assumption(name: str, value: Decimal) -> bool:
    if name == "revenue_growth":
        return value >= -ONE
    if name == "operating_margin_before_depreciation":
        return value <= ONE
    if name in {"tax_rate", "depreciation_rate", "dividend_payout"}:
        return ZERO <= value <= ONE
    return value >= ZERO


def forecast(
    history: HistoricalInputs,
    annual: Sequence[Mapping[str, Input]],
    *,
    opening_overrides: Mapping[str, Input] | None = None,
    use_suggestions: bool = False,
    monetary_quantum: Decimal = Decimal("0.01"),
) -> Forecast:
    if not 3 <= len(annual) <= 5:
        raise ValueError("Forecast requires three to five annual assumption sets")
    quantum = exact_amount(monetary_quantum)
    if (
        quantum is None
        or quantum <= ZERO
        or quantum.as_tuple().digits[0] != 1
        or any(quantum.as_tuple().digits[1:])
    ):
        raise ValueError("Monetary quantum must be a positive power of ten")
    quantum = Decimal((0, (1,), quantum.adjusted()))
    overrides = opening_overrides or {}
    if set(overrides) - OPENING.keys() or any(
        i.source != "manual" for i in overrides.values()
    ):
        raise ValueError("Opening overrides must be named manual inputs")
    opening = history.opening | dict(overrides)
    if set(opening) - OPENING.keys() or any(
        i.value < ZERO
        for key, i in opening.items()
        if key not in {"retained_earnings", "total_equity"}
    ):
        raise ValueError("Invalid opening balance")
    years = []
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        balance = {
            name: None if name not in opening else opening[name].value
            for name in OPENING
        }
        for key, total, components in (
            (
                "other_assets",
                "total_assets",
                ("cash", "receivables", "inventory", "fixed_assets"),
            ),
            ("other_liabilities", "total_liabilities", ("payables", "debt")),
            ("other_equity", "total_equity", ("retained_earnings",)),
        ):
            balance[key] = subtract(
                balance[total], add(*(balance[n] for n in components))
            )
            if (
                key != "other_equity"
                and balance[key] is not None
                and balance[key] < ZERO
            ):
                raise ValueError(f"Opening components exceed {total}")
        for index, overrides_for_year in enumerate(annual, 1):
            if any(i.source != "manual" for i in overrides_for_year.values()):
                raise ValueError("Annual overrides must be manual")
            assumptions = (history.suggestions if use_suggestions else {}) | dict(
                overrides_for_year
            )
            for name, item in assumptions.items():
                if name not in ASSUMPTIONS or not valid_assumption(name, item.value):
                    raise ValueError(f"Invalid assumption: {name}")
            end = anniversary(history.end, index)
            days = Decimal((end - anniversary(history.end, index - 1)).days)
            year = project_year(balance, assumptions, end, days, quantum)
            years.append(year)
            balance = year.balance_sheet | {"revenue": year.income_statement["revenue"]}
    return Forecast(
        basis=history.basis,
        opening_end=history.end,
        opening=opening,
        years=tuple(years),
        monetary_quantum=quantum,
    )


def add(*values):
    return None if None in values else sum(values, ZERO)


def subtract(left, right):
    return None if left is None or right is None else left - right


def project_year(prior, assumptions, end, days, quantum):
    def value(name):
        item = assumptions.get(name)
        return item.value if item else None

    def charge(amount, rate, divisor=ONE):
        return (
            None
            if amount is None or rate is None
            else (amount * rate / divisor).quantize(quantum)
        )

    growth = value("revenue_growth")
    revenue = charge(prior["revenue"], None if growth is None else ONE + growth)
    margin = value("operating_margin_before_depreciation")
    expenses = charge(revenue, None if margin is None else ONE - margin)
    cogs = charge(revenue, value("cost_of_sales_share"))
    capex = charge(revenue, value("capex_share"))
    depreciation = charge(prior["fixed_assets"], value("depreciation_rate"))
    fixed = subtract(add(prior["fixed_assets"], capex), depreciation)
    operating_profit = subtract(subtract(revenue, expenses), depreciation)
    debt = value("closing_debt")
    debt_movement = subtract(debt, prior["debt"])
    interest = charge(add(debt, prior["debt"]), value("interest_rate"), Decimal(2))
    pretax = subtract(operating_profit, interest)
    taxes = charge(None if pretax is None else max(ZERO, pretax), value("tax_rate"))
    profit = subtract(pretax, taxes)
    dividends = charge(
        None if profit is None else max(ZERO, profit), value("dividend_payout")
    )
    retained = subtract(add(prior["retained_earnings"], profit), dividends)
    receivables = charge(revenue, value("receivable_days"), days)
    inventory = charge(cogs, value("inventory_days"), days)
    payables = charge(cogs, value("payable_days"), days)
    working_capital = subtract(add(receivables, inventory), payables)
    opening_wc = subtract(
        add(prior["receivables"], prior["inventory"]), prior["payables"]
    )
    wc_movement = subtract(working_capital, opening_wc)
    operating_cash = subtract(add(profit, depreciation), wc_movement)
    investing_cash = subtract(ZERO, capex)
    financing_cash = subtract(debt_movement, dividends)
    net_cash = add(operating_cash, investing_cash, financing_cash)
    cash = add(prior["cash"], net_cash)
    assets = add(cash, receivables, inventory, fixed, prior["other_assets"])
    liabilities = add(payables, debt, prior["other_liabilities"])
    equity = add(retained, prior["other_equity"])
    income = {
        "revenue": revenue,
        "operating_expenses_before_depreciation": expenses,
        "cost_of_sales": cogs,
        "other_operating_expenses": subtract(expenses, cogs),
        "depreciation": depreciation,
        "operating_profit": operating_profit,
        "interest": interest,
        "pretax_profit": pretax,
        "taxes": taxes,
        "net_income": profit,
    }
    balance = dict(
        cash=cash,
        receivables=receivables,
        inventory=inventory,
        fixed_assets=fixed,
        payables=payables,
        debt=debt,
        retained_earnings=retained,
        total_assets=assets,
        total_liabilities=liabilities,
        total_equity=equity,
        **{
            name: prior[name]
            for name in ("other_assets", "other_liabilities", "other_equity")
        },
    )
    flows = {
        "opening_cash": prior["cash"],
        "operating": operating_cash,
        "investing": investing_cash,
        "financing": financing_cash,
        "net_movement": net_cash,
        "closing_cash": cash,
    }
    schedules = {
        "working_capital": {
            "opening": opening_wc,
            "receivables": receivables,
            "inventory": inventory,
            "payables": payables,
            "closing": working_capital,
            "movement": wc_movement,
        },
        "fixed_assets": {
            "opening": prior["fixed_assets"],
            "capex": capex,
            "depreciation": depreciation,
            "closing": fixed,
        },
        "debt": {
            "opening": prior["debt"],
            "net_borrowing": debt_movement,
            "interest": interest,
            "closing": debt,
        },
        "retained_earnings": {
            "opening": prior["retained_earnings"],
            "profit": profit,
            "dividends": dividends,
            "closing": retained,
        },
    }
    checks = {
        "opening_balance_sheet": subtract(
            prior["total_assets"],
            add(prior["total_liabilities"], prior["total_equity"]),
        ),
        "closing_balance_sheet": subtract(assets, add(liabilities, equity)),
        "cash_rollforward": subtract(subtract(cash, prior["cash"]), net_cash),
        "cash_matches_balance_sheet": subtract(flows["closing_cash"], balance["cash"]),
        "retained_earnings": subtract(
            subtract(retained, prior["retained_earnings"]), subtract(profit, dividends)
        ),
        "fixed_assets": subtract(
            subtract(fixed, prior["fixed_assets"]), subtract(capex, depreciation)
        ),
        "debt": subtract(subtract(debt, prior["debt"]), debt_movement),
    }
    diagnostics = [
        f"Missing opening {name}" for name, amount in prior.items() if amount is None
    ]
    diagnostics += [
        f"Missing assumption {name}" for name in ASSUMPTIONS if name not in assumptions
    ]
    diagnostics += [
        f"Reconciliation failed: {name}"
        for name, difference in checks.items()
        if difference not in (None, ZERO)
    ]
    if (
        income["other_operating_expenses"] is not None
        and income["other_operating_expenses"] < ZERO
    ):
        raise ValueError(
            "Cost of sales exceeds total operating expenses before depreciation"
        )
    shortfall = None if cash is None else max(ZERO, -cash)
    if shortfall:
        diagnostics.append("Negative cash before funding; financing decision required")
    status = (
        "unbalanced"
        if any(v not in (None, ZERO) for v in checks.values())
        else "incomplete"
        if any(
            v is None
            for section in (income, balance, flows, checks)
            for v in section.values()
        )
        else "complete"
    )
    return ForecastYear(
        end=end,
        assumptions=assumptions,
        income_statement=income,
        balance_sheet=balance,
        cash_flow=flows,
        schedules=schedules,
        reconciliation=checks,
        funding_shortfall=shortfall,
        status=status,
        diagnostics=tuple(diagnostics),
    )
