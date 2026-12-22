"""Immutable Stage 3E multi-period trend and growth analysis contracts."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field

from .analysis import Basis
from .catalog import Contract

Category = Literal[
    "revenue_profit", "margin", "balance_sheet", "debt", "cash_flow", "ratio"
]
Origin = Literal["reported", "calculated"]
Status = Literal["COMPUTED", "INSUFFICIENT_DATA", "REVIEW_REQUIRED", "NOT_APPLICABLE"]
DataQuality = Literal["validated", "provisional", "unavailable"]


class TrendPoint(Contract):
    start: date | None = None
    end: date
    period_days: int | None = None
    value: Decimal | None = None
    status: str
    data_quality: DataQuality
    origin: Origin
    observation_ids: tuple[str, ...] = ()
    document_sha256s: tuple[str, ...] = ()
    source_metric_id: str | None = None


class YoYChange(Contract):
    metric_code: str
    category: Category
    origin: Origin
    basis: Basis
    prior_start: date | None = None
    prior_end: date
    prior_days: int | None = None
    current_start: date | None = None
    current_end: date
    current_days: int | None = None
    prior_value: Decimal | None = None
    current_value: Decimal | None = None
    absolute_change: Decimal | None = None
    percent_change: Decimal | None = None
    bps_change: Decimal | None = None
    loss_outcome: Literal[
        "loss_narrowed",
        "loss_expanded",
        "loss_unchanged",
        "turned_profitable",
        "turned_loss",
        "not_applicable",
    ] = "not_applicable"
    status: Status
    percent_status: Literal["COMPUTED", "NOT_APPLICABLE"] = "NOT_APPLICABLE"
    data_quality: DataQuality
    deterioration_flags: tuple[str, ...] = ()
    consistency_flags: tuple[str, ...] = ()
    input_observation_ids: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


class CAGRResult(Contract):
    metric_code: str
    category: Category
    origin: Origin
    basis: Basis
    start_end: date
    end_end: date
    years: Decimal
    intervals: int
    is_five_year_window: bool
    start_value: Decimal | None = None
    end_value: Decimal | None = None
    value: Decimal | None = None
    status: Status
    data_quality: DataQuality
    input_observation_ids: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


class ProfitVsCashResult(Contract):
    basis: Basis
    prior_start: date | None = None
    prior_end: date
    current_start: date | None = None
    current_end: date
    pat_abs_change: Decimal | None = None
    pat_pct_change: Decimal | None = None
    cfo_abs_change: Decimal | None = None
    cfo_pct_change: Decimal | None = None
    growth_gap_pct: Decimal | None = None
    divergence_flag: Literal[
        "cfo_outpaced_profit",
        "profit_outpaced_cfo",
        "aligned",
        "sign_divergence",
        "unavailable",
    ]
    status: Status
    data_quality: DataQuality
    input_observation_ids: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


class ConsistencyIssue(Contract):
    company: str
    basis: Basis | None = None
    issue_type: Literal[
        "multiple_standards",
        "multiple_scopes",
        "multiple_currencies",
        "non_consecutive_period",
        "period_length_mismatch",
        "missing_intermediate_year",
        "restatement_conflict",
    ]
    detail: str
    affected_ends: tuple[date, ...] = ()


class TrendSeriesSummary(Contract):
    metric_code: str
    category: Category
    origin: Origin
    basis: Basis
    points: tuple[TrendPoint, ...]
    period_count: int
    available_count: int
    direction: Literal[
        "expanding",
        "contracting",
        "stable",
        "volatile",
        "loss_narrowing",
        "loss_expanding",
        "insufficient_history",
    ]
    consecutive_deterioration_years: int = 0
    deterioration_flags: tuple[str, ...] = ()


class TrendReport(Contract):
    stage: str = "3E"
    formula_version: str = "1.0"
    series: tuple[TrendSeriesSummary, ...] = Field(default_factory=tuple)
    yoy_changes: tuple[YoYChange, ...] = Field(default_factory=tuple)
    cagrs: tuple[CAGRResult, ...] = Field(default_factory=tuple)
    profit_vs_cash: tuple[ProfitVsCashResult, ...] = Field(default_factory=tuple)
    consistency_issues: tuple[ConsistencyIssue, ...] = Field(default_factory=tuple)
