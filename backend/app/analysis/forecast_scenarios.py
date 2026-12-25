"""Scenario, sensitivity and funding analysis over the linked forecast."""

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, DecimalException, localcontext
from itertools import product
from typing import Literal

from pydantic import Field, model_validator

from backend.app.analysis.forecast import (
    ZERO,
    Amount,
    Forecast,
    HistoricalInputs,
    Input,
    add,
    forecast,
    subtract,
    valid_assumption,
)
from backend.app.analysis.forecast_readiness import ForecastReadiness, readiness
from backend.app.analysis.preparation import exact_amount
from backend.app.schemas.catalog import Contract, Text

ScenarioKind = Literal["base", "optimistic", "pessimistic", "custom"]
Metric = Literal[
    "revenue",
    "operating_profit",
    "net_income",
    "operating_cash_flow",
    "investing_cash_flow",
    "financing_cash_flow",
    "net_cash_movement",
    "closing_cash",
    "debt",
    "funding_gap",
    "incremental_funding",
    "cumulative_funding",
    "peak_funding",
    "cfads_proxy",
]


class Scenario(Contract):
    name: Text
    kind: ScenarioKind
    annual: tuple[dict[str, Input], ...] = Field(min_length=3, max_length=5)
    use_suggestions: bool = False
    illustration: str | None = None

    @model_validator(mode="after")
    def manual_assumptions(self):
        if any(
            item.source != "manual" for year in self.annual for item in year.values()
        ):
            raise ValueError("Scenario overrides must be manual inputs")
        return self


def illustrative_scenarios(
    base: Scenario, *, history: HistoricalInputs | None = None
) -> tuple[Scenario, ...]:
    """Optional editable templates. Shock supplied base inputs and eligible suggestions."""
    if base.kind != "base":
        raise ValueError("An illustrative comparison requires a base case")
    template = "Illustrative edits: ±5 percentage points growth, ±2 points operating margin, ∓1 point interest; shifts manual inputs and (when history is supplied with use_suggestions=True) eligible historical suggestions."
    cases = [base]
    suggestions = history.suggestions if (history is not None and base.use_suggestions) else {}
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        for kind, direction in (("optimistic", 1), ("pessimistic", -1)):
            annual = []
            for assumptions in base.annual:
                # Manual overrides take precedence over historical suggestions.
                effective = suggestions | assumptions
                updated = dict(assumptions)
                for name, shift in (
                    ("revenue_growth", Decimal(".05")),
                    ("operating_margin_before_depreciation", Decimal(".02")),
                    ("interest_rate", Decimal("-.01")),
                ):
                    if name in effective:
                        original = effective[name]
                        raw_value = original.value + direction * shift
                        if name == "revenue_growth":
                            bounded = max(Decimal(-1), raw_value)
                        elif name == "operating_margin_before_depreciation":
                            bounded = min(Decimal(1), raw_value)
                        else:
                            bounded = max(ZERO, raw_value)
                        note = (
                            f" (clamped from {raw_value} to valid bound {bounded})"
                            if bounded != raw_value
                            else ""
                        )
                        obs_ids = ",".join(
                            f.selected_id for f in original.evidence if f.selected_id
                        )
                        origin_meta = f"source={original.source}, status={original.status}" + (
                            f", evidence={obs_ids}" if obs_ids else ""
                        )
                        updated[name] = Input(
                            value=bounded,
                            source="manual",
                            status="user_supplied",
                            methodology=f"Illustrative shift {direction * shift:+f} from {original.value}{note} [{origin_meta}] ({original.methodology})",
                        )
                annual.append(updated)
            cases.append(
                Scenario(
                    name=kind.title(),
                    kind=kind,
                    annual=tuple(annual),
                    use_suggestions=base.use_suggestions,
                    illustration=template,
                )
            )
    cases.append(
        Scenario(
            name="Custom",
            kind="custom",
            annual=tuple(dict(year) for year in base.annual),
            use_suggestions=base.use_suggestions,
            illustration="Editable copy of the base case.",
        )
    )
    return tuple(cases)


