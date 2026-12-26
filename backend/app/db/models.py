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
    ForeignKeyConstraint,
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


class ForecastConfig(Base):
    """Logical forecast configuration header; assumption changes create new immutable versions."""

    __tablename__ = "forecast_configurations"
    __table_args__ = (
        CheckConstraint("scope IN ('consolidated', 'standalone')", name="valid_scope"),
        CheckConstraint(
            "horizon_years >= 3 AND horizon_years <= 5", name="valid_horizon"
        ),
        CheckConstraint("current_version >= 1", name="positive_current_version"),
        UniqueConstraint(
            "company_id", "name", name="uq_forecast_configs_company_name"
        ),
        Index("ix_forecast_configs_company_end", "company_id", "opening_end"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    standard: Mapped[str | None] = mapped_column(String(32))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    opening_end: Mapped[date] = mapped_column(Date, nullable=False)
    horizon_years: Mapped[int] = mapped_column(Integer, nullable=False)
    methodology_version: Mapped[str] = mapped_column(
        String(32), nullable=False, default="block-a-v1"
    )
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    company: Mapped[Company] = relationship()
    versions: Mapped[list["ForecastConfigVersion"]] = relationship(
        back_populates="config"
    )


class ForecastConfigVersion(Base):
    """Append-only immutable snapshot of historical inputs, overrides and assumptions."""

    __tablename__ = "forecast_config_versions"
    __table_args__ = (
        CheckConstraint("version >= 1", name="positive_version"),
        UniqueConstraint(
            "config_id", "version", name="uq_forecast_config_versions_num"
        ),
        Index("uq_forecast_config_versions_successor", "supersedes_id", unique=True),
        Index("ix_forecast_config_versions_sha", "config_id", "config_sha256"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    config_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("forecast_configurations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    supersedes_id: Mapped[UUID | None] = mapped_column(
        UUIDType,
        ForeignKey("forecast_config_versions.id", ondelete="RESTRICT"),
    )
    config_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    analysis_run_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("analysis_runs.id", ondelete="RESTRICT")
    )
    use_suggestions: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    monetary_quantum: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    historical_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONDoc, nullable=False
    )
    opening_overrides_json: Mapped[dict[str, Any]] = mapped_column(
        JSONDoc, nullable=False
    )
    annual_assumptions_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONDoc, nullable=False
    )
    scenarios_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONDoc, nullable=False
    )
    minimum_cash_json: Mapped[list[str] | None] = mapped_column(JSONDoc)
    change_reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    config: Mapped[ForecastConfig] = relationship(back_populates="versions")


