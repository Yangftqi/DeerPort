"""Add portrait cover and independent icon visual pointers to nodes.

Revision ID: 0003_node_visual_assets
Revises: 0002_node_tag_rating
Create Date: 2027-01-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_node_visual_assets"
down_revision: str | Sequence[str] | None = "0002_node_tag_rating"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("nodes")}
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("nodes")}

    # Use native SQLite incremental ADD COLUMN with inline REFERENCES to avoid rebuilding `nodes`
    if "cover_portrait_resource_id" not in cols:
        op.execute(
            sa.text(
                "ALTER TABLE nodes ADD COLUMN cover_portrait_resource_id "
                "VARCHAR(32) REFERENCES resources(id) ON DELETE SET NULL"
            )
        )
    if "icon_resource_id" not in cols:
        op.execute(
            sa.text(
                "ALTER TABLE nodes ADD COLUMN icon_resource_id "
                "VARCHAR(32) REFERENCES resources(id) ON DELETE SET NULL"
            )
        )

    if "ix_nodes_cover_portrait_resource_id" not in existing_indexes:
        op.create_index(
            "ix_nodes_cover_portrait_resource_id",
            "nodes",
            ["cover_portrait_resource_id"],
        )
    if "ix_nodes_icon_resource_id" not in existing_indexes:
        op.create_index(
            "ix_nodes_icon_resource_id",
            "nodes",
            ["icon_resource_id"],
        )

    fk_errors = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if fk_errors:
        raise RuntimeError(f"Foreign key check failed after 0003 migration: {fk_errors}")


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("nodes")}
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("nodes")}

    if "ix_nodes_cover_portrait_resource_id" in existing_indexes:
        op.drop_index("ix_nodes_cover_portrait_resource_id", table_name="nodes")
    if "ix_nodes_icon_resource_id" in existing_indexes:
        op.drop_index("ix_nodes_icon_resource_id", table_name="nodes")

    if "cover_portrait_resource_id" in cols:
        op.execute(sa.text("ALTER TABLE nodes DROP COLUMN cover_portrait_resource_id"))
    if "icon_resource_id" in cols:
        op.execute(sa.text("ALTER TABLE nodes DROP COLUMN icon_resource_id"))
