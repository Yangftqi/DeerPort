"""SQLAlchemy 2.0 ORM models for DeerPort v2 (SQLite SSOT)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def new_id() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class SystemAuth(Base):
    __tablename__ = "system_auth"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    passcode_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    scopes_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    expires_at_utc: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at_utc: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_used_at_utc: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class LibraryRoot(Base):
    __tablename__ = "library_roots"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    abs_path: Mapped[str] = mapped_column(String(1024), nullable=False, unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class PluginConfig(Base):
    __tablename__ = "plugin_configs"

    plugin_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    config_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    source_type: Mapped[str] = mapped_column(
        String(32), default="builtin", server_default="builtin", nullable=False
    )  # builtin | user_installed
    installed_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    package_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    installed_content_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    installed_at_utc: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class NodeTypeSchema(Base):
    __tablename__ = "node_type_schemas"

    type_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    icon: Mapped[str] = mapped_column(String(64), default="box", nullable=False)
    owner_plugin: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fields_schema_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class Resource(Base):
    __tablename__ = "resources"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    storage_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, index=True
    )  # linked | managed
    root_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("library_roots.id", ondelete="SET NULL"), nullable=True
    )
    normalized_rel_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    mime_type: Mapped[str] = mapped_column(
        String(128), default="application/octet-stream", nullable=False
    )
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    availability: Mapped[str] = mapped_column(
        String(24), default="available", nullable=False
    )  # available | missing | offline_root
    parsed_metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    thumbnail_rel_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    root: Mapped[LibraryRoot | None] = relationship("LibraryRoot")


class Node(Base):
    __tablename__ = "nodes"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    type_key: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("node_type_schemas.type_key", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    markdown_body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    properties_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    lifecycle_state: Mapped[str] = mapped_column(
        String(16), default="active", nullable=False, index=True
    )  # inbox | active | archived
    cover_resource_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("resources.id", ondelete="SET NULL"), nullable=True
    )
    cover_portrait_resource_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("resources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    icon_resource_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("resources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    default_launch_target_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey(
            "node_launch_targets.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_nodes_default_launch_target_id",
        ),
        nullable=True,
        index=True,
    )
    created_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    schema: Mapped[NodeTypeSchema] = relationship("NodeTypeSchema")
    cover_resource: Mapped[Resource | None] = relationship(
        "Resource", foreign_keys=[cover_resource_id]
    )
    cover_portrait_resource: Mapped[Resource | None] = relationship(
        "Resource", foreign_keys=[cover_portrait_resource_id]
    )
    icon_resource: Mapped[Resource | None] = relationship(
        "Resource", foreign_keys=[icon_resource_id]
    )


class NodeLaunchTarget(Base):
    __tablename__ = "node_launch_targets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    node_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("nodes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_type: Mapped[str] = mapped_column(
        String(24), nullable=False
    )  # linked_executable | external_uri
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("resources.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    uri: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    platform_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider_plugin_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class NodeLink(Base):
    __tablename__ = "node_links"
    __table_args__ = (
        UniqueConstraint(
            "source_node_id",
            "target_node_id",
            "relation_type",
            "origin",
            name="uq_node_links_edge",
        ),
        Index("ix_node_links_source", "source_node_id"),
        Index("ix_node_links_target", "target_node_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    source_node_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    target_node_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    relation_type: Mapped[str] = mapped_column(
        String(64), default="related", nullable=False
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    origin: Mapped[str] = mapped_column(
        String(24), default="manual", nullable=False
    )  # manual | wiki_link | ai_proposal
    created_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class TagCategory(Base):
    __tablename__ = "tag_categories"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    color: Mapped[str] = mapped_column(String(16), default="#6366f1", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    category_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("tag_categories.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    slug: Mapped[str] = mapped_column(String(96), nullable=False, unique=True)

    category: Mapped[TagCategory | None] = relationship("TagCategory")


class NodeTag(Base):
    __tablename__ = "node_tags"

    node_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)


class NodeResource(Base):
    __tablename__ = "node_resources"

    node_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True
    )
    resource_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("resources.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(
        String(32), default="primary", nullable=False
    )  # primary | attachment | cover | gallery
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Proposal(Base):
    __tablename__ = "proposals"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    action_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # create_node | update_node | create_link | attach_tags
    target_node_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True
    )
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    diff_preview_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(16), default="pending", nullable=False, index=True
    )  # pending | approved | rejected
    source_actor: Mapped[str] = mapped_column(String(128), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    reviewed_at_utc: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    actor_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # user | token | plugin | system
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    before_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True
    )
    after_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True
    )
    proposal_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("proposals.id", ondelete="SET NULL"), nullable=True
    )
    created_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class LlmProvider(Base):
    __tablename__ = "llm_providers"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    provider_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # openai_compatible | gemini | ollama
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    api_key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    api_key_last4: Mapped[str | None] = mapped_column(String(8), nullable=True)
    default_model: Mapped[str] = mapped_column(String(160), nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class LlmRoute(Base):
    __tablename__ = "llm_routes"

    task_type: Mapped[str] = mapped_column(
        String(32), primary_key=True
    )  # fast_extract | copilot_chat | vision_caption
    provider_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("llm_providers.id", ondelete="SET NULL"), nullable=True
    )
    model_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=2048, nullable=False)
    temperature: Mapped[float] = mapped_column(Float, default=0.4, nullable=False)
    updated_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class CopilotSession(Base):
    __tablename__ = "copilot_sessions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(200), default="New Chat", nullable=False)
    created_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class CopilotMessage(Base):
    __tablename__ = "copilot_messages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("copilot_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tool_trace_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    referenced_node_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True
    )
    created_at_utc: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