class ForecastRun(Base):
    """Append-only execution record linking an immutable config version and engine version."""

    __tablename__ = "forecast_runs"
    __table_args__ = (
        CheckConstraint("status IN ('completed', 'failed')", name="valid_status"),
        UniqueConstraint(
            "config_version_id", "input_sha256", name="uq_forecast_runs_dedup"
        ),
        UniqueConstraint(
            "created_by", "idempotency_key", name="uq_forecast_runs_actor_key"
        ),
        Index(
            "ix_forecast_runs_version_created", "config_version_id", "created_at"
        ),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    config_version_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("forecast_config_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    input_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="completed")
    complete: Mapped[bool] = mapped_column(Boolean, nullable=False)
    has_unbalanced: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    config_version: Mapped[ForecastConfigVersion] = relationship()
    scenario_results: Mapped[list["ForecastScenarioResultRow"]] = relationship(
        back_populates="forecast_run"
    )


class ForecastScenarioResultRow(Base):
    """Append-only persisted scenario forecast, schedules, checks, readiness and funding."""

    __tablename__ = "forecast_scenario_results"
    __table_args__ = (
        CheckConstraint(
            "scenario_kind IN ('base', 'optimistic', 'pessimistic', 'custom')",
            name="valid_scenario_kind",
        ),
        CheckConstraint(
            "shortfall_timing IN ('identified', 'none', 'unknown')",
            name="valid_shortfall_timing",
        ),
        CheckConstraint(
            "borrowing_treatment IN ('scheduled_net_borrowing', 'no_positive_net_borrowing', 'unknown')",
            name="valid_borrowing_treatment",
        ),
        UniqueConstraint(
            "forecast_run_id", "scenario_name", name="uq_forecast_scenario_name"
        ),
        Index(
            "ix_forecast_scenario_run_kind", "forecast_run_id", "scenario_kind"
        ),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    forecast_run_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("forecast_runs.id", ondelete="RESTRICT"), nullable=False
    )
    scenario_name: Mapped[str] = mapped_column(String(128), nullable=False)
    scenario_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    complete: Mapped[bool] = mapped_column(Boolean, nullable=False)
    has_unbalanced: Mapped[bool] = mapped_column(Boolean, nullable=False)
    peak_funding_requirement: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    first_shortfall_date: Mapped[date | None] = mapped_column(Date)
    shortfall_timing: Mapped[str] = mapped_column(String(16), nullable=False)
    borrowing_treatment: Mapped[str] = mapped_column(String(32), nullable=False)
    scenario_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    forecast_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    readiness_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    funding_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    comparison_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONDoc, nullable=False
    )
    sensitivity_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)

    forecast_run: Mapped[ForecastRun] = relationship(back_populates="scenario_results")


class ValuationRun(Base):
    """Append-only valuation run referencing an immutable forecast/scenario snapshot."""

    __tablename__ = "valuation_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('complete', 'incomplete', 'unbalanced')",
            name="valid_valuation_status",
        ),
        UniqueConstraint(
            "company_id", "input_sha256", name="uq_valuation_runs_dedup"
        ),
        UniqueConstraint(
            "created_by", "idempotency_key", name="uq_valuation_runs_actor_key"
        ),
        Index("ix_valuation_runs_company_created", "company_id", "created_at"),
        Index("ix_valuation_runs_forecast", "forecast_run_id"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    forecast_run_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("forecast_runs.id", ondelete="RESTRICT")
    )
    scenario_result_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("forecast_scenario_results.id", ondelete="RESTRICT")
    )
    input_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    methodology_version: Mapped[str] = mapped_column(String(32), nullable=False)
    valuation_nature: Mapped[str] = mapped_column(String(64), nullable=False)
    valuation_date: Mapped[date | None] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    wacc: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    enterprise_value: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    equity_value: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    implied_value_per_share: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    assumptions_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    dcf_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    comparables_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONDoc)
    sensitivity_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    readiness_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


@event.listens_for(ForecastConfigVersion, "before_update")
@event.listens_for(ForecastConfigVersion, "before_delete")
def _forbid_forecast_version_mutation(mapper, connection, target):
    raise ValueError(
        "ForecastConfigVersion rows are append-only; append a new version instead"
    )


@event.listens_for(ForecastRun, "before_update")
@event.listens_for(ForecastRun, "before_delete")
def _forbid_forecast_run_mutation(mapper, connection, target):
    raise ValueError("ForecastRun rows are append-only and cannot be modified")


@event.listens_for(ForecastScenarioResultRow, "before_update")
@event.listens_for(ForecastScenarioResultRow, "before_delete")
def _forbid_scenario_result_mutation(mapper, connection, target):
    raise ValueError("ForecastScenarioResultRow rows are append-only")


@event.listens_for(ValuationRun, "before_update")
@event.listens_for(ValuationRun, "before_delete")
def _forbid_valuation_run_mutation(mapper, connection, target):
    raise ValueError("ValuationRun rows are append-only and cannot be modified")


