"""Explain the null dependencies of a resolved Block A forecast."""

from datetime import date
from typing import Literal

from backend.app.analysis.forecast import (
    ASSUMPTIONS,
    OPENING,
    Forecast,
    HistoricalInputs,
    Input,
)
from backend.app.schemas.catalog import Contract


class BlockedProjection(Contract):
    end: date
    path: str


class MissingInput(Contract):
    kind: Literal["opening_balance", "annual_assumption"]
    name: str
    end: date
    reason: str
    blocks: tuple[BlockedProjection, ...]


class ForecastReadiness(Contract):
    historical_opening: dict[str, Input]
    selected_opening: dict[str, Input]
    opening_overrides: dict[str, Input]
    annual_assumptions: dict[date, dict[str, Input]]
    requirements: tuple[MissingInput, ...]
    complete: bool
    failed_reconciliations: tuple[BlockedProjection, ...]


# Structural dependencies only. The amounts are always taken from the forecast.
# An opening prefix means the prior period's balance, an assumption prefix means
# the current year's input. Names are ordered so each internal dependency exists.
DEPENDENCIES = {
    "revenue": ("p:revenue", "a:revenue_growth"),
    "expenses": ("revenue", "a:operating_margin_before_depreciation"),
    "costs": ("revenue", "a:cost_of_sales_share"),
    "other_expenses": ("expenses", "costs"),
    "capex": ("revenue", "a:capex_share"),
    "depreciation": ("p:fixed_assets", "a:depreciation_rate"),
    "fixed_assets": ("p:fixed_assets", "capex", "depreciation"),
    "operating_profit": ("revenue", "expenses", "depreciation"),
    "debt": ("a:closing_debt",),
    "debt_movement": ("debt", "p:debt"),
    "interest": ("debt", "p:debt", "a:interest_rate"),
    "pretax": ("operating_profit", "interest"),
    "taxes": ("pretax", "a:tax_rate"),
    "profit": ("pretax", "taxes"),
    "dividends": ("profit", "a:dividend_payout"),
    "retained_earnings": ("p:retained_earnings", "profit", "dividends"),
    "receivables": ("revenue", "a:receivable_days"),
    "inventory": ("costs", "a:inventory_days"),
    "payables": ("costs", "a:payable_days"),
    "working_capital": ("receivables", "inventory", "payables"),
    "opening_wc": ("p:receivables", "p:inventory", "p:payables"),
    "wc_movement": ("working_capital", "opening_wc"),
    "operating": ("profit", "depreciation", "wc_movement"),
    "investing": ("capex",),
    "financing": ("debt_movement", "dividends"),
    "net_movement": ("operating", "investing", "financing"),
    "cash": ("p:cash", "net_movement"),
    "other_assets": ("p:other_assets",),
    "other_liabilities": ("p:other_liabilities",),
    "other_equity": ("p:other_equity",),
    "total_assets": (
        "cash",
        "receivables",
        "inventory",
        "fixed_assets",
        "other_assets",
    ),
    "total_liabilities": ("payables", "debt", "other_liabilities"),
    "total_equity": ("retained_earnings", "other_equity"),
}
OUTPUTS = {
    "income_statement": {
        "revenue": "revenue",
        "operating_expenses_before_depreciation": "expenses",
        "cost_of_sales": "costs",
        "other_operating_expenses": "other_expenses",
        "depreciation": "depreciation",
        "operating_profit": "operating_profit",
        "interest": "interest",
        "pretax_profit": "pretax",
        "taxes": "taxes",
        "net_income": "profit",
    },
    "balance_sheet": {name: name for name in OPENING if name != "revenue"}
    | {
        "other_assets": "other_assets",
        "other_liabilities": "other_liabilities",
        "other_equity": "other_equity",
    },
    "cash_flow": {
        "opening_cash": "p:cash",
        "operating": "operating",
        "investing": "investing",
        "financing": "financing",
        "net_movement": "net_movement",
        "closing_cash": "cash",
    },
}
SCHEDULES = {
    "working_capital": {
        "opening": "opening_wc",
        "receivables": "receivables",
        "inventory": "inventory",
        "payables": "payables",
        "closing": "working_capital",
        "movement": "wc_movement",
    },
    "fixed_assets": {
        "opening": "p:fixed_assets",
        "capex": "capex",
        "depreciation": "depreciation",
        "closing": "fixed_assets",
    },
    "debt": {
        "opening": "p:debt",
        "net_borrowing": "debt_movement",
        "interest": "interest",
        "closing": "debt",
    },
    "retained_earnings": {
        "opening": "p:retained_earnings",
        "profit": "profit",
        "dividends": "dividends",
        "closing": "retained_earnings",
    },
}
CHECKS = {
    "opening_balance_sheet": (
        "p:total_assets",
        "p:total_liabilities",
        "p:total_equity",
    ),
    "closing_balance_sheet": ("total_assets", "total_liabilities", "total_equity"),
    "cash_rollforward": ("cash", "p:cash", "net_movement"),
    "cash_matches_balance_sheet": ("cash",),
    "retained_earnings": (
        "retained_earnings",
        "p:retained_earnings",
        "profit",
        "dividends",
    ),
    "fixed_assets": ("fixed_assets", "p:fixed_assets", "capex", "depreciation"),
    "debt": ("debt", "p:debt", "debt_movement"),
}


