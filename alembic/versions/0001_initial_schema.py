"""Initial BankRisk Phase 3H-1 schema with exact Decimal and append-only triggers.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from backend.app.db.base import ExactDecimal, JSONDoc, SHA256Type, UUIDType

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_APPEND_ONLY_FN_SQL = """
CREATE OR REPLACE FUNCTION bankrisk_forbid_mutation()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Table % is append-only; insert a new row instead of %', TG_TABLE_NAME, TG_OP;
END;
$$ LANGUAGE plpgsql;
"""

_OBS_TRIGGER_SQL = """
CREATE TRIGGER trg_observations_append_only
BEFORE UPDATE OR DELETE ON observations
FOR EACH ROW EXECUTE FUNCTION bankrisk_forbid_mutation();
"""

_AUDIT_TRIGGER_SQL = """
CREATE TRIGGER trg_audit_events_append_only
BEFORE UPDATE OR DELETE ON audit_events
FOR EACH ROW EXECUTE FUNCTION bankrisk_forbid_mutation();
"""


def _is_postgres_sql() -> bool:
    ctx = op.get_context()
    return ctx.dialect.name == "postgresql"


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('viewer', 'analyst', 'admin')", name="valid_role"),
    )

    op.create_table(
        "companies",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column("legal_name", sa.String(255), nullable=False, unique=True),
        sa.Column("display_name", sa.String(255)),
        sa.Column("country", sa.String(100)),
        sa.Column("ticker", sa.String(32)),
        sa.Column("exchange", sa.String(64)),
        sa.Column("isin", sa.String(12), unique=True),
        sa.Column("sector", sa.String(128)),
        sa.Column("industry", sa.String(128)),
        sa.Column("reporting_currency", sa.String(3)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "documents",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "company_id",
            UUIDType,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("sha256", SHA256Type, nullable=False, unique=True),
        sa.Column("filename", sa.String(512), nullable=False),
        sa.Column("format", sa.String(16), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger()),
        sa.Column("page_count", sa.Integer()),
        sa.Column("fiscal_year_label", sa.String(32)),
        sa.Column(
            "uploaded_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("format IN ('pdf', 'xlsx')", name="valid_format"),
        sa.CheckConstraint("length(sha256) = 64", name="sha256_length"),
    )
    op.create_index("ix_documents_company_id", "documents", ["company_id"])

    op.create_table(
        "processing_jobs",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "document_id",
            UUIDType,
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
        ),
        sa.Column("job_type", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text()),
        sa.Column("payload_json", JSONDoc),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name="valid_job_status",
        ),
    )
    op.create_index("ix_processing_jobs_status", "processing_jobs", ["status"])

    op.create_table(
        "statements",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "company_id",
            UUIDType,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "document_id",
            UUIDType,
            sa.ForeignKey("documents.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("context_key", sa.String(255), nullable=False),
        sa.Column("statement_type", sa.String(32), nullable=False),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("period_type", sa.String(16), nullable=False),
        sa.Column("period_start", sa.Date()),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("fiscal_year", sa.String(32), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("reporting_unit", sa.String(16), nullable=False),
        sa.Column("accounting_standard", sa.String(32)),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("is_restated", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "document_id", "context_key", name="uq_statements_document_context"
        ),
        sa.CheckConstraint(
            "statement_type IN ('balance_sheet', 'income_statement', 'cash_flow')",
            name="valid_statement_type",
        ),
        sa.CheckConstraint("scope IN ('consolidated', 'standalone')", name="valid_scope"),
        sa.CheckConstraint(
            "period_type IN ('annual', 'quarterly', 'other')", name="valid_period_type"
        ),
        sa.CheckConstraint("version >= 1", name="positive_version"),
    )
    op.create_index(
        "ix_statements_company_period", "statements", ["company_id", "period_end"]
    )

    op.create_table(
        "observations",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "statement_id",
            UUIDType,
            sa.ForeignKey("statements.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("source_row_id", sa.String(128), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("original_label", sa.Text()),
        sa.Column("raw_text", sa.Text()),
        sa.Column("reported_value", ExactDecimal()),
        sa.Column("normalized_value", ExactDecimal()),
        sa.Column("unit", sa.String(16), nullable=False),
        sa.Column("origin", sa.String(32), nullable=False),
        sa.Column("source_json", JSONDoc),
        sa.Column("missing_reason", sa.Text()),
        sa.Column(
            "supersedes_id",
            UUIDType,
            sa.ForeignKey("observations.id", ondelete="RESTRICT"),
        ),
        sa.Column("correction_reason", sa.Text()),
        sa.Column("verification_status", sa.String(32), nullable=False),
        sa.Column(
            "created_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "statement_id", "source_row_id", name="uq_observations_stmt_source_row"
        ),
        sa.CheckConstraint(
            "origin IN ('extracted', 'calculated', 'estimated', 'manually_corrected')",
            name="valid_origin",
        ),
        sa.CheckConstraint(
            "verification_status IN ('unreviewed', 'review_required', 'verified', 'rejected')",
            name="valid_verification_status",
        ),
        sa.CheckConstraint(
            "unit IN ('units', 'thousands', 'lakhs', 'millions', 'crores', 'billions')",
            name="valid_unit",
        ),
        sa.CheckConstraint(
            "(reported_value IS NULL) OR (missing_reason IS NULL)",
            name="present_has_no_missing_reason",
        ),
    )
    op.create_index(
        "ix_observations_statement_code", "observations", ["statement_id", "code"]
    )
    op.create_index("ix_observations_supersedes", "observations", ["supersedes_id"])

    op.create_table(
        "manual_flags",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "observation_id",
            UUIDType,
            sa.ForeignKey("observations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("flagged", sa.Boolean(), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column(
            "created_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_manual_flags_observation_id", "manual_flags", ["observation_id"]
    )

    op.create_table(
        "presentation_contexts",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "document_id",
            UUIDType,
            sa.ForeignKey("documents.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("stage", sa.String(8), nullable=False),
        sa.Column("basis_json", JSONDoc, nullable=False),
        sa.Column("start_date", sa.Date()),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("pages_json", JSONDoc, nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("payload_json", JSONDoc, nullable=False),
        sa.Column(
            "reviewed_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("stage IN ('3B', '3C', '3D')", name="valid_stage"),
    )
    op.create_index(
        "ix_presentation_contexts_doc_stage",
        "presentation_contexts",
        ["document_id", "stage"],
    )

    op.create_table(
        "analysis_runs",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column("run_type", sa.String(16), nullable=False),
        sa.Column(
            "parent_run_id",
            UUIDType,
            sa.ForeignKey("analysis_runs.id", ondelete="SET NULL"),
        ),
        sa.Column("input_hashes_json", JSONDoc, nullable=False),
        sa.Column("threshold_version", sa.String(32)),
        sa.Column("parameters_json", JSONDoc),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("summary_json", JSONDoc),
        sa.Column(
            "created_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "run_type IN ('3A', '3B', '3C', '3D', '3E', '3F', '3G', 'pipeline')",
            name="valid_run_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed')",
            name="valid_run_status",
        ),
    )

    op.create_table(
        "validation_results",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "run_id",
            UUIDType,
            sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("validation_id", SHA256Type, nullable=False),
        sa.Column("rule_id", sa.String(16), nullable=False),
        sa.Column("basis_json", JSONDoc, nullable=False),
        sa.Column("period_start", sa.Date()),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("source_data_status", sa.String(32), nullable=False),
        sa.Column("actual", ExactDecimal()),
        sa.Column("expected", ExactDecimal()),
        sa.Column("difference", ExactDecimal()),
        sa.Column("tolerance", ExactDecimal()),
        sa.Column("rounding_outcome", sa.String(32)),
        sa.Column("payload_json", JSONDoc, nullable=False),
    )
    op.create_index(
        "ix_validation_results_run_rule", "validation_results", ["run_id", "rule_id"]
    )

    op.create_table(
        "metric_results",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "run_id",
            UUIDType,
            sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("stage", sa.String(4), nullable=False),
        sa.Column("metric_id", SHA256Type, nullable=False),
        sa.Column("metric_code", sa.String(64), nullable=False),
        sa.Column("category_or_group", sa.String(32), nullable=False),
        sa.Column(
            "company_id",
            UUIDType,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("standard", sa.String(32)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("period_start", sa.Date()),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("value", ExactDecimal()),
        sa.Column("numerator", ExactDecimal()),
        sa.Column("denominator", ExactDecimal()),
        sa.Column("pattern_label", sa.String(128)),
        sa.Column("unit", sa.String(16), nullable=False),
        sa.Column("is_proxy", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("data_quality", sa.String(16), nullable=False),
        sa.Column("payload_json", JSONDoc, nullable=False),
        sa.CheckConstraint("stage IN ('3C', '3D')", name="valid_stage"),
    )
    op.create_index(
        "ix_metric_results_company_metric",
        "metric_results",
        ["company_id", "metric_code", "period_end"],
    )

    op.create_table(
        "trend_results",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "run_id",
            UUIDType,
            sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column(
            "company_id",
            UUIDType,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("scope", sa.String(32)),
        sa.Column("standard", sa.String(32)),
        sa.Column("currency", sa.String(3)),
        sa.Column("metric_code", sa.String(64)),
        sa.Column("start_end", sa.Date()),
        sa.Column("end_end", sa.Date()),
        sa.Column("status", sa.String(32)),
        sa.Column("data_quality", sa.String(16)),
        sa.Column("payload_json", JSONDoc, nullable=False),
        sa.CheckConstraint(
            "kind IN ('yoy', 'cagr', 'profit_vs_cash', 'series', 'consistency')",
            name="valid_kind",
        ),
    )
    op.create_index("ix_trend_results_run_kind", "trend_results", ["run_id", "kind"])

    op.create_table(
        "warning_signals",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "run_id",
            UUIDType,
            sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("warning_id", SHA256Type, nullable=False),
        sa.Column("dedup_key", sa.Text(), nullable=False),
        sa.Column(
            "company_id",
            UUIDType,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("rule_id", sa.String(16), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("signal_kind", sa.String(16), nullable=False),
        sa.Column("severity", sa.String(16)),
        sa.Column("persistence", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("period_end", sa.Date()),
        sa.Column("observed_value", ExactDecimal()),
        sa.Column("threshold_value", ExactDecimal()),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("payload_json", JSONDoc, nullable=False),
        sa.CheckConstraint(
            "signal_kind IN ('financial_risk', 'data_quality')",
            name="valid_signal_kind",
        ),
    )
    op.create_index(
        "ix_warning_signals_run_kind",
        "warning_signals",
        ["run_id", "signal_kind", "severity"],
    )

    op.create_table(
        "peer_comparisons",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "run_id",
            UUIDType,
            sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("comparison_id", SHA256Type, nullable=False),
        sa.Column(
            "target_company_id",
            UUIDType,
            sa.ForeignKey("companies.id", ondelete="SET NULL"),
        ),
        sa.Column("metric_code", sa.String(64), nullable=False),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("reference_standard", sa.String(32)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("allow_unconfirmed_standard", sa.Boolean(), nullable=False),
        sa.Column("eligible_count", sa.Integer(), nullable=False),
        sa.Column("excluded_count", sa.Integer(), nullable=False),
        sa.Column("median_value", ExactDecimal()),
        sa.Column("q1_value", ExactDecimal()),
        sa.Column("q3_value", ExactDecimal()),
        sa.Column("target_rank", sa.Integer()),
        sa.Column("target_percentile", ExactDecimal()),
        sa.Column("position", sa.String(32), nullable=False),
        sa.Column("comparison_quality", sa.String(16), nullable=False),
        sa.Column("payload_json", JSONDoc, nullable=False),
    )
    op.create_index(
        "ix_peer_comparisons_run_metric", "peer_comparisons", ["run_id", "metric_code"]
    )

    op.create_table(
        "audit_events",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "actor_id", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("entity_type", sa.String(64), nullable=False),
        sa.Column("entity_id", sa.String(128), nullable=False),
        sa.Column("before_json", JSONDoc),
        sa.Column("after_json", JSONDoc),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_audit_events_entity", "audit_events", ["entity_type", "entity_id"]
    )

    if _is_postgres_sql():
        op.execute(_APPEND_ONLY_FN_SQL)
        op.execute(_OBS_TRIGGER_SQL)
        op.execute(_AUDIT_TRIGGER_SQL)


def downgrade() -> None:
    if _is_postgres_sql():
        op.execute("DROP TRIGGER IF EXISTS trg_audit_events_append_only ON audit_events")
        op.execute("DROP TRIGGER IF EXISTS trg_observations_append_only ON observations")
        op.execute("DROP FUNCTION IF EXISTS bankrisk_forbid_mutation()")

    for table in (
        "audit_events",
        "peer_comparisons",
        "warning_signals",
        "trend_results",
        "metric_results",
        "validation_results",
        "analysis_runs",
        "presentation_contexts",
        "manual_flags",
        "observations",
        "statements",
        "processing_jobs",
        "documents",
        "companies",
        "users",
    ):
        op.drop_table(table)
