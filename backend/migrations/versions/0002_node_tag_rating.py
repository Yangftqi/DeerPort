"""Add per-tag rating column (1..10 nullable) to node_tags.

Revision ID: 0002_node_tag_rating
Revises: 0001_initial_schema
Create Date: 2026-12-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_node_tag_rating"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("node_tags")}
    if "rating" not in cols:
        op.add_column("node_tags", sa.Column("rating", sa.Integer(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("node_tags")}
    if "rating" in cols:
        with op.batch_alter_table("node_tags") as batch_op:
            batch_op.drop_column("rating")
