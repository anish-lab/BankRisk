"""Persist immutable extraction context and correction chain uniqueness.

Revision ID: 0002_extraction_snapshots
Revises: 0001_initial_schema
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from backend.app.db.base import JSONDoc, SHA256Type, UUIDType

revision: str = "0002_extraction_snapshots"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "extraction_snapshots",
        sa.Column("id", UUIDType, primary_key=True),
        sa.Column(
            "document_id",
            UUIDType,
            sa.ForeignKey("documents.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("snapshot_sha256", SHA256Type, nullable=False),
        sa.Column("export_sha256", SHA256Type, nullable=False),
        sa.Column("export_path", sa.Text(), nullable=False),
        sa.Column("document_json", JSONDoc, nullable=False),
        sa.Column("primary_period_json", JSONDoc),
        sa.Column("reference_inputs_json", JSONDoc, nullable=False),
        sa.Column("flag_ids_json", JSONDoc, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "document_id", "snapshot_sha256", name="uq_extraction_snapshot"
        ),
    )
    op.create_index(
        "ix_extraction_snapshots_document_created",
        "extraction_snapshots",
        ["document_id", "created_at"],
    )
    # Preserve historical FK data while preventing new divergent correction chains.
    op.create_index(
        "uq_observations_successor", "observations", ["supersedes_id"], unique=True
    )
    op.drop_index("ix_observations_supersedes", table_name="observations")
    op.create_index(
        "ix_metric_results_run_stage", "metric_results", ["run_id", "stage"]
    )
    op.create_index(
        "ix_analysis_runs_actor_type_created",
        "analysis_runs",
        ["created_by", "run_type", "created_at"],
    )
    if op.get_context().dialect.name == "postgresql":
        op.execute("""
            CREATE TRIGGER trg_extraction_snapshots_append_only
            BEFORE UPDATE OR DELETE ON extraction_snapshots
            FOR EACH ROW EXECUTE FUNCTION bankrisk_forbid_mutation()
        """)
        op.execute("""
            CREATE TRIGGER trg_manual_flags_append_only
            BEFORE UPDATE OR DELETE ON manual_flags
            FOR EACH ROW EXECUTE FUNCTION bankrisk_forbid_mutation()
        """)


def downgrade() -> None:
    if op.get_context().dialect.name == "postgresql":
        op.execute("DROP TRIGGER trg_manual_flags_append_only ON manual_flags")
        op.execute(
            "DROP TRIGGER trg_extraction_snapshots_append_only ON extraction_snapshots"
        )
    op.drop_index("ix_metric_results_run_stage", table_name="metric_results")
    op.drop_index("ix_analysis_runs_actor_type_created", table_name="analysis_runs")
    op.create_index("ix_observations_supersedes", "observations", ["supersedes_id"])
    op.drop_index("uq_observations_successor", table_name="observations")
    op.drop_index(
        "ix_extraction_snapshots_document_created", table_name="extraction_snapshots"
    )
    op.drop_table("extraction_snapshots")
