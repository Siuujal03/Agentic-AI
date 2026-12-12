"""add reproducible experiment trial records

Revision ID: a41e8b6d2c90
Revises: c2a8f4d1e670
Create Date: 2026-12-11 12:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a41e8b6d2c90"
down_revision: str | None = "c2a8f4d1e670"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    op.create_table(
        "experiment_trials",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("instance_id", sa.String(length=160), nullable=False),
        sa.Column("scenario", sa.String(length=80), nullable=False),
        sa.Column("baseline", sa.String(length=80), nullable=False),
        sa.Column("repetition", sa.Integer(), nullable=False),
        sa.Column("solver_status", sa.String(length=40), nullable=True),
        sa.Column("feasible", sa.Boolean(), nullable=True),
        sa.Column("manual_override", sa.Boolean(), nullable=False),
        sa.Column("metrics", json_type, nullable=False),
        sa.Column("result_payload", json_type, nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("repetition >= 0", name="ck_experiment_trials_repetition_nonnegative"),
        sa.ForeignKeyConstraint(["experiment_id"], ["experiments.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "experiment_id",
            "instance_id",
            "baseline",
            "repetition",
            name="uq_experiment_trial_execution",
        ),
    )
    op.create_index(
        "ix_experiment_trials_experiment_baseline",
        "experiment_trials",
        ["experiment_id", "baseline"],
    )
    op.create_index("ix_experiment_trials_scenario", "experiment_trials", ["scenario"])


def downgrade() -> None:
    raise RuntimeError("Experiment trial history is retained and cannot be dropped.")
