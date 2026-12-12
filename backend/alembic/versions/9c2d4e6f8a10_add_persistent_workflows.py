"""persist LangGraph workflow runs and node audit records

Revision ID: 9c2d4e6f8a10
Revises: 7b4e2d9c1a60
Create Date: 2026-12-09 16:24:27.252000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "9c2d4e6f8a10"
down_revision: str | None = "7b4e2d9c1a60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("current_node", sa.String(length=80), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("schedule_id", sa.Uuid(), nullable=True),
        sa.Column("input_reference", sa.Text(), nullable=False),
        sa.Column("model_provider", sa.String(length=80), nullable=True),
        sa.Column("model_name", sa.String(length=160), nullable=True),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("state_json", json_type, nullable=False),
        sa.Column("human_decision", sa.String(length=16), nullable=True),
        sa.Column("decided_by", sa.String(length=200), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'awaiting_clarification', 'awaiting_approval', "
            "'needs_intervention', 'approved', 'rejected', 'completed', 'failed')",
            name="status_valid",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["schedule_id"], ["schedules.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workflow_runs_status", "workflow_runs", ["status"], unique=False)
    op.create_index(
        "ix_workflow_runs_status_created", "workflow_runs", ["status", "created_at"], unique=False
    )
    op.create_index("ix_workflow_runs_schedule", "workflow_runs", ["schedule_id"], unique=False)
    op.create_index("ix_workflow_runs_project", "workflow_runs", ["project_id"], unique=False)

    op.create_table(
        "workflow_node_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workflow_run_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("node_name", sa.String(length=80), nullable=False),
        sa.Column("model_provider", sa.String(length=80), nullable=True),
        sa.Column("model_name", sa.String(length=160), nullable=True),
        sa.Column("input_reference", sa.String(length=80), nullable=False),
        sa.Column("output_reference", sa.String(length=80), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("human_decision", sa.String(length=16), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'interrupted')",
            name="status_valid",
        ),
        sa.ForeignKeyConstraint(["workflow_run_id"], ["workflow_runs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workflow_run_id", "sequence", name="uq_workflow_node_logs_sequence"),
    )
    op.create_index(
        "ix_workflow_node_logs_run_sequence",
        "workflow_node_logs",
        ["workflow_run_id", "sequence"],
        unique=False,
    )
    op.create_index(
        "ix_workflow_node_logs_status_started",
        "workflow_node_logs",
        ["status", "started_at"],
        unique=False,
    )


def downgrade() -> None:
    raise RuntimeError(
        "This migration is irreversible to preserve workflow and human decision history."
    )
