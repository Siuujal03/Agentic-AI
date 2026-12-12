"""add persistent skill embeddings and matching runs

Revision ID: 6a31c9d4e820
Revises: 4f2c91a6b730
Create Date: 2026-12-09 16:20:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from app.db.types import UTCDateTime
from pgvector.sqlalchemy import Vector
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "6a31c9d4e820"
down_revision: str | None = "4f2c91a6b730"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    embedding_type = sa.JSON().with_variant(Vector(384), "postgresql")
    json_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql")
    op.create_table(
        "skill_embedding_cache",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("text_hash", sa.String(length=64), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.String(length=200), nullable=False),
        sa.Column("model_revision", sa.String(length=80), nullable=False),
        sa.Column("encoder_version", sa.String(length=40), nullable=False),
        sa.Column("embedding", embedding_type, nullable=False),
        sa.Column("created_at", UTCDateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(text_hash) = 64",
            name="ck_skill_embedding_cache_text_hash_sha256",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_skill_embedding_cache"),
        sa.UniqueConstraint(
            "text_hash",
            "embedding_model",
            "model_revision",
            "encoder_version",
            name="uq_skill_embedding_cache_model_text",
        ),
    )
    op.create_index(
        "ix_skill_embedding_cache_model",
        "skill_embedding_cache",
        ["embedding_model", "model_revision", "encoder_version"],
    )
    op.create_table(
        "matching_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("embedding_model", sa.String(length=200), nullable=False),
        sa.Column("model_revision", sa.String(length=80), nullable=False),
        sa.Column("encoder_version", sa.String(length=40), nullable=False),
        sa.Column("embedding_dimension", sa.Integer(), nullable=False),
        sa.Column("execution_time", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("task_ids", json_type, nullable=False),
        sa.Column("worker_ids", json_type, nullable=False),
        sa.Column("eligibility_matrix", json_type, nullable=False),
        sa.Column("compatibility_matrix", json_type, nullable=False),
        sa.Column("pair_results", json_type, nullable=False),
        sa.Column("created_at", UTCDateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "embedding_dimension > 0", name="ck_matching_runs_embedding_dimension_positive"
        ),
        sa.CheckConstraint(
            "execution_time >= 0", name="ck_matching_runs_execution_time_nonnegative"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_matching_runs_project_id_projects",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_matching_runs"),
    )
    op.create_index(
        "ix_matching_runs_project_created", "matching_runs", ["project_id", "created_at"]
    )


def downgrade() -> None:
    raise RuntimeError(
        "This migration is irreversible to preserve cached embeddings and matching history."
    )