class FundingYear(Contract):
    end: date
    minimum_cash: Amount
    closing_cash_before_additional_funding: Amount | None
    surplus_or_shortfall: Amount | None
    annual_gap: Amount | None
    incremental_funding: Amount | None
    cumulative_funding: Amount | None
    scheduled_net_borrowing: Amount | None
    cfads_proxy: Amount | None
    forecast_status: Literal["complete", "incomplete", "unbalanced"]


class Funding(Contract):
    years: tuple[FundingYear, ...]
    peak_requirement: Amount | None
    first_shortfall: date | None
    shortfall_timing: Literal["identified", "none", "unknown"]
    borrowing_treatment: Literal[
        "scheduled_net_borrowing", "no_positive_net_borrowing", "unknown"
    ]


def funding_requirements(
    model: Forecast, minimum_cash: Sequence[Decimal] | None = None
) -> Funding:
    floors = (
        tuple(minimum_cash) if minimum_cash is not None else (ZERO,) * len(model.years)
    )
    if len(floors) != len(model.years):
        raise ValueError("Supply one minimum cash requirement per year")
    years, peak, first, timing = [], ZERO, None, "none"
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        for year, floor in zip(model.years, floors, strict=True):
            # Validate before using the floor so float arithmetic cannot slip in.
            cash_floor = _cash_floor(floor)
            cash = year.balance_sheet["cash"]
            position = subtract(cash, cash_floor)
            gap = None if position is None else max(ZERO, -position)
            increment = None if gap is None or peak is None else max(ZERO, gap - peak)
            peak = add(peak, increment)
            if timing == "none":
                if gap is None:
                    timing = "unknown"
                elif gap > ZERO:
                    first, timing = year.end, "identified"
            cfads = add(
                year.cash_flow["operating"],
                year.schedules["debt"]["interest"],
                year.cash_flow["investing"],
            )
            years.append(
                FundingYear(
                    end=year.end,
                    minimum_cash=cash_floor,
                    closing_cash_before_additional_funding=cash,
                    surplus_or_shortfall=position,
                    annual_gap=gap,
                    incremental_funding=increment,
                    cumulative_funding=peak,
                    scheduled_net_borrowing=year.schedules["debt"]["net_borrowing"],
                    cfads_proxy=cfads,
                    forecast_status=year.status,
                )
            )
    movements = [year.scheduled_net_borrowing for year in years]
    treatment = (
        "scheduled_net_borrowing"
        if any(m is not None and m > ZERO for m in movements)
        else "unknown"
        if None in movements
        else "no_positive_net_borrowing"
    )
    return Funding(
        years=tuple(years),
        peak_requirement=peak,
        first_shortfall=first,
        shortfall_timing=timing,
        borrowing_treatment=treatment,
    )


def _cash_floor(value: Decimal) -> Decimal:
    parsed = exact_amount(value)
    if parsed is None or parsed < ZERO:
        raise ValueError("Minimum cash must be a nonnegative exact amount")
    return parsed


class ScenarioYear(Contract):
    end: date
    values: dict[Metric, Amount | None]


class ScenarioResult(Contract):
    scenario: Scenario
    forecast: Forecast
    readiness: ForecastReadiness
    funding: Funding
    comparison: tuple[ScenarioYear, ...]


def compare_scenarios(
    history: HistoricalInputs,
    scenarios: Sequence[Scenario],
    *,
    opening_overrides: Mapping[str, Input] | None = None,
    minimum_cash: Sequence[Decimal] | None = None,
    monetary_quantum: Decimal = Decimal("0.01"),
) -> tuple[ScenarioResult, ...]:
    if not scenarios or len({scenario.name for scenario in scenarios}) != len(
        scenarios
    ):
        raise ValueError("Supply scenarios with distinct names")
    if len({len(scenario.annual) for scenario in scenarios}) != 1:
        raise ValueError("Comparison scenarios must share the same forecast horizon")
    outputs = []
    for scenario in scenarios:
        model = _run(history, scenario, opening_overrides, monetary_quantum)
        funding = funding_requirements(model, minimum_cash)
        outputs.append(
            ScenarioResult(
                scenario=scenario,
                forecast=model,
                readiness=readiness(history, model),
                funding=funding,
                comparison=_comparison(model, funding),
            )
        )
    return tuple(outputs)