def readiness(history: HistoricalInputs, model: Forecast) -> ForecastReadiness:
    if history.basis != model.basis or history.end != model.opening_end:
        raise ValueError("Readiness requires the forecast's historical basis and date")
    if any(
        model.opening.get(name) != item
        and (name not in model.opening or model.opening[name].source != "manual")
        for name, item in history.opening.items()
    ):
        raise ValueError("Historical opening inputs do not match the forecast")
    blocks: dict[tuple[date, str, str], list[BlockedProjection]] = {}

    def missing(end, kind, name):
        key = (end, kind, name)
        blocks[key] = []
        return {key}

    previous = {
        key: set()
        if key in model.opening
        else missing(history.end, "opening_balance", key)
        for key in OPENING
    }
    previous["other_assets"] = set.union(
        *(
            previous[k]
            for k in (
                "total_assets",
                "cash",
                "receivables",
                "inventory",
                "fixed_assets",
            )
        )
    )
    previous["other_liabilities"] = (
        previous["total_liabilities"] | previous["payables"] | previous["debt"]
    )
    previous["other_equity"] = previous["total_equity"] | previous["retained_earnings"]
    failed = []
    for year in model.years:
        unknown = {f"p:{name}": causes for name, causes in previous.items()}
        unknown.update(
            {
                f"a:{name}": set()
                if name in year.assumptions
                else missing(year.end, "annual_assumption", name)
                for name in ASSUMPTIONS
            }
        )
        for name, dependencies in DEPENDENCIES.items():
            unknown[name] = set.union(*(unknown[key] for key in dependencies))
        for name, dependencies in CHECKS.items():
            unknown[f"check:{name}"] = set.union(
                *(unknown[key] for key in dependencies)
            )
        sections = [
            (name, getattr(year, name), mapping) for name, mapping in OUTPUTS.items()
        ]
        sections += [
            (f"schedules.{name}", year.schedules[name], mapping)
            for name, mapping in SCHEDULES.items()
        ]
        sections.append(
            (
                "reconciliation",
                year.reconciliation,
                {name: f"check:{name}" for name in CHECKS},
            )
        )
        for section, amounts, mapping in sections:
            for name, node in mapping.items():
                causes = unknown[node]
                if bool(causes) != (amounts[name] is None):
                    raise ValueError(f"Readiness dependency mismatch: {section}.{name}")
                for cause in causes:
                    blocks[cause].append(
                        BlockedProjection(end=year.end, path=f"{section}.{name}")
                    )
        failed.extend(
            BlockedProjection(end=year.end, path=name)
            for name, difference in year.reconciliation.items()
            if difference not in (None, 0)
        )
        previous = {key: unknown[key] for key in previous}
    return ForecastReadiness(
        historical_opening=history.opening,
        selected_opening=model.opening,
        opening_overrides={
            name: item
            for name, item in model.opening.items()
            if item.source == "manual"
        },
        annual_assumptions={year.end: year.assumptions for year in model.years},
        requirements=tuple(
            MissingInput(
                kind=kind,
                name=name,
                end=end,
                reason=(
                    history.unavailable.get(name, "Supply an explicit opening amount")
                    if kind == "opening_balance"
                    else (
                        "Opt into the available historical suggestion or supply a manual assumption"
                        if name in history.suggestions
                        else history.unavailable.get(
                            name, "Supply an explicit annual assumption"
                        )
                    )
                ),
                blocks=tuple(projections),
            )
            for (end, kind, name), projections in blocks.items()
        ),
        complete=all(year.status == "complete" for year in model.years),
        failed_reconciliations=tuple(failed),
    )
