"""Typed public contracts for the shared Phase 5 advisory routes."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, JsonValue

from backend.app.analysis.corporate_financing import (
    FinancingCandidate,
    FinancingRequest,
)
from backend.app.analysis.counterfactual_credit import (
    AdvisorRequest,
    ConstraintDiagnostic,
    Counterfactual,
    InformationRequest,
    IsolatedRequirement,
)
from backend.app.analysis.deal_structuring import (
    CandidateStatus,
    DealCandidate,
    DealSearch,
)
from backend.app.db.advisory_repository import AdvisorySources, AdvisoryType

from .api import APIRequest, APIResponse, ExactDecimalStr, JobStatus


class DealConfiguration(APIRequest):
    advisory_type: Literal["deal_structuring"]
    inputs: DealSearch


class CounterfactualConfiguration(APIRequest):
    advisory_type: Literal["counterfactual_credit"]
    inputs: AdvisorRequest


class FinancingConfiguration(APIRequest):
    advisory_type: Literal["corporate_financing"]
    inputs: FinancingRequest


Configuration = Annotated[
    DealConfiguration | CounterfactualConfiguration | FinancingConfiguration,
    Field(discriminator="advisory_type"),
]


class AdvisoryConfigCreate(APIRequest):
    company_id: UUID
    name: str = Field(min_length=1, max_length=255)
    scope: Literal["consolidated", "standalone"]
    standard: str | None = Field(default=None, min_length=1, max_length=32)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    amount_unit: str = Field(min_length=1, max_length=64)
    period_end: date
    configuration: Configuration
    sources: AdvisorySources = Field(default_factory=AdvisorySources)
    change_reason: str = Field(
        default="Initial advisory configuration", min_length=1, max_length=2000
    )


class AdvisoryVersionCreate(APIRequest):
    configuration: Configuration
    change_reason: str = Field(min_length=1, max_length=2000)
    sources: AdvisorySources | None = None


class AdvisoryConfigHeader(APIResponse):
    id: UUID
    company_id: UUID
    advisory_type: AdvisoryType
    name: str
    scope: Literal["consolidated", "standalone"]
    standard: str | None
    currency: str
    amount_unit: str
    period_end: date
    current_version: int
    created_by: UUID | None
    created_at: datetime


class AdvisoryVersionHeader(APIResponse):
    id: UUID
    config_id: UUID
    version: int
    supersedes_id: UUID | None
    config_sha256: str
    analysis_run_id: UUID | None
    forecast_run_id: UUID | None
    credit_run_id: UUID | None
    change_reason: str
    created_by: UUID | None
    created_at: datetime


class AdvisoryVersionDetail(AdvisoryVersionHeader):
    advisory_type: AdvisoryType
    # Redacted D1 snapshot. Linked financial projections are addressed by their pins.
    inputs: dict[str, JsonValue]
    source_snapshots: dict[str, JsonValue]


class AdvisoryConfigDetail(AdvisoryConfigHeader):
    current: AdvisoryVersionDetail


class AdvisoryReadinessIssue(APIResponse):
    code: str
    message: str
    scenario: str | None = None
    period_end: date | None = None


class AdvisoryReadiness(APIResponse):
    config_version_id: UUID
    version: int
    config_sha256: str
    advisory_type: AdvisoryType
    eligible_for_execution: bool
    material_inputs_complete: bool
    issues: tuple[AdvisoryReadinessIssue, ...]


class AdvisorySubmit(APIRequest):
    version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class AdvisoryJobPin(APIRequest):
    config_id: UUID
    config_version_id: UUID
    version: int = Field(ge=1)
    config_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    advisory_type: AdvisoryType
    engine_version: str


class AdvisoryAccepted(AdvisoryJobPin):
    job_id: UUID
    job_type: Literal["advisory_run"] = "advisory_run"
    status: JobStatus
    advisory_run_id: UUID | None


Group = Literal["deal", "operational", "original"]


class SearchCounts(APIResponse):
    feasible: int
    infeasible: int
    incomplete: int
    invalid: int


class AdvisoryRunSummary(APIResponse):
    id: UUID
    company_id: UUID
    config_id: UUID
    config_version_id: UUID
    version: int
    config_sha256: str
    advisory_type: AdvisoryType
    engine_version: str
    currency: str
    amount_unit: str
    period_end: date
    input_sha256: str
    result_sha256: str
    total_search_space: ExactDecimalStr
    maximum_feasible_net_funding: ExactDecimalStr | None
    evaluated: int
    counts: SearchCounts
    truncated: bool
    created_by: UUID | None
    created_at: datetime


class AdvisoryRunDetail(AdvisoryRunSummary):
    scope: Literal["consolidated", "standalone"]
    standard: str | None
    sources: dict[str, JsonValue]
    disclosures: tuple[str, ...]


class AdvisoryCandidateSummary(APIResponse):
    ordinal: int
    group: Group
    status: CandidateStatus
    net_funding: ExactDecimalStr | None
    borrower_or_debt_cost: ExactDecimalStr | None
    bank_raroc: ExactDecimalStr | None
    bank_economic_profit: ExactDecimalStr | None
    expected_credit_loss: ExactDecimalStr | None
    dilution: ExactDecimalStr | None
    allocation: dict[str, ExactDecimalStr] | None = None


class PublicWacc(APIRequest):
    wacc: ExactDecimalStr
    equity_component: ExactDecimalStr
    after_tax_debt_component: ExactDecimalStr
    formula: str
    flags: tuple[str, ...]
    inputs: dict[str, JsonValue]


class FinancingCandidateView(FinancingCandidate):
    wacc: PublicWacc | None = None


class CounterfactualView(Counterfactual):
    revised_assessment: dict[str, JsonValue] | None = None


class DealCandidateDetail(APIResponse):
    advisory_type: Literal["deal_structuring"]
    summary: AdvisoryCandidateSummary
    result: DealCandidate


class CounterfactualCandidateDetail(APIResponse):
    advisory_type: Literal["counterfactual_credit"]
    summary: AdvisoryCandidateSummary
    result: CounterfactualView | DealCandidate


class FinancingCandidateDetail(APIResponse):
    advisory_type: Literal["corporate_financing"]
    summary: AdvisoryCandidateSummary
    result: FinancingCandidateView


AdvisoryCandidateDetail = Annotated[
    DealCandidateDetail | CounterfactualCandidateDetail | FinancingCandidateDetail,
    Field(discriminator="advisory_type"),
]


class AdvisoryFrontier(APIResponse):
    advisory_type: AdvisoryType
    method: Literal["pareto", "nondominated_changes", "weighted_ranking"]
    candidate_ordinals: tuple[int, ...]
    objective_directions: dict[str, Literal["minimize", "maximize"]]


class AdvisorySelection(APIResponse):
    purpose: str
    candidate_ordinal: int
    group: Group = "deal"
    binding_constraints: tuple[str, ...] = ()
    objective_gaps: dict[str, ExactDecimalStr] = Field(default_factory=dict)
    scenario_names: tuple[str, ...] = ()
    change_cost: ExactDecimalStr | None = None


class AdvisoryDiagnostics(APIResponse):
    advisory_type: AdvisoryType
    counts: SearchCounts
    evaluated: int
    evaluation_limit: int
    total_search_space: ExactDecimalStr
    coverage: ExactDecimalStr
    truncated: bool
    rejection_counts: dict[str, int]
    missing_counts: dict[str, int]
    constraint_diagnostics: tuple[ConstraintDiagnostic, ...] = ()
    isolated_requirements: tuple[IsolatedRequirement, ...] = ()
    information_requests: tuple[InformationRequest, ...] = ()
