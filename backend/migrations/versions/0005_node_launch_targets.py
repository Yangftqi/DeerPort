"""Add node_launch_targets table and nodes.default_launch_target_id pointer.

Revision ID: 0005_node_launch_targets
Revises: 0004_llm_and_copilot
Create Date: 2027-01-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_node_launch_targets"
down_revision: str | Sequence[str] | None = "0004_llm_and_copilot"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "node_launch_targets" not in tables:
        op.create_table(
            "node_launch_targets",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column(
                "node_id",
                sa.String(32),
                sa.ForeignKey("nodes.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("target_type", sa.String(24), nullable=False),
            sa.Column("label", sa.String(120), nullable=False),
            sa.Column(
                "resource_id",
                sa.String(32),
                sa.ForeignKey("resources.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("uri", sa.String(1024), nullable=True),
            sa.Column("platform_key", sa.String(64), nullable=True),
            sa.Column("provider_plugin_id", sa.String(128), nullable=True),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_node_launch_targets_node_id", "node_launch_targets", ["node_id"])
        op.create_index(
            "ix_node_launch_targets_resource_id", "node_launch_targets", ["resource_id"]
        )

    node_cols = {c["name"] for c in inspector.get_columns("nodes")}
    node_indexes = {idx["name"] for idx in inspector.get_indexes("nodes")}

    # Native SQLite incremental ADD COLUMN avoids rebuilding `nodes` (which would break FTS5/FKs)
    if "default_launch_target_id" not in node_cols:
        op.execute(
            sa.text(
                "ALTER TABLE nodes ADD COLUMN default_launch_target_id "
                "VARCHAR(32) REFERENCES node_launch_targets(id) ON DELETE SET NULL"
            )
        )
    if "ix_nodes_default_launch_target_id" not in node_indexes:
        op.create_index(
            "ix_nodes_default_launch_target_id",
            "nodes",
            ["default_launch_target_id"],
        )

    fk_errors = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if fk_errors:
        raise RuntimeError(f"Foreign key check failed after 0005 migration: {fk_errors}")


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    node_cols = {c["name"] for c in inspector.get_columns("nodes")}
    node_indexes = {idx["name"] for idx in inspector.get_indexes("nodes")}

    if "ix_nodes_default_launch_target_id" in node_indexes:
        op.drop_index("ix_nodes_default_launch_target_id", table_name="nodes")
    if "default_launch_target_id" in node_cols:
        op.execute(sa.text("ALTER TABLE nodes DROP COLUMN default_launch_target_id"))

    tables = set(inspector.get_table_names())
    if "node_launch_targets" in tables:
        op.drop_table("node_launch_targets")
