"""Declarative plugin manifest.json contract."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

CapabilityType = Literal["scraper", "importer", "adapter", "hook", "ui_slot"]
RuntimeType = Literal["python_inproc", "subprocess_rpc", "mcp_bridge"]


class CapabilitySpec(BaseModel):
    type: CapabilityType
    id: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=500)
    mime_globs: list[str] = Field(default_factory=list)


class HookSpec(BaseModel):
    event: str = Field(min_length=1, max_length=128)
    handler: str = Field(min_length=1, max_length=128)
    priority: int = Field(default=50, ge=0, le=1000)


class UiSlotSpec(BaseModel):
    slot: str = Field(min_length=1, max_length=64)  # e.g. node_detail, settings, viewer
    mode: Literal["json_schema", "sandbox_iframe"] = "json_schema"
    title: str = Field(default="", max_length=120)
    entry_url: str | None = None
    schema_def: dict[str, Any] = Field(default_factory=dict)


class PluginNodeTypeSpec(BaseModel):
    type_key: str
    display_name: str
    icon: str = "box"
    fields_schema: dict[str, Any] = Field(default_factory=dict)


class PluginManifest(BaseModel):
    plugin_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{2,120}$")
    name: str = Field(min_length=1, max_length=160)
    version: str = Field(min_length=1, max_length=32)
    api_version: str = Field(default="2.0")
    description: str = Field(default="", max_length=500)
    runtime: RuntimeType = "python_inproc"
    entrypoint: str = Field(min_length=1, max_length=256)
    capabilities: list[CapabilitySpec] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)
    hooks: list[HookSpec] = Field(default_factory=list)
    node_type_schemas: list[PluginNodeTypeSpec] = Field(default_factory=list)
    config_schema: dict[str, Any] = Field(default_factory=dict)
    ui_slots: list[UiSlotSpec] = Field(default_factory=list)
