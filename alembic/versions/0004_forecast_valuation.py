"""Add immutable forecast and valuation persistence tables (Block D2).

Revision ID: 0004_forecast_valuation
Revises: 0003_processing_worker
"""

import sqlalchemy as sa

from alembic import op
from backend.app.db.base import ExactDecimal, JSONDoc, SHA256Type, UUIDType

revision = "0004_forecast_valuation"
down_revision = "0003_processing_worker"
branch_labels = None
depends_on = None

_IMMUTABLE_TABLES = (
    "forecast_config_versions",
    "forecast_runs",
    "forecast_scenario_results",
    "valuation_runs",
)


def upgrade():
    op.create_table(
        "forecast_configurations",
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
        sa.Column("opening_end", sa.Date(), nullable=False),
        sa.Column("horizon_years", sa.Integer(), nullable=False),
        sa.Column(
            "methodology_version",
            sa.String(32),
            nullable=False,
            server_default="block-a-v1",
        ),
        sa.Column(
            "current_version", sa.Integer(), nullable=False, server_default="1"
        ),
        sa.Column(
            "created_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "scope IN ('consolidated', 'standalone')", name="ck_forecast_configurations_valid_scope"
        ),
        sa.CheckConstraint(
            "horizon_years >= 3 AND horizon_years <= 5",
            name="ck_forecast_configurations_valid_horizon",
        ),
        sa.CheckConstraint(
            "current_version >= 1",
            name="ck_forecast_configurations_positive_current_version",
        ),
        sa.UniqueConstraint(
            "company_id", "name", name="uq_forecast_configs_company_name"
        ),
    )
    op.create_index(
        "ix_forecast_configs_company_end",
        "forecast_configurations",
        ["company_id", "opening_end"],
    )

    op.create_table(
        "forecast_config_versions",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "config_id",
            UUIDType,
            sa.ForeignKey("forecast_configurations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "supersedes_id",
            UUIDType,
            sa.ForeignKey("forecast_config_versions.id", ondelete="RESTRICT"),
        ),
        sa.Column("config_sha256", SHA256Type, nullable=False),
        sa.Column(
            "analysis_run_id",
            UUIDType,
            sa.ForeignKey("analysis_runs.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "use_suggestions",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("monetary_quantum", ExactDecimal(), nullable=False),
        sa.Column("historical_snapshot_json", JSONDoc, nullable=False),
        sa.Column("opening_overrides_json", JSONDoc, nullable=False),
        sa.Column("annual_assumptions_json", JSONDoc, nullable=False),
        sa.Column("scenarios_json", JSONDoc, nullable=False),
        sa.Column("minimum_cash_json", JSONDoc),
        sa.Column("change_reason", sa.Text(), nullable=False),
        sa.Column(
            "created_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "version >= 1", name="ck_forecast_config_versions_positive_version"
        ),
        sa.UniqueConstraint(
            "config_id", "version", name="uq_forecast_config_versions_num"
        ),
    )
    op.create_index(
        "uq_forecast_config_versions_successor",
        "forecast_config_versions",
        ["supersedes_id"],
        unique=True,
    )
    op.create_index(
        "ix_forecast_config_versions_sha",
        "forecast_config_versions",
        ["config_id", "config_sha256"],
    )

    op.create_table(
        "forecast_runs",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "config_version_id",
            UUIDType,
            sa.ForeignKey("forecast_config_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("input_sha256", SHA256Type, nullable=False),
        sa.Column("idempotency_key", sa.String(128)),
        sa.Column("engine_version", sa.String(32), nullable=False),
        sa.Column(
            "status", sa.String(16), nullable=False, server_default="completed"
        ),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("has_unbalanced", sa.Boolean(), nullable=False),
        sa.Column(
            "created_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('completed', 'failed')", name="ck_forecast_runs_valid_status"
        ),
        sa.UniqueConstraint(
            "config_version_id", "input_sha256", name="uq_forecast_runs_dedup"
        ),
        sa.UniqueConstraint(
            "created_by", "idempotency_key", name="uq_forecast_runs_actor_key"
        ),
    )
    op.create_index(
        "ix_forecast_runs_version_created",
        "forecast_runs",
        ["config_version_id", "created_at"],
    )

    op.create_table(
        "forecast_scenario_results",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "forecast_run_id",
            UUIDType,
            sa.ForeignKey("forecast_runs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("scenario_name", sa.String(128), nullable=False),
        sa.Column("scenario_kind", sa.String(16), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("has_unbalanced", sa.Boolean(), nullable=False),
        sa.Column("peak_funding_requirement", ExactDecimal()),
        sa.Column("first_shortfall_date", sa.Date()),
        sa.Column("shortfall_timing", sa.String(16), nullable=False),
        sa.Column("borrowing_treatment", sa.String(32), nullable=False),
        sa.Column("scenario_json", JSONDoc, nullable=False),
        sa.Column("forecast_json", JSONDoc, nullable=False),
        sa.Column("readiness_json", JSONDoc, nullable=False),
        sa.Column("funding_json", JSONDoc, nullable=False),
        sa.Column("comparison_json", JSONDoc, nullable=False),
        sa.Column("sensitivity_json", JSONDoc),
        sa.CheckConstraint(
            "scenario_kind IN ('base', 'optimistic', 'pessimistic', 'custom')",
            name="ck_forecast_scenario_results_valid_scenario_kind",
        ),
        sa.CheckConstraint(
            "shortfall_timing IN ('identified', 'none', 'unknown')",
            name="ck_forecast_scenario_results_valid_shortfall_timing",
        ),
        sa.CheckConstraint(
            "borrowing_treatment IN ('scheduled_net_borrowing', 'no_positive_net_borrowing', 'unknown')",
            name="ck_forecast_scenario_results_valid_borrowing_treatment",
        ),
        sa.UniqueConstraint(
            "forecast_run_id", "scenario_name", name="uq_forecast_scenario_name"
        ),
    )
    op.create_index(
        "ix_forecast_scenario_run_kind",
        "forecast_scenario_results",
        ["forecast_run_id", "scenario_kind"],
    )

    op.create_table(
        "valuation_runs",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "company_id",
            UUIDType,
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "forecast_run_id",
            UUIDType,
            sa.ForeignKey("forecast_runs.id", ondelete="RESTRICT"),
        ),
        sa.Column(
            "scenario_result_id",
            UUIDType,
            sa.ForeignKey("forecast_scenario_results.id", ondelete="RESTRICT"),
        ),
        sa.Column("input_sha256", SHA256Type, nullable=False),
        sa.Column("idempotency_key", sa.String(128)),
        sa.Column("methodology_version", sa.String(32), nullable=False),
        sa.Column("valuation_nature", sa.String(64), nullable=False),
        sa.Column("valuation_date", sa.Date()),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("wacc", ExactDecimal()),
        sa.Column("enterprise_value", ExactDecimal()),
        sa.Column("equity_value", ExactDecimal()),
        sa.Column("implied_value_per_share", ExactDecimal()),
        sa.Column("assumptions_json", JSONDoc, nullable=False),
        sa.Column("dcf_json", JSONDoc),
        sa.Column("comparables_json", JSONDoc),
        sa.Column("sensitivity_json", JSONDoc),
        sa.Column("readiness_json", JSONDoc, nullable=False),
        sa.Column(
            "created_by", UUIDType, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('complete', 'incomplete', 'unbalanced')",
            name="ck_valuation_runs_valid_valuation_status",
        ),
        sa.UniqueConstraint(
            "company_id", "input_sha256", name="uq_valuation_runs_dedup"
        ),
        sa.UniqueConstraint(
            "created_by", "idempotency_key", name="uq_valuation_runs_actor_key"
        ),
    )
    op.create_index(
        "ix_valuation_runs_company_created",
        "valuation_runs",
        ["company_id", "created_at"],
    )
    op.create_index(
        "ix_valuation_runs_forecast", "valuation_runs", ["forecast_run_id"]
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
        "valuation_runs",
        "forecast_scenario_results",
        "forecast_runs",
        "forecast_config_versions",
        "forecast_configurations",
    ):
        op.drop_table(table)
