"""add event processing and replanning history

Revision ID: c2a8f4d1e670
Revises: 9c2d4e6f8a10
Create Date: 2026-12-10 10:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c2a8f4d1e670"
down_revision: str | None = "9c2d4e6f8a10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    with op.batch_alter_table("schedules", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_schedules_status_valid"), type_="check")
        batch_op.create_check_constraint(
            "status_valid",
            "status IN ('draft', 'proposed', 'validated', 'approved', 'rejected', "
            "'published', 'infeasible', 'superseded')",
        )
        batch_op.add_column(sa.Column("superseded_by_schedule_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "fk_schedules_superseded_by_schedule_id_schedules",
            "schedules",
            ["superseded_by_schedule_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    with op.batch_alter_table("schedule_events", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("is_simulated", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(
            sa.Column(
                "processing_status",
                sa.String(length=32),
                nullable=False,
                server_default="processed",
            )
        )
        batch_op.add_column(sa.Column("processing_error", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("processing_result", json_type, nullable=True))
    op.create_index(
        "ix_schedule_events_processing_status",
        "schedule_events",
        ["processing_status"],
        unique=False,
    )

    op.create_table(
        "replanning_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("previous_schedule_id", sa.Uuid(), nullable=False),
        sa.Column("new_schedule_id", sa.Uuid(), nullable=True),
        sa.Column("workflow_run_id", sa.Uuid(), nullable=True),
        sa.Column("event_ids", json_type, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("is_simulated", sa.Boolean(), nullable=False),
        sa.Column("affected_task_ids", json_type, nullable=False),
        sa.Column("unaffected_task_ids", json_type, nullable=False),
        sa.Column("assignment_changes", json_type, nullable=False),
        sa.Column("start_time_changes", json_type, nullable=False),
        sa.Column("objective_before", sa.Numeric(18, 6), nullable=True),
        sa.Column("objective_after", sa.Numeric(18, 6), nullable=True),
        sa.Column("objective_change", sa.Numeric(18, 6), nullable=True),
        sa.Column("validation_status", sa.Boolean(), nullable=True),
        sa.Column("replanning_latency_ms", sa.Integer(), nullable=True),
        sa.Column("approval_status", sa.String(length=24), nullable=True),
        sa.Column("scenario_result", json_type, nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('running', 'awaiting_approval', 'approved', 'rejected', "
            "'needs_intervention', 'failed', 'simulated')",
            name="status_valid",
        ),
        sa.CheckConstraint(
            "replanning_latency_ms IS NULL OR replanning_latency_ms >= 0",
            name="latency_nonnegative",
        ),
        sa.ForeignKeyConstraint(["previous_schedule_id"], ["schedules.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["new_schedule_id"], ["schedules.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["workflow_run_id"], ["workflow_runs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_replanning_runs_status_created",
        "replanning_runs",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_replanning_runs_previous_schedule",
        "replanning_runs",
        ["previous_schedule_id"],
        unique=False,
    )
    op.create_index(
        "ix_replanning_runs_new_schedule",
        "replanning_runs",
        ["new_schedule_id"],
        unique=False,
    )


def downgrade() -> None:
    raise RuntimeError(
        "This migration is irreversible to preserve execution-event and replanning history."
    )
