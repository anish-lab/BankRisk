"""Add persistent worker leases, retry state and results.

Revision ID: 0003_processing_worker
Revises: 0002_extraction_snapshots
"""

import sqlalchemy as sa

from alembic import op
from backend.app.db.base import JSONDoc, UUIDType

revision = "0003_processing_worker"
down_revision = "0002_extraction_snapshots"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("processing_jobs") as batch:
        batch.add_column(sa.Column("idempotency_key", sa.String(128)))
        batch.add_column(
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column("attempt_limit", sa.Integer(), nullable=False, server_default="3")
        )
        for name in (
            "next_attempt_at",
            "lease_expires_at",
            "heartbeat_at",
            "cancel_requested_at",
        ):
            batch.add_column(sa.Column(name, sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("lease_token", UUIDType))
        batch.add_column(sa.Column("result_json", JSONDoc))
        batch.add_column(sa.Column("analysis_run_id", UUIDType))
        batch.create_foreign_key(
            "fk_processing_jobs_analysis_run_id_analysis_runs",
            "analysis_runs",
            ["analysis_run_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch.create_unique_constraint(
            "uq_processing_jobs_actor_key", ["created_by", "idempotency_key"]
        )
        batch.create_index(
            "ix_processing_jobs_claim", ["status", "next_attempt_at", "created_at"]
        )
        batch.create_index("ix_processing_jobs_lease", ["status", "lease_expires_at"])


def downgrade():
    with op.batch_alter_table("processing_jobs") as batch:
        batch.drop_index("ix_processing_jobs_lease")
        batch.drop_index("ix_processing_jobs_claim")
        batch.drop_constraint("uq_processing_jobs_actor_key", type_="unique")
        batch.drop_constraint(
            "fk_processing_jobs_analysis_run_id_analysis_runs", type_="foreignkey"
        )
        for name in (
            "analysis_run_id",
            "result_json",
            "lease_token",
            "cancel_requested_at",
            "heartbeat_at",
            "lease_expires_at",
            "next_attempt_at",
            "attempt_limit",
            "attempt_count",
            "idempotency_key",
        ):
            batch.drop_column(name)
