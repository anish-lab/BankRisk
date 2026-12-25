"""Add immutable corporate credit assessment, loan & pricing persistence tables (Phase 4 D1).

Revision ID: 0005_credit_assessment
Revises: 0004_forecast_valuation
"""

import sqlalchemy as sa

from alembic import op
from backend.app.db.base import ExactDecimal, JSONDoc, SHA256Type, UUIDType

revision = "0005_credit_assessment"
down_revision = "0004_forecast_valuation"
branch_labels = None
depends_on = None

_IMMUTABLE_TABLES = (
    "credit_config_versions",
    "credit_assessment_runs",
)


def upgrade():
    op.create_table(
        "credit_configurations",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "company_id",
            UUIDType,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("standard", sa.String(32)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column(
            "current_version", sa.Integer(), nullable=False, server_default="1"
        ),
        sa.Column(
            "created_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "scope IN ('consolidated', 'standalone')",
            name="ck_credit_configurations_valid_scope",
        ),
        sa.CheckConstraint(
            "current_version >= 1",
            name="ck_credit_configurations_positive_current_version",
        ),
        sa.UniqueConstraint(
            "company_id", "name", name="uq_credit_configs_company_name"
        ),
    )
    op.create_index(
        "ix_credit_configs_company_end",
        "credit_configurations",
        ["company_id", "period_end"],
    )

    op.create_table(
        "credit_config_versions",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "config_id",
            UUIDType,
            sa.ForeignKey("credit_configurations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "supersedes_id",
            UUIDType,
            sa.ForeignKey("credit_config_versions.id", ondelete="RESTRICT"),
        ),
        sa.Column("config_sha256", SHA256Type, nullable=False),
        sa.Column(
            "analysis_run_id",
            UUIDType,
            sa.ForeignKey("analysis_runs.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "forecast_run_id",
            UUIDType,
            sa.ForeignKey("forecast_runs.id", ondelete="RESTRICT"),
        ),
        sa.Column("thresholds_json", JSONDoc, nullable=False),
        sa.Column("existing_debt_schedule_json", JSONDoc, nullable=False),
        sa.Column("proposed_loan_json", JSONDoc),
        sa.Column("covenants_json", JSONDoc, nullable=False),
        sa.Column("risk_and_collateral_json", JSONDoc, nullable=False),
        sa.Column("economics_json", JSONDoc, nullable=False),
        sa.Column("scenarios_json", JSONDoc, nullable=False),
        sa.Column("change_reason", sa.Text(), nullable=False),
        sa.Column(
            "created_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "version >= 1", name="ck_credit_config_versions_positive_version"
        ),
        sa.UniqueConstraint(
            "config_id", "version", name="uq_credit_config_versions_num"
        ),
    )
    op.create_index(
        "uq_credit_config_versions_successor",
        "credit_config_versions",
        ["supersedes_id"],
        unique=True,
    )
    op.create_index(
        "ix_credit_config_versions_sha",
        "credit_config_versions",
        ["config_id", "config_sha256"],
    )

    op.create_table(
        "credit_assessment_runs",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "config_version_id",
            UUIDType,
            sa.ForeignKey("credit_config_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "company_id",
            UUIDType,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("input_sha256", SHA256Type, nullable=False),
        sa.Column("idempotency_key", sa.String(128)),
        sa.Column("engine_version", sa.String(32), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("aggregate_status", sa.String(16), nullable=False),
        sa.Column("aggregate_score", ExactDecimal()),
        sa.Column("illustrative_tier", sa.String(32)),
        sa.Column("borrowing_capacity_status", sa.String(32)),
        sa.Column("max_affordable_borrowing", ExactDecimal()),
        sa.Column("total_expected_credit_loss", ExactDecimal()),
        sa.Column("raroc", ExactDecimal()),
        sa.Column("break_even_rate", ExactDecimal()),
        sa.Column("target_raroc_rate", ExactDecimal()),
        sa.Column("recommendation_status", sa.String(40)),
        sa.Column("credit_assessment_json", JSONDoc, nullable=False),
        sa.Column("loan_schedule_json", JSONDoc),
        sa.Column("affordability_json", JSONDoc),
        sa.Column("credit_risk_json", JSONDoc),
        sa.Column("pricing_json", JSONDoc),
        sa.Column("sensitivity_json", JSONDoc),
        sa.Column("recommendation_json", JSONDoc),
        sa.Column("disclosures_json", JSONDoc, nullable=False),
        sa.Column(
            "created_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "aggregate_status IN ('complete', 'provisional', 'incomplete')",
            name="ck_credit_assessment_runs_valid_aggregate_status",
        ),
        sa.UniqueConstraint(
            "config_version_id", "input_sha256", name="uq_credit_runs_dedup"
        ),
        sa.UniqueConstraint(
            "created_by", "idempotency_key", name="uq_credit_runs_actor_key"
        ),
    )
    op.create_index(
        "ix_credit_runs_company_created",
        "credit_assessment_runs",
        ["company_id", "created_at"],
    )
    op.create_index(
        "ix_credit_runs_version_created",
        "credit_assessment_runs",
        ["config_version_id", "created_at"],
    )

    if op.get_bind().dialect.name == "postgresql":
        for table in _IMMUTABLE_TABLES:
            op.execute(
                f"CREATE TRIGGER trg_{table}_append_only "
                f"BEFORE UPDATE OR DELETE ON {table} "
                "FOR EACH ROW EXECUTE FUNCTION bankrisk_forbid_mutation();"
            )


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        for table in reversed(_IMMUTABLE_TABLES):
            op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_append_only ON {table}")

    for table in (
        "credit_assessment_runs",
        "credit_config_versions",
        "credit_configurations",
    ):
        op.drop_table(table)