def _run(history, scenario, opening_overrides, monetary_quantum=Decimal("0.01")):
    return forecast(
        history,
        scenario.annual,
        opening_overrides=opening_overrides,
        use_suggestions=scenario.use_suggestions,
        monetary_quantum=monetary_quantum,
    )


def _comparison(model, funding):
    return tuple(
        ScenarioYear(
            end=year.end,
            values={
                "revenue": year.income_statement["revenue"],
                "operating_profit": year.income_statement["operating_profit"],
                "net_income": year.income_statement["net_income"],
                "operating_cash_flow": year.cash_flow["operating"],
                "investing_cash_flow": year.cash_flow["investing"],
                "financing_cash_flow": year.cash_flow["financing"],
                "net_cash_movement": year.cash_flow["net_movement"],
                "closing_cash": year.balance_sheet["cash"],
                "debt": year.balance_sheet["debt"],
                "funding_gap": funds.annual_gap,
                "incremental_funding": funds.incremental_funding,
                "cumulative_funding": funds.cumulative_funding,
                "cfads_proxy": funds.cfads_proxy,
            },
        )
        for year, funds in zip(model.years, funding.years, strict=True)
    )


class SensitivityAxis(Contract):
    assumption: Literal[
        "revenue_growth",
        "operating_margin_before_depreciation",
        "interest_rate",
        "capex_share",
        "receivable_days",
        "inventory_days",
        "payable_days",
    ]
    start: Amount
    stop: Amount
    step: Amount = Field(gt=0)
    year: int | None = Field(default=None, ge=1, le=5)

    def coordinates(self) -> tuple[Decimal, ...]:
        if self.start > self.stop:
            raise ValueError("Sensitivity range start must not exceed stop")
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.rounding = ROUND_HALF_EVEN
            # Enumerate by integer offset to avoid accumulative drift or unbounded grids.
            points = []
            for index in range(42):
                point = self.start + index * self.step
                if point > self.stop:
                    return tuple(points)
                points.append(point)
        raise ValueError("An axis may contain at most 41 tested values")


class SensitivityCell(Contract):
    coordinates: tuple[Amount, ...]
    value: Amount | None = None
    absolute_change: Amount | None = None
    percentage_change: Amount | None = None
    status: Literal["available", "unavailable", "invalid"]
    reason: str | None = None
    percentage_unavailable_reason: str | None = None
    forecast_status: Literal["complete", "incomplete", "unbalanced"] | None = None
    applied_assumptions: tuple[Input, ...] = ()


class Sensitivity(Contract):
    axes: tuple[SensitivityAxis, ...]
    coordinates: tuple[tuple[Amount, ...], ...]
    outcome: Metric
    year: int | None
    base_value: Amount | None
    base_forecast: Forecast
    minimum_cash: tuple[Amount, ...]
    cells: tuple[SensitivityCell, ...]