class CreditConfig(Base):
    """Logical corporate-banking credit configuration header; revisions append versions."""

    __tablename__ = "credit_configurations"
    __table_args__ = (
        CheckConstraint("scope IN ('consolidated', 'standalone')", name="valid_scope"),
        CheckConstraint("current_version >= 1", name="positive_current_version"),
        UniqueConstraint("company_id", "name", name="uq_credit_configs_company_name"),
        Index("ix_credit_configs_company_end", "company_id", "period_end"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    standard: Mapped[str | None] = mapped_column(String(32))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    company: Mapped[Company] = relationship()
    versions: Mapped[list["CreditConfigVersion"]] = relationship(
        back_populates="config"
    )


class CreditConfigVersion(Base):
    """Append-only immutable snapshot of credit thresholds, debt schedules, loan & risk inputs."""

    __tablename__ = "credit_config_versions"
    __table_args__ = (
        CheckConstraint("version >= 1", name="positive_version"),
        UniqueConstraint("config_id", "version", name="uq_credit_config_versions_num"),
        Index("uq_credit_config_versions_successor", "supersedes_id", unique=True),
        Index("ix_credit_config_versions_sha", "config_id", "config_sha256"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    config_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("credit_configurations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    supersedes_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("credit_config_versions.id", ondelete="RESTRICT")
    )
    config_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    analysis_run_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("analysis_runs.id", ondelete="RESTRICT")
    )
    forecast_run_id: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("forecast_runs.id", ondelete="RESTRICT")
    )
    thresholds_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    existing_debt_schedule_json: Mapped[dict[str, Any]] = mapped_column(
        JSONDoc, nullable=False
    )
    proposed_loan_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    covenants_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    risk_and_collateral_json: Mapped[dict[str, Any]] = mapped_column(
        JSONDoc, nullable=False
    )
    economics_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    scenarios_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONDoc, nullable=False
    )
    change_reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    config: Mapped[CreditConfig] = relationship(back_populates="versions")


class CreditAssessmentRun(Base):
    """Append-only immutable corporate credit, loan, ECL, pricing and recommendation run."""

    __tablename__ = "credit_assessment_runs"
    __table_args__ = (
        CheckConstraint(
            "aggregate_status IN ('complete', 'provisional', 'incomplete')",
            name="valid_aggregate_status",
        ),
        UniqueConstraint(
            "config_version_id", "input_sha256", name="uq_credit_runs_dedup"
        ),
        UniqueConstraint(
            "created_by", "idempotency_key", name="uq_credit_runs_actor_key"
        ),
        Index(
            "ix_credit_runs_company_created", "company_id", "created_at"
        ),
        Index(
            "ix_credit_runs_version_created", "config_version_id", "created_at"
        ),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    config_version_id: Mapped[UUID] = mapped_column(
        UUIDType,
        ForeignKey("credit_config_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    company_id: Mapped[UUID] = mapped_column(
        UUIDType, ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    input_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    aggregate_status: Mapped[str] = mapped_column(String(16), nullable=False)
    aggregate_score: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    illustrative_tier: Mapped[str | None] = mapped_column(String(32))
    borrowing_capacity_status: Mapped[str | None] = mapped_column(String(32))
    max_affordable_borrowing: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    total_expected_credit_loss: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    raroc: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    break_even_rate: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    target_raroc_rate: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    recommendation_status: Mapped[str | None] = mapped_column(String(40))
    credit_assessment_json: Mapped[dict[str, Any]] = mapped_column(
        JSONDoc, nullable=False
    )
    loan_schedule_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    affordability_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    credit_risk_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    pricing_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    sensitivity_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    recommendation_json: Mapped[dict[str, Any] | None] = mapped_column(JSONDoc)
    disclosures_json: Mapped[list[str]] = mapped_column(JSONDoc, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


@event.listens_for(CreditConfigVersion, "before_update")
@event.listens_for(CreditConfigVersion, "before_delete")
def _forbid_credit_version_mutation(mapper, connection, target):
    raise ValueError(
        "CreditConfigVersion rows are append-only; append a new version instead"
    )


@event.listens_for(CreditAssessmentRun, "before_update")
@event.listens_for(CreditAssessmentRun, "before_delete")
def _forbid_credit_run_mutation(mapper, connection, target):
    raise ValueError("CreditAssessmentRun rows are append-only and cannot be modified")


class AdvisoryConfig(Base):
    """Identity and reporting basis for all three advisory engines."""

    __tablename__ = "advisory_configurations"
    __table_args__ = (
        CheckConstraint(
            "advisory_type IN ('deal_structuring', 'counterfactual_credit', 'corporate_financing')",
            name="valid_type",
        ),
        CheckConstraint("scope IN ('consolidated', 'standalone')", name="valid_scope"),
        CheckConstraint("current_version >= 1", name="positive_current_version"),
        UniqueConstraint("company_id", "advisory_type", "name", name="uq_advisory_config_name"),
    )
    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    company_id: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    advisory_type: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    standard: Mapped[str | None] = mapped_column(String(32))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount_unit: Mapped[str] = mapped_column(String(64), nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[UUID | None] = mapped_column(UUIDType, ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AdvisoryConfigVersion(Base):
    """Immutable configuration with pinned upstream snapshot references."""

    __tablename__ = "advisory_config_versions"
    __table_args__ = (
        CheckConstraint("version >= 1", name="positive_version"),
        UniqueConstraint("config_id", "version", name="uq_advisory_config_version"),
        UniqueConstraint("supersedes_id", name="uq_advisory_version_successor"),
    )
    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    config_id: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("advisory_configurations.id", ondelete="RESTRICT"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    supersedes_id: Mapped[UUID | None] = mapped_column(UUIDType, ForeignKey("advisory_config_versions.id", ondelete="RESTRICT"))
    config_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    analysis_run_id: Mapped[UUID | None] = mapped_column(UUIDType, ForeignKey("analysis_runs.id", ondelete="RESTRICT"))
    forecast_run_id: Mapped[UUID | None] = mapped_column(UUIDType, ForeignKey("forecast_runs.id", ondelete="RESTRICT"))
    credit_run_id: Mapped[UUID | None] = mapped_column(UUIDType, ForeignKey("credit_assessment_runs.id", ondelete="RESTRICT"))
    source_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    inputs_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    change_reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(UUIDType, ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    config: Mapped[AdvisoryConfig] = relationship()


class AdvisoryRun(Base):
    """Completed execution with an exact, ordered result envelope."""

    __tablename__ = "advisory_runs"
    __table_args__ = (
        UniqueConstraint("config_version_id", "input_sha256", name="uq_advisory_run_inputs"),
        CheckConstraint("evaluated BETWEEN 0 AND 1000", name="valid_evaluated"),
        CheckConstraint(
            "feasible >= 0 AND infeasible >= 0 AND incomplete >= 0 AND invalid >= 0 AND "
            "evaluated = feasible + infeasible + incomplete + invalid",
            name="valid_counts",
        ),
        Index("ix_advisory_runs_version_created", "config_version_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    config_version_id: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("advisory_config_versions.id", ondelete="RESTRICT"), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    input_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    result_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    total_search_space: Mapped[Decimal] = mapped_column(ExactDecimal(), nullable=False)
    max_feasible_net_funding: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    evaluated: Mapped[int] = mapped_column(Integer, nullable=False)
    feasible: Mapped[int] = mapped_column(Integer, nullable=False)
    infeasible: Mapped[int] = mapped_column(Integer, nullable=False)
    incomplete: Mapped[int] = mapped_column(Integer, nullable=False)
    invalid: Mapped[int] = mapped_column(Integer, nullable=False)
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(UUIDType, ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    config_version: Mapped[AdvisoryConfigVersion] = relationship()


class AdvisoryRunKey(Base):
    """An acknowledged actor key is bound even when the run was reused."""

    __tablename__ = "advisory_run_keys"
    actor_id: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("advisory_runs.id", ondelete="RESTRICT"), nullable=False)

    run: Mapped[AdvisoryRun] = relationship()


@event.listens_for(AdvisoryConfigVersion, "before_update")
@event.listens_for(AdvisoryConfigVersion, "before_delete")
@event.listens_for(AdvisoryRun, "before_update")
@event.listens_for(AdvisoryRun, "before_delete")
@event.listens_for(AdvisoryRunKey, "before_update")
@event.listens_for(AdvisoryRunKey, "before_delete")
def _forbid_advisory_history_mutation(mapper, connection, target):
    raise ValueError("Advisory history is append-only")


class PortfolioConfig(Base):
    """Owned logical portfolio. The current version advances under a row lock."""

    __tablename__ = "portfolio_configurations"
    __table_args__ = (
        UniqueConstraint("owner_id", "name", name="uq_portfolio_owner_name"),
        CheckConstraint("current_version >= 1", name="positive_current_version"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PortfolioVersion(Base):
    """Exact portfolio assumptions and checked upstream lineage."""

    __tablename__ = "portfolio_config_versions"
    __table_args__ = (
        UniqueConstraint("config_id", "version", name="uq_portfolio_version_number"),
        UniqueConstraint("config_id", "id", name="uq_portfolio_version_identity"),
        UniqueConstraint("supersedes_id", name="uq_portfolio_version_successor"),
        ForeignKeyConstraint(
            ["config_id", "supersedes_id"], ["portfolio_config_versions.config_id", "portfolio_config_versions.id"],
            name="fk_portfolio_same_config_predecessor", ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(version = 1 AND supersedes_id IS NULL) OR (version > 1 AND supersedes_id IS NOT NULL AND supersedes_id <> id)",
            name="valid_version_lineage",
        ),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    config_id: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("portfolio_configurations.id", ondelete="RESTRICT"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    supersedes_id: Mapped[UUID | None] = mapped_column(UUIDType)
    valuation_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount_unit: Mapped[str] = mapped_column(String(64), nullable=False)
    config_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    portfolio_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    source_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    change_reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PortfolioRun(Base):
    """Completed assessment, stress execution or optimization over a pinned version."""

    __tablename__ = "portfolio_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["config_id", "config_version_id"], ["portfolio_config_versions.config_id", "portfolio_config_versions.id"],
            name="fk_portfolio_run_same_config_version", ondelete="RESTRICT",
        ),
        UniqueConstraint("config_version_id", "input_sha256", name="uq_portfolio_run_inputs"),
        CheckConstraint("kind IN ('assessment', 'stress', 'sensitivity', 'optimization')", name="valid_kind"),
        CheckConstraint("status IN ('complete', 'incomplete', 'invalid')", name="valid_status"),
        Index("ix_portfolio_runs_config_created", "config_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    config_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    config_version_id: Mapped[UUID] = mapped_column(UUIDType, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    input_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    result_sha256: Mapped[str] = mapped_column(SHA256Type, nullable=False)
    exposure_at_default: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    expected_loss: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    has_feasible: Mapped[bool | None] = mapped_column(Boolean)
    truncated: Mapped[bool | None] = mapped_column(Boolean)
    execution_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSONDoc, nullable=False)
    created_by: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PortfolioRunKey(Base):
    """Immutable acknowledgement even when another actor already ran the same inputs."""

    __tablename__ = "portfolio_run_keys"
    actor_id: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(UUIDType, ForeignKey("portfolio_runs.id", ondelete="RESTRICT"), nullable=False)


@event.listens_for(PortfolioVersion, "before_update")
@event.listens_for(PortfolioVersion, "before_delete")
@event.listens_for(PortfolioRun, "before_update")
@event.listens_for(PortfolioRun, "before_delete")
@event.listens_for(PortfolioRunKey, "before_update")
@event.listens_for(PortfolioRunKey, "before_delete")
def _forbid_portfolio_history_mutation(mapper, connection, target):
    raise ValueError("Portfolio history is append-only")
