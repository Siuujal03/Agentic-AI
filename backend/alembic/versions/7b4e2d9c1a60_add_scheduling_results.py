"""persist schedule objective, solver, validation and reproducibility details

Revision ID: 7b4e2d9c1a60
Revises: 6a31c9d4e820
Create Date: 2026-12-09 16:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7b4e2d9c1a60"
down_revision: str | None = "6a31c9d4e820"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    op.add_column("schedules", sa.Column("objective_formulation", sa.String(80)))
    op.add_column("schedules", sa.Column("objective_weights", json_type))
    op.add_column("schedules", sa.Column("solver_name", sa.String(80)))
    op.add_column("schedules", sa.Column("solver_version", sa.String(200)))
    op.add_column("schedules", sa.Column("solver_status", sa.String(40)))
    op.add_column("schedules", sa.Column("solver_wall_time_ms", sa.Integer()))
    op.add_column("schedules", sa.Column("objective_breakdown", json_type))
    op.add_column("schedules", sa.Column("validation_result", json_type))
    op.add_column("schedules", sa.Column("infeasibility_explanation", sa.Text()))
    op.add_column("schedules", sa.Column("input_snapshot", json_type))
    op.add_column("schedules", sa.Column("solver_configuration", json_type))
    op.add_column("schedules", sa.Column("result_payload", json_type))
    op.add_column("experiments", sa.Column("objective_formulation", sa.String(80)))


def downgrade() -> None:
    raise RuntimeError(
        "This migration is irreversible to preserve schedule and experiment history."
    )
