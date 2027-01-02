"""Add BYOK LLM provider/route and Web Copilot session/message tables.

Revision ID: 0004_llm_and_copilot
Revises: 0003_node_visual_assets
Create Date: 2027-01-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_llm_and_copilot"
down_revision: str | Sequence[str] | None = "0003_node_visual_assets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "llm_providers" not in tables:
        op.create_table(
            "llm_providers",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("name", sa.String(120), nullable=False, unique=True),
            sa.Column("provider_type", sa.String(32), nullable=False),
            sa.Column("base_url", sa.String(512), nullable=False),
            sa.Column("api_key_encrypted", sa.Text(), nullable=True),
            sa.Column("api_key_last4", sa.String(8), nullable=True),
            sa.Column("default_model", sa.String(160), nullable=False),
            sa.Column("timeout_seconds", sa.Integer(), nullable=False, server_default="60"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        )

    if "llm_routes" not in tables:
        op.create_table(
            "llm_routes",
            sa.Column("task_type", sa.String(32), primary_key=True),
            sa.Column(
                "provider_id",
                sa.String(32),
                sa.ForeignKey("llm_providers.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("model_name", sa.String(160), nullable=False, server_default=""),
            sa.Column("max_tokens", sa.Integer(), nullable=False, server_default="2048"),
            sa.Column("temperature", sa.Float(), nullable=False, server_default="0.4"),
            sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        )

    if "copilot_sessions" not in tables:
        op.create_table(
            "copilot_sessions",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("title", sa.String(200), nullable=False, server_default="New Chat"),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        )

    if "copilot_messages" not in tables:
        op.create_table(
            "copilot_messages",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column(
                "session_id",
                sa.String(32),
                sa.ForeignKey("copilot_sessions.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("role", sa.String(16), nullable=False),
            sa.Column("content", sa.Text(), nullable=False, server_default=""),
            sa.Column("tool_trace_json", sa.JSON(), nullable=False),
            sa.Column(
                "referenced_node_id",
                sa.String(32),
                sa.ForeignKey("nodes.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_copilot_messages_session_id", "copilot_messages", ["session_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "copilot_messages" in tables:
        op.drop_table("copilot_messages")
    if "copilot_sessions" in tables:
        op.drop_table("copilot_sessions")
    if "llm_routes" in tables:
        op.drop_table("llm_routes")
    if "llm_providers" in tables:
        op.drop_table("llm_providers")
