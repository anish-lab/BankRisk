"""SQLAlchemy 2 ORM models for BankRisk (PostgreSQL 16 native, exact Decimal)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, ExactDecimal, JSONDoc, SHA256Type, UUIDType


def utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('viewer', 'analyst', 'admin')", name="valid_role"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="viewer")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    legal_name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(255))
    country: Mapped[str | None] = mapped_column(String(100))
    ticker: Mapped[str | None] = mapped_column(String(32))
    exchange: Mapped[str | None] = mapped_column(String(64))
    isin: Mapped[str | None] = mapped_column(String(12), unique=True)
    sector: Mapped[str | None] = mapped_column(String(128))
    industry: Mapped[str | None] = mapped_column(String(128))
    reporting_currency: Mapped[str | None] = mapped_column(String(3))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    documents: Mapped[list["Document"]] = relationship(back_populates="company")
    statements: Mapped[list["Statement"]] = relationship(back_populates="company")


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint("format IN ('pdf', 'xlsx')", name="valid_format"),
        CheckConstraint("length(sha256) = 64", name="sha256_length"),
        Index("ix_documents_company_id", "company_id"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    sha256: Mapped[str] = mapped_column(SHA256Type, unique=True, nullable=False)
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    format: Mapped[str] = mapped_column(String(16), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    page_count: Mapped[int | None] = mapped_column(Integer)
    fiscal_year_label: Mapped[str | None] = mapped_column(String(32))
    uploaded_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    company: Mapped[Company] = relationship(back_populates="documents")
    statements: Mapped[list["Statement"]] = relationship(back_populates="document")


class ProcessingJob(Base):
    """Persistent DB-backed job record (survives application restarts)."""

    __tablename__ = "processing_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name="valid_job_status",
        ),
        Index("ix_processing_jobs_status", "status"),
        Index("ix_processing_jobs_claim", "status", "next_attempt_at", "created_at"),
        Index("ix_processing_jobs_lease", "status", "lease_expires_at"),
        UniqueConstraint(
            "created_by", "idempotency_key", name="uq_processing_jobs_actor_key"
        ),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    document_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("documents.id", ondelete="SET NULL")
    )
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    attempt_limit: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default="3"
    )
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None] = mapped_column(UUIDType)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    analysis_run_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("analysis_runs.id", ondelete="RESTRICT")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class ExtractionSnapshot(Base):
    """Immutable extraction export and the exact Stage 3A input context."""

    __tablename__ = "extraction_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "snapshot_sha256", name="uq_extraction_snapshot"
        ),
        Index("ix_extraction_snapshots_document_created", "document_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("documents.id", ondelete="RESTRICT"), nullable=False
    )
    snapshot_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    export_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    export_path: Mapped[str] = mapped_column(Text, nullable=False)
    document_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    primary_period_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    reference_inputs_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONDoc, nullable=False
    )
    flag_ids_json: Mapped[list[str]] = mapped_column(JSONDoc, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    document: Mapped[Document] = relationship()


class Statement(Base):
    __tablename__ = "statements"
    __table_args__ = (
        CheckConstraint(
            "statement_type IN ('balance_sheet', 'income_statement', 'cash_flow')",
            name="valid_statement_type",
        ),
        CheckConstraint("scope IN ('consolidated', 'standalone')", name="valid_scope"),
        CheckConstraint(
            "period_type IN ('annual', 'quarterly', 'other')", name="valid_period_type"
        ),
        CheckConstraint("version >= 1", name="positive_version"),
        # Natural key prevents duplicate statement headers per document & period.
        # Empty-string fallback key stored in context_key guarantees uniqueness even when
        # period_start or accounting_standard is NULL on PostgreSQL and SQLite alike.
        UniqueConstraint(
            "document_id",
            "context_key",
            name="uq_statements_document_context",
        ),
        Index("ix_statements_company_period", "company_id", "period_end"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    document_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("documents.id", ondelete="RESTRICT"), nullable=False
    )
    context_key: Mapped[str] = mapped_column(String(255), nullable=False)
    statement_type: Mapped[str] = mapped_column(String(32), nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    period_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="annual"
    )
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    fiscal_year: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    reporting_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    accounting_standard: Mapped[str | None] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_restated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    company: Mapped[Company] = relationship(back_populates="statements")
    document: Mapped[Document] = relationship(back_populates="statements")
    observations: Mapped[list["Observation"]] = relationship(back_populates="statement")


class Observation(Base):
    """Append-only financial observation record. Never mutate or delete in place."""

    __tablename__ = "observations"
    __table_args__ = (
        CheckConstraint(
            "origin IN ('extracted', 'calculated', 'estimated', 'manually_corrected')",
            name="valid_origin",
        ),
        CheckConstraint(
            "verification_status IN ('unreviewed', 'review_required', 'verified', 'rejected')",
            name="valid_verification_status",
        ),
        CheckConstraint(
            "unit IN ('units', 'thousands', 'lakhs', 'millions', 'crores', 'billions')",
            name="valid_unit",
        ),
        CheckConstraint(
            "(reported_value IS NULL) OR (missing_reason IS NULL)",
            name="present_has_no_missing_reason",
        ),
        UniqueConstraint(
            "statement_id", "source_row_id", name="uq_observations_stmt_source_row"
        ),
        Index("uq_observations_successor", "supersedes_id", unique=True),
        Index("ix_observations_statement_code", "statement_id", "code"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    statement_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("statements.id", ondelete="RESTRICT"), nullable=False
    )
    # Deterministic upstream row ID (or correction key) for idempotent imports.
    source_row_id: Mapped[str] = mapped_column(String(128), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    original_label: Mapped[str | None] = mapped_column(Text)
    raw_text: Mapped[str | None] = mapped_column(Text)
    reported_value: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    normalized_value: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    origin: Mapped[str] = mapped_column(String(32), nullable=False)
    source_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    missing_reason: Mapped[str | None] = mapped_column(Text)
    supersedes_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("observations.id", ondelete="RESTRICT")
    )
    correction_reason: Mapped[str | None] = mapped_column(Text)
    verification_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unreviewed"
    )
    created_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    statement: Mapped[Statement] = relationship(back_populates="observations")


class ManualFlag(Base):
    __tablename__ = "manual_flags"
    __table_args__ = (Index("ix_manual_flags_observation_id", "observation_id"),)

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    observation_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("observations.id", ondelete="RESTRICT"), nullable=False
    )
    flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class PresentationContext(Base):
    __tablename__ = "presentation_contexts"
    __table_args__ = (
        CheckConstraint("stage IN ('3B', '3C', '3D')", name="valid_stage"),
        Index("ix_presentation_contexts_doc_stage", "document_id", "stage"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("documents.id", ondelete="RESTRICT"), nullable=False
    )
    stage: Mapped[str] = mapped_column(String(8), nullable=False)
    basis_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    pages_json: Mapped[list[int]] = mapped_column(JSONDoc, nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    reviewed_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class AnalysisRun(Base):
    __tablename__ = "analysis_runs"
    __table_args__ = (
        CheckConstraint(
            "run_type IN ('3A', '3B', '3C', '3D', '3E', '3F', '3G', 'pipeline')",
            name="valid_run_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed')",
            name="valid_run_status",
        ),
        Index(
            "ix_analysis_runs_actor_type_created",
            "created_by",
            "run_type",
            "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    run_type: Mapped[str] = mapped_column(String(16), nullable=False)
    parent_run_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("analysis_runs.id", ondelete="SET NULL")
    )
    input_hashes_json: Mapped[dict[str, Any]] = mapped_column(
        JSONDoc, nullable=False, default=dict
    )
    threshold_version: Mapped[str | None] = mapped_column(String(32))
    parameters_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    created_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class ValidationResultRow(Base):
    __tablename__ = "validation_results"
    __table_args__ = (Index("ix_validation_results_run_rule", "run_id", "rule_id"),)

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False
    )
    validation_id: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    rule_id: Mapped[str] = mapped_column(String(16), nullable=False)
    basis_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    source_data_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actual: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    expected: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    difference: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    tolerance: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    rounding_outcome: Mapped[str | None] = mapped_column(String(32))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)


class MetricResultRow(Base):
    """Unified indexed storage for Stage 3C ratios and Stage 3D WC/CF metrics."""

    __tablename__ = "metric_results"
    __table_args__ = (
        CheckConstraint("stage IN ('3C', '3D')", name="valid_stage"),
        Index(
            "ix_metric_results_company_metric",
            "company_id",
            "metric_code",
            "period_end",
        ),
        Index("ix_metric_results_run_stage", "run_id", "stage"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False
    )
    stage: Mapped[str] = mapped_column(String(4), nullable=False)
    metric_id: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    metric_code: Mapped[str] = mapped_column(String(64), nullable=False)
    category_or_group: Mapped[str] = mapped_column(String(32), nullable=False)
    company_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    standard: Mapped[str | None] = mapped_column(String(32))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    numerator: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    denominator: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    pattern_label: Mapped[str | None] = mapped_column(String(128))
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    is_proxy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    data_quality: Mapped[str] = mapped_column(String(16), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)


class TrendResultRow(Base):
    __tablename__ = "trend_results"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('yoy', 'cagr', 'profit_vs_cash', 'series', 'consistency')",
            name="valid_kind",
        ),
        Index("ix_trend_results_run_kind", "run_id", "kind"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    company_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    scope: Mapped[str | None] = mapped_column(String(32))
    standard: Mapped[str | None] = mapped_column(String(32))
    currency: Mapped[str | None] = mapped_column(String(3))
    metric_code: Mapped[str | None] = mapped_column(String(64))
    start_end: Mapped[date | None] = mapped_column(Date)
    end_end: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str | None] = mapped_column(String(32))
    data_quality: Mapped[str | None] = mapped_column(String(16))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)


class WarningSignalRow(Base):
    __tablename__ = "warning_signals"
    __table_args__ = (
        CheckConstraint(
            "signal_kind IN ('financial_risk', 'data_quality')",
            name="valid_signal_kind",
        ),
        Index("ix_warning_signals_run_kind", "run_id", "signal_kind", "severity"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False
    )
    warning_id: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    dedup_key: Mapped[str] = mapped_column(Text, nullable=False)
    company_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    rule_id: Mapped[str] = mapped_column(String(16), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    signal_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    severity: Mapped[str | None] = mapped_column(String(16))
    persistence: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    period_end: Mapped[date | None] = mapped_column(Date)
    observed_value: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    threshold_value: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)


class PeerComparisonRow(Base):
    __tablename__ = "peer_comparisons"
    __table_args__ = (Index("ix_peer_comparisons_run_metric", "run_id", "metric_code"),)

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False
    )
    comparison_id: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    target_company_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("companies.id", ondelete="SET NULL")
    )
    metric_code: Mapped[str] = mapped_column(String(64), nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    reference_standard: Mapped[str | None] = mapped_column(String(32))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    allow_unconfirmed_standard: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    eligible_count: Mapped[int] = mapped_column(Integer, nullable=False)
    excluded_count: Mapped[int] = mapped_column(Integer, nullable=False)
    median_value: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    q1_value: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    q3_value: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    target_rank: Mapped[int | None] = mapped_column(Integer)
    target_percentile: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    position: Mapped[str] = mapped_column(String(32), nullable=False)
    comparison_quality: Mapped[str] = mapped_column(String(16), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)


class AuditEvent(Base):
    """Append-only immutable audit trail for uploads, corrections, flags and runs."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_entity", "entity_type", "entity_id"),)

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    actor_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(128), nullable=False)
    before_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    after_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


# Enforce append-only semantics in ORM across ALL dialects (PostgreSQL also installs
# DB-level triggers in Alembic migration 0001_initial_schema.py).
@event.listens_for(Observation, "before_update")
@event.listens_for(Observation, "before_delete")
def _forbid_observation_mutation(mapper, connection, target):
    raise ValueError(
        "Observation rows are append-only; insert a new row with supersedes_id instead"
    )


@event.listens_for(AuditEvent, "before_update")
@event.listens_for(AuditEvent, "before_delete")
def _forbid_audit_mutation(mapper, connection, target):
    raise ValueError(
        "AuditEvent rows are append-only and cannot be modified or deleted"
    )


@event.listens_for(ExtractionSnapshot, "before_update")
@event.listens_for(ExtractionSnapshot, "before_delete")
def _forbid_snapshot_mutation(mapper, connection, target):
    raise ValueError("ExtractionSnapshot rows are append-only")


@event.listens_for(ManualFlag, "before_update")
@event.listens_for(ManualFlag, "before_delete")
def _forbid_flag_mutation(mapper, connection, target):
    raise ValueError("ManualFlag rows are append-only")
