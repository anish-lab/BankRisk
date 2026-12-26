"""Strict Pydantic API contracts for corporate portfolio risk, stress & optimization (Phase 6 D2)."""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field

from backend.app.analysis.portfolio_optimization import OptimizationOptions
from backend.app.analysis.portfolio_risk import MonetaryBasis, PortfolioRequest
from backend.app.analysis.portfolio_stress import (
    RankMetric,
    SensitivityAxis,
    StressOptions,
    StressScenario,
)
from backend.app.db.portfolio_repository import (
    BorrowerBinding,
    RunKind,
    RunStatus,
)
from backend.app.schemas.api import APIRequest, APIResponse, ExactDecimalStr

CandidateFeasibility = Literal["feasible", "infeasible", "incomplete", "invalid"]
PortfolioScope = Literal["total", "new"]


class PortfolioConfigCreate(APIRequest):
    name: str = Field(min_length=1, max_length=255)
    request: PortfolioRequest
    reporting_basis: MonetaryBasis
    borrowers: dict[str, BorrowerBinding] = Field(default_factory=dict)
    change_reason: str = Field(
        default="Initial portfolio configuration", min_length=1, max_length=1024
    )


class PortfolioVersionCreate(APIRequest):
    request: PortfolioRequest
    reporting_basis: MonetaryBasis
    borrowers: dict[str, BorrowerBinding] = Field(default_factory=dict)
    change_reason: str = Field(min_length=1, max_length=1024)


class AssessmentSubmitOptions(APIRequest):
    kind: Literal["assessment"] = "assessment"


class StressSubmitOptions(APIRequest):
    kind: Literal["stress"] = "stress"
    options: StressOptions = Field(default_factory=StressOptions)
    scenarios: tuple[StressScenario, ...] = ()
    forecast_versions: dict[str, UUID] = Field(default_factory=dict)
    metric: RankMetric = "expected_loss"


class SensitivitySubmitOptions(APIRequest):
    kind: Literal["sensitivity"] = "sensitivity"
    options: StressOptions = Field(default_factory=StressOptions)
    template: StressScenario
    axes: tuple[SensitivityAxis, ...] = Field(min_length=1, max_length=2)
    forecast_versions: dict[str, UUID] = Field(default_factory=dict)
    metric: RankMetric = "expected_loss"


class OptimizationSubmitOptions(APIRequest):
    kind: Literal["optimization"] = "optimization"
    options: OptimizationOptions
    opportunity_borrowers: dict[str, BorrowerBinding] = Field(default_factory=dict)
    forecast_versions: dict[str, UUID] = Field(default_factory=dict)
    affordability_runs: dict[str, UUID] = Field(default_factory=dict)


PortfolioSubmitExecution = Annotated[
    AssessmentSubmitOptions
    | StressSubmitOptions
    | SensitivitySubmitOptions
    | OptimizationSubmitOptions,
    Field(discriminator="kind"),
]


class PortfolioRunSubmit(APIRequest):
    version: int | None = Field(default=None, ge=1)
    execution: PortfolioSubmitExecution = Field(
        default_factory=AssessmentSubmitOptions
    )
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class PortfolioJobPin(APIRequest):
    config_id: UUID
    config_version_id: UUID
    version: int = Field(ge=1)
    config_sha256: str = Field(min_length=64, max_length=64)
    kind: RunKind
    engine_version: str = Field(min_length=1, max_length=32)
    input_sha256: str = Field(min_length=64, max_length=64)
    execution: dict[str, Any]


class PortfolioConfigHeader(APIResponse):
    id: UUID
    owner_id: UUID
    name: str
    current_version: int
    created_at: datetime


class PortfolioVersionHeader(APIResponse):
    id: UUID
    config_id: UUID
    version: int
    supersedes_id: UUID | None = None
    config_sha256: str
    valuation_date: date
    currency: str
    amount_unit: str
    change_reason: str
    created_by: UUID | None = None
    created_at: datetime


class PortfolioVersionDetail(PortfolioVersionHeader):
    portfolio: dict[str, Any]
    sources: dict[str, Any]


class PortfolioConfigDetail(PortfolioConfigHeader):
    current: PortfolioVersionDetail


class PortfolioReadinessIssue(APIResponse):
    code: str
    severity: Literal["info", "warning", "blocker"]
    message: str
    facility_id: str | None = None


class PortfolioReadiness(APIResponse):
    config_id: UUID
    version_id: UUID
    version: int
    config_sha256: str
    valuation_date: date
    reporting_basis: dict[str, str]
    facility_count: int
    borrower_count: int
    bound_borrower_count: int
    ready_for_complete_assessment: bool
    ready_for_partial_assessment: bool
    ready_for_stress_testing: bool
    ready_for_optimization: bool
    missing_risk_facilities: list[str]
    issues: list[PortfolioReadinessIssue]
    disclosures: list[str]


class PortfolioAccepted(APIResponse):
    job_id: UUID
    job_type: str
    status: str
    config_id: UUID
    config_version_id: UUID
    version: int
    config_sha256: str
    kind: RunKind
    engine_version: str
    input_sha256: str
    portfolio_run_id: UUID | None = None


class PortfolioRunHeader(APIResponse):
    id: UUID
    config_id: UUID
    config_version_id: UUID
    kind: RunKind
    engine_version: str
    status: RunStatus
    input_sha256: str
    result_sha256: str
    exposure_at_default: ExactDecimalStr | None = None
    expected_loss: ExactDecimalStr | None = None
    has_feasible: bool | None = None
    truncated: bool | None = None
    created_by: UUID | None = None
    created_at: datetime


class PortfolioRunDetail(PortfolioRunHeader):
    execution: dict[str, Any]
    result: dict[str, Any] | None = None
    disclosures: list[str]


class PortfolioExposureView(APIResponse):
    run_id: UUID
    kind: RunKind
    scenario: str | None = None
    ordinal: int | None = None
    scope: PortfolioScope | None = None
    data: dict[str, Any] | None = None
    disclosures: list[str]


class PortfolioScenarioList(APIResponse):
    run_id: UUID
    kind: RunKind
    ordinal: int | None = None
    scope: PortfolioScope | None = None
    baseline: dict[str, Any] | None = None
    scenarios: list[dict[str, Any]]
    rankings: list[dict[str, Any]] = Field(default_factory=list)
    disclosures: list[str]


class PortfolioSelectedAllocations(APIResponse):
    run_id: UUID
    kind: RunKind
    status: RunStatus
    truncated: bool | None = None
    has_feasible: bool | None = None
    frontiers: list[dict[str, Any]]
    disclosures: list[str]


class PortfolioPolicyDiagnostics(APIResponse):
    run_id: UUID
    kind: RunKind
    status: RunStatus
    diagnostics: dict[str, Any]
    disclosures: list[str]


class PortfolioEvidenceResponse(APIResponse):
    config_id: UUID
    version_id: UUID
    version: int
    evidence: dict[str, Any]
    disclosures: list[str]
