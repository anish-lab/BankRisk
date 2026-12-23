"""Versioned API contracts for run snapshots and analytical results."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from .analysis import Basis, Evidence, FieldKey, PreparedField
from .api import APIRequest, APIResponse, ExactDecimalStr
from .catalog import StatementType
from .peers import CompanyPeerSummary, PeerMetricComparison
from .ratios import RatioResult
from .trends import (
    CAGRResult,
    ConsistencyIssue,
    ProfitVsCashResult,
    TrendSeriesSummary,
    YoYChange,
)
from .validation import ValidationResult
from .warnings import WarningSignal
from .working_capital import WorkingCapitalResult

Scope = Literal["consolidated", "standalone"]
RunStatus = Literal["pending", "running", "completed", "failed"]
TrendKind = Literal["series", "yoy", "cagr", "profit_vs_cash", "consistency"]
ResultStage = Literal["3B", "3C", "3D", "3E", "3F", "3G"]
TrendPayload = (
    TrendSeriesSummary | YoYChange | CAGRResult | ProfitVsCashResult | ConsistencyIssue
)
CalculationPayload = (
    ValidationResult
    | RatioResult
    | WorkingCapitalResult
    | TrendPayload
    | WarningSignal
    | PeerMetricComparison
)


class AnalysisRequest(APIRequest):
    company_ids: tuple[UUID, ...] | None = Field(
        default=None, min_length=1, max_length=100
    )
    scope: Scope | None = None
    balance_mode: Literal["average_balance", "ending_balance"] = "average_balance"
    peer_period_end: date | None = None
    peer_currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    peer_standard: str | None = Field(default="IND AS", max_length=32)
    peer_target_id: UUID | None = None
    allow_unconfirmed_standard: bool = False
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def check_companies(self):
        if self.idempotency_key and self.idempotency_key.startswith("worker:"):
            raise ValueError("Reserved idempotency key prefix")
        if self.company_ids and len(set(self.company_ids)) != len(self.company_ids):
            raise ValueError("Company IDs must be unique")
        if (
            self.company_ids
            and self.peer_target_id
            and self.peer_target_id not in self.company_ids
        ):
            raise ValueError("Peer target must be among requested companies")
        return self


class WarningSummary(APIResponse):
    threshold_version: str
    disclaimer: str
    suppressed_duplicates: int


class PeerSummary(APIResponse):
    formula_version: str
    statistical_methodology: str
    company_summaries: tuple[CompanyPeerSummary, ...]


class RunSummary(APIResponse):
    stage_counts: dict[str, int] = Field(default_factory=dict)
    statuses: dict[str, dict[str, int]] = Field(default_factory=dict)
    trend_formula_version: str | None = None
    warning_report: WarningSummary | None = None
    peer_report: PeerSummary | None = None
    failure_code: str | None = None


class AnalysisRunResponse(APIResponse):
    id: UUID
    run_type: str
    status: RunStatus
    created_by: UUID | None
    created_at: datetime
    threshold_version: str | None = None
    input_fingerprint: str | None = None
    artifact_hashes: dict[str, str] = Field(default_factory=dict)
    parameters: AnalysisRequest | None = None
    summary: RunSummary | None = None


class ResultItem[T](APIResponse):
    id: UUID
    result: T


class TrendItem(APIResponse):
    id: UUID
    kind: TrendKind
    result: TrendPayload


class CalculationResponse(APIResponse):
    id: UUID
    stage: ResultStage
    kind: TrendKind | None = None
    result: CalculationPayload


class PreparedStatementResponse(APIResponse):
    basis: Basis
    statement_type: StatementType
    start: date | None = None
    end: date
    fields: tuple[PreparedField, ...]


class SourceEvidenceEntry(APIResponse):
    key: FieldKey
    field_status: Literal["provisional", "insufficient_data", "review_required"]
    selected: bool
    evidence: Evidence


class ObservationRevision(APIResponse):
    id: UUID
    source_row_id: str
    code: str
    origin: str
    original_label: str | None
    raw_text: str | None
    reported_value: ExactDecimalStr | None
    normalized_value: ExactDecimalStr | None
    unit: str
    verification_status: str
    supersedes_id: UUID | None
    correction_reason: str | None


class SourceEvidenceResponse(APIResponse):
    observation_id: str
    entries: list[SourceEvidenceEntry]
    revisions: list[ObservationRevision] = Field(default_factory=list)


class ResultFilters(APIRequest):
    company_id: UUID | None = None
    period_end: date | None = None
    scope: Scope | None = None
    standard: str | None = Field(default=None, max_length=32)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    status: str | None = Field(default=None, max_length=32)
    metric_code: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
