"""associate experiments with persisted schedule versions

Revision ID: d34a9f8c1b27
Revises: a41e8b6d2c90
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d34a9f8c1b27"
down_revision: str | None = "a41e8b6d2c90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    op.create_table(
        "experiment_schedule_sources",
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("schedule_id", sa.Uuid(), nullable=False),
        sa.Column("input_snapshot_sha256", sa.String(length=64), nullable=False),
        sa.Column("result_payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("schedule_status_at_experiment_start", sa.String(length=24), nullable=False),
        sa.Column("objective_formulation", sa.String(length=80), nullable=True),
        sa.Column("objective_weights", json_type, nullable=True),
        sa.Column("solver_configuration", json_type, nullable=True),
        sa.Column("solver_status", sa.String(length=40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["experiment_id"], ["experiments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["schedule_id"], ["schedules.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("experiment_id", "schedule_id"),
    )
    op.create_index(
        "ix_experiment_schedule_sources_schedule",
        "experiment_schedule_sources",
        ["schedule_id"],
    )


def downgrade() -> None:
    raise RuntimeError("Experiment schedule-source history is retained and cannot be dropped.")
