"""Initial DeerPort v2 schema with FTS5 index.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-30
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from deerport.infra.models import Base

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)
    op.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS nodes_fts USING fts5(
            node_id UNINDEXED,
            title,
            summary,
            markdown_body,
            properties_text,
            tokenize='unicode61'
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS nodes_fts;")
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
