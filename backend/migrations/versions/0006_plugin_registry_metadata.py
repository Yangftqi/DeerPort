"""Add plugin registry metadata columns to plugin_configs.

Revision ID: 0006_plugin_registry_metadata
Revises: 0005_node_launch_targets
Create Date: 2027-01-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_plugin_registry_metadata"
down_revision: str | Sequence[str] | None = "0005_node_launch_targets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("plugin_configs")}

    # Native SQLite incremental ADD COLUMN preserves existing enabled & config_json rows
    if "source_type" not in cols:
        op.execute(
            sa.text(
                "ALTER TABLE plugin_configs ADD COLUMN source_type "
                "VARCHAR(32) NOT NULL DEFAULT 'builtin'"
            )
        )
    if "installed_version" not in cols:
        op.execute(
            sa.text(
                "ALTER TABLE plugin_configs ADD COLUMN installed_version VARCHAR(32)"
            )
        )
    if "package_sha256" not in cols:
        op.execute(
            sa.text(
                "ALTER TABLE plugin_configs ADD COLUMN package_sha256 VARCHAR(64)"
            )
        )
    if "installed_content_sha256" not in cols:
        op.execute(
            sa.text(
                "ALTER TABLE plugin_configs ADD COLUMN installed_content_sha256 VARCHAR(64)"
            )
        )
    if "installed_at_utc" not in cols:
        op.execute(
            sa.text(
                "ALTER TABLE plugin_configs ADD COLUMN installed_at_utc DATETIME"
            )
        )

    fk_errors = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if fk_errors:
        raise RuntimeError(f"Foreign key check failed after 0006 migration: {fk_errors}")


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("plugin_configs")}
    for col in (
        "installed_at_utc",
        "installed_content_sha256",
        "package_sha256",
        "installed_version",
        "source_type",
    ):
        if col in cols:
            op.execute(sa.text(f"ALTER TABLE plugin_configs DROP COLUMN {col}"))
