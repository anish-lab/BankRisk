"""Pydantic v2 API request and response schemas for BankRisk FastAPI layer."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    field_validator,
)

UserRole = Literal["viewer", "analyst", "admin"]
DocumentFormat = Literal["pdf", "xlsx"]
JobStatus = Literal["pending", "running", "completed", "failed", "cancelled"]

# Preserve exact Decimal representation as JSON strings across the API boundary.
ExactDecimalStr = Annotated[
    Decimal,
    PlainSerializer(lambda v: format(v, "f"), return_type=str, when_used="json"),
]


class APIRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class APIResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ErrorDetail(APIResponse):
    code: str
    message: str
    details: Any = None


class ErrorEnvelope(APIResponse):
    error: ErrorDetail


class PageResponse[T](APIResponse):
    items: list[T]
    total: int
    limit: int
    offset: int


class HealthResponse(APIResponse):
    status: Literal["ok", "degraded"]
    version: str
    database: Literal["connected", "unavailable"]


# ---- Auth & Users ----
class RegisterRequest(APIRequest):
    email: str = Field(
        min_length=5, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )
    password: Annotated[
        str, StringConstraints(strip_whitespace=False, min_length=12, max_length=128)
    ]

    @field_validator("email")
    @classmethod
    def lower_email(cls, value: str) -> str:
        return value.lower()


class LoginRequest(APIRequest):
    email: str = Field(min_length=5, max_length=320)
    password: Annotated[
        str, StringConstraints(strip_whitespace=False, min_length=1, max_length=128)
    ]

    @field_validator("email")
    @classmethod
    def lower_email(cls, value: str) -> str:
        return value.lower()


class UserResponse(APIResponse):
    id: UUID
    email: str
    role: UserRole
    is_active: bool
    created_at: datetime


class RoleUpdateRequest(APIRequest):
    role: UserRole
    is_active: bool | None = None


# ---- Companies ----
class CompanyCreate(APIRequest):
    legal_name: str = Field(min_length=1, max_length=255)
    display_name: str | None = Field(default=None, max_length=255)
    country: str | None = Field(default=None, max_length=100)
    ticker: str | None = Field(default=None, max_length=32)
    exchange: str | None = Field(default=None, max_length=64)
    isin: str | None = Field(default=None, min_length=12, max_length=12)
    sector: str | None = Field(default=None, max_length=128)
    industry: str | None = Field(default=None, max_length=128)
    reporting_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class CompanyUpdate(APIRequest):
    display_name: str | None = Field(default=None, max_length=255)
    country: str | None = Field(default=None, max_length=100)
    ticker: str | None = Field(default=None, max_length=32)
    exchange: str | None = Field(default=None, max_length=64)
    isin: str | None = Field(default=None, min_length=12, max_length=12)
    sector: str | None = Field(default=None, max_length=128)
    industry: str | None = Field(default=None, max_length=128)
    reporting_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class CompanyResponse(APIResponse):
    id: UUID
    legal_name: str
    display_name: str | None = None
    country: str | None = None
    ticker: str | None = None
    exchange: str | None = None
    isin: str | None = None
    sector: str | None = None
    industry: str | None = None
    reporting_currency: str | None = None
    created_at: datetime
    updated_at: datetime


# ---- Documents ----
class DocumentResponse(APIResponse):
    id: UUID
    company_id: UUID
    sha256: str
    filename: str
    format: DocumentFormat
    size_bytes: int | None = None
    page_count: int | None = None
    fiscal_year_label: str | None = None
    uploaded_by: UUID | None = None
    uploaded_at: datetime


class DocumentUploadResponse(APIResponse):
    document: DocumentResponse
    created: bool
    duplicate_detected: bool


# ---- Persistent Processing Jobs ----
class JobCreate(APIRequest):
    document_id: UUID | None = None
    job_type: Literal["extract", "prepare", "validate", "pipeline", "peer_compare"]
    payload_json: dict[str, Any] | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class JobResult(APIResponse):
    document_id: UUID | None = None
    extraction_snapshot_id: UUID | None = None
    analysis_run_id: UUID | None = None
    forecast_run_id: UUID | None = None
    valuation_run_id: UUID | None = None
    credit_assessment_run_id: UUID | None = None
    advisory_run_id: UUID | None = None
    portfolio_run_id: UUID | None = None


class JobResponse(APIResponse):
    id: UUID
    document_id: UUID | None = None
    job_type: str
    status: JobStatus
    progress: int
    error_message: str | None = None
    payload_json: dict[str, Any] | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_by: UUID | None = None
    created_at: datetime
    attempt_count: int
    attempt_limit: int
    next_attempt_at: datetime | None = None
    heartbeat_at: datetime | None = None
    cancel_requested_at: datetime | None = None
    result_json: JobResult | None = None
