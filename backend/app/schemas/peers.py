"""Immutable Stage 3G peer comparison and analytical benchmarking contracts."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field

from .catalog import Contract

MetricDirection = Literal["higher_is_better", "lower_is_better", "contextual"]
PositionLabel = Literal[
    "relative_strength",
    "near_peer_median",
    "relative_weakness",
    "contextual",
    "insufficient_peers",
    "target_excluded",
]
ComparisonQuality = Literal["validated", "provisional", "unavailable"]


class PeerObservation(Contract):
    company: str
    scope: Literal["consolidated", "standalone"]
    standard: str | None = None
    currency: str
    period_end: date
    value: Decimal
    status: str
    data_quality: Literal["validated", "provisional", "unavailable"]
    source_id: str | None = None
    observation_ids: tuple[str, ...] = ()
    period_gap_days: int = 0


class ExcludedPeer(Contract):
    company: str
    reason: str
    detail: str
    source_status: str | None = None
    standard: str | None = None
    currency: str | None = None
    period_end: date | None = None


class PeerMetricComparison(Contract):
    comparison_id: str
    metric_code: str
    domain: Literal[
        "liquidity",
        "profitability",
        "leverage",
        "working_capital",
        "cash_flow",
        "five_year_performance",
    ]
    direction: MetricDirection
    is_proxy: bool = False
    unit: str
    scope: Literal["consolidated", "standalone"]
    reference_standard: str | None = None
    currency: str
    period_end: date
    max_period_gap_days: int = 0
    unconfirmed_standard_included: bool = False
    methodology: str
    peers_requested: int
    eligible_count: int
    excluded_count: int
    included_peers: tuple[PeerObservation, ...] = ()
    excluded_peers: tuple[ExcludedPeer, ...] = ()
    min_value: Decimal | None = None
    q1_value: Decimal | None = None
    median_value: Decimal | None = None
    q3_value: Decimal | None = None
    max_value: Decimal | None = None
    iqr_value: Decimal | None = None
    target_company: str | None = None
    target_value: Decimal | None = None
    target_rank: int | None = None
    target_percentile: Decimal | None = None
    delta_vs_median: Decimal | None = None
    bps_vs_median: Decimal | None = None
    position: PositionLabel = "insufficient_peers"
    explanation: str
    comparison_quality: ComparisonQuality
    assumptions: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


class CompanyPeerSummary(Contract):
    company: str
    scope: Literal["consolidated", "standalone"]
    period_end: date
    strengths: tuple[str, ...] = ()
    weaknesses: tuple[str, ...] = ()
    contextual_metrics: tuple[str, ...] = ()
    unavailable_or_excluded: tuple[str, ...] = ()


class PeerComparisonReport(Contract):
    stage: str = "3G"
    formula_version: str = "1.0"
    statistical_methodology: str
    comparisons: tuple[PeerMetricComparison, ...] = Field(default_factory=tuple)
    company_summaries: tuple[CompanyPeerSummary, ...] = Field(default_factory=tuple)
