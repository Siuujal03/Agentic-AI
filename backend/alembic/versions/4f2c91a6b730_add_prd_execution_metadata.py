"""add PRD parsing execution metadata

Revision ID: 4f2c91a6b730
Revises: 1787f5e0eb6e
Create Date: 2026-12-09 16:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "4f2c91a6b730"
down_revision: str | None = "1787f5e0eb6e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql")
    op.add_column("agent_executions", sa.Column("prompt_version", sa.String(length=80)))
    op.add_column("agent_executions", sa.Column("structured_output", json_type, nullable=True))
    op.add_column("agent_executions", sa.Column("validation_result", json_type, nullable=True))


def downgrade() -> None:
    raise RuntimeError(
        "This migration is irreversible to preserve persisted parsing execution metadata."
    )