def sensitivity(
    history: HistoricalInputs,
    base: Scenario,
    axes: Sequence[SensitivityAxis],
    outcome: Metric,
    *,
    year: int | None = None,
    opening_overrides: Mapping[str, Input] | None = None,
    minimum_cash: Sequence[Decimal] | None = None,
) -> Sensitivity:
    if not 1 <= len(axes) <= 2 or len({axis.assumption for axis in axes}) != len(axes):
        raise ValueError("Supply one or two distinct sensitivity assumptions")
    latest = len(base.annual)
    if any(axis.year is not None and axis.year > latest for axis in axes):
        raise ValueError("Sensitivity assumption year is outside the horizon")
    if outcome == "peak_funding":
        if year is not None:
            raise ValueError("Peak funding uses the full horizon")
    else:
        year = latest if year is None else year
        if not 1 <= year <= latest:
            raise ValueError("Sensitivity outcome year is outside the horizon")
    coordinates = tuple(axis.coordinates() for axis in axes)
    if len(coordinates) == 2 and len(coordinates[0]) * len(coordinates[1]) > 400:
        raise ValueError("Sensitivity matrices may contain at most 400 tested values")

    def evaluate(model, funds):
        if year is None:
            status = (
                "unbalanced"
                if any(y.status == "unbalanced" for y in model.years)
                else (
                    "incomplete"
                    if any(y.status == "incomplete" for y in model.years)
                    else "complete"
                )
            )
            return funds.peak_requirement, status
        return _comparison(model, funds)[year - 1].values[outcome], model.years[
            year - 1
        ].status

    base_model = _run(history, base, opening_overrides)
    base_funding = funding_requirements(base_model, minimum_cash)
    base_value, _ = evaluate(base_model, base_funding)
    cells = []
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        for coordinate in product(*coordinates):
            annual = [dict(row) for row in base.annual]
            applied = []
            try:
                for axis, value in zip(axes, coordinate, strict=True):
                    if not valid_assumption(axis.assumption, value):
                        raise ValueError(f"Invalid assumption: {axis.assumption}")
                    item = Input(
                        value=value,
                        source="manual",
                        status="user_supplied",
                        methodology=f"Absolute sensitivity input for {axis.assumption}; year {axis.year or 'all'}",
                    )
                    applied.append(item)
                    for index, assumptions in enumerate(annual, 1):
                        if axis.year is None or axis.year == index:
                            assumptions[axis.assumption] = item
                model = _run(
                    history,
                    base.model_copy(update={"annual": tuple(annual)}),
                    opening_overrides,
                )
                value, status = evaluate(
                    model, funding_requirements(model, minimum_cash)
                )
            except (ValueError, DecimalException) as exc:
                cells.append(
                    SensitivityCell(
                        coordinates=coordinate, status="invalid", reason=str(exc)
                    )
                )
                continue
            delta = subtract(value, base_value)
            percent = (
                None
                if delta is None or not base_value
                else (delta / abs(base_value)) * Decimal(100)
            )
            cells.append(
                SensitivityCell(
                    coordinates=coordinate,
                    value=value,
                    absolute_change=delta,
                    percentage_change=percent,
                    status="unavailable" if value is None else "available",
                    reason="Forecast outcome unavailable"
                    if value is None
                    else ("Base outcome unavailable" if base_value is None else None),
                    percentage_unavailable_reason="Base outcome is zero"
                    if base_value == ZERO
                    else None,
                    forecast_status=status,
                    applied_assumptions=tuple(applied),
                )
            )
    return Sensitivity(
        axes=tuple(axes),
        coordinates=coordinates,
        outcome=outcome,
        year=year,
        base_value=base_value,
        base_forecast=base_model,
        minimum_cash=tuple(y.minimum_cash for y in base_funding.years),
        cells=tuple(cells),
    )


class Impact(Contract):
    axis: SensitivityAxis
    tested: int
    comparable: int
    max_absolute_change: Amount | None


def rank_impacts(results: Sequence[Sensitivity]) -> tuple[Impact, ...]:
    if not results:
        return ()
    first = results[0]
    if any(
        len(result.axes) != 1
        or result.outcome != first.outcome
        or result.year != first.year
        or result.base_forecast != first.base_forecast
        or result.minimum_cash != first.minimum_cash
        for result in results
    ):
        raise ValueError(
            "Ranking requires one-variable tests with a common outcome, period and baseline"
        )
    impacts = []
    for result in results:
        changes = [
            cell.absolute_change.copy_abs()
            for cell in result.cells
            if cell.absolute_change is not None and cell.forecast_status != "unbalanced"
        ]
        impacts.append(
            Impact(
                axis=result.axes[0],
                tested=len(result.cells),
                comparable=len(changes),
                max_absolute_change=max(changes, default=None),
            )
        )
    impacts.sort(
        key=lambda impact: (
            impact.max_absolute_change is not None,
            impact.max_absolute_change or ZERO,
        ),
        reverse=True,
    )
    return tuple(impacts)
