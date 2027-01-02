"""Declarative plugin manifest.json contract with multi-category and platform adapter specs."""

from __future__ import annotations

import ipaddress
import re
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator

CapabilityType = Literal[
    "scraper",
    "importer",
    "adapter",
    "hook",
    "ui_slot",
    "launch_provider",
    "appearance",
]
RuntimeType = Literal["declarative", "python_inproc", "subprocess_rpc", "mcp_bridge"]
PluginCategory = Literal[
    "appearance",
    "external_library",
    "launch_provider",
    "media_adapter",
    "metadata_scraper",
    "automation_hook",
]

FORBIDDEN_URI_SCHEMES = frozenset(
    {"javascript", "data", "vbscript", "file", "blob", "about", "cmd"}
)
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]{1,31}$")
_ILLEGAL_URI_CHARS = frozenset('<>"{}|\\^`')
_BAD_PERCENT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_DNS_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def validate_uri_syntax(uri: str) -> tuple[bool, str | None, str]:
    """Validate URI syntax, percent-encoding, and HTTP(S) host (DNS/IDN/IPv4/IPv6).

    Returns `(is_valid, error_message, lowercase_scheme)`.
    """
    cleaned = uri.strip()
    if not cleaned:
        return False, "URI must not be empty", ""
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or ch in _ILLEGAL_URI_CHARS for ch in cleaned):
        return False, "URI contains illegal whitespace, control, or unsafe characters", ""
    if _BAD_PERCENT_RE.search(cleaned):
        return False, "URI contains invalid or incomplete percent-encoding", ""
    try:
        parsed = urlsplit(cleaned)
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError as exc:
        return False, f"Malformed URI: {exc}", ""

    scheme = (parsed.scheme or "").lower()
    if not scheme or not _SCHEME_RE.match(scheme) or scheme in FORBIDDEN_URI_SCHEMES:
        return False, f"Protocol scheme '{scheme or 'empty'}' is forbidden or invalid", scheme

    if scheme in ("http", "https"):
        if not hostname:
            return False, "HTTP(S) URI must include a valid hostname", scheme
        # 1. Valid IPv4 or IPv6 literal
        try:
            ipaddress.ip_address(hostname)
            return True, None, scheme
        except ValueError:
            pass
        # 2. Valid ASCII or IDNA hostname
        trimmed_host = hostname.rstrip(".")
        if not trimmed_host or len(trimmed_host) > 253:
            return False, "HTTP(S) hostname is empty or exceeds maximum length", scheme
        try:
            ascii_host = trimmed_host.encode("idna").decode("ascii")
        except UnicodeError:
            return False, "HTTP(S) hostname failed IDNA validation", scheme
        labels = ascii_host.split(".")
        if any(not _DNS_LABEL_RE.match(label) for label in labels):
            return False, f"HTTP(S) hostname '{hostname}' contains invalid characters", scheme

    return True, None, scheme


class CapabilitySpec(BaseModel):
    type: CapabilityType
    id: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=500)
    mime_globs: list[str] = Field(default_factory=list)


class PlatformSpec(BaseModel):
    platform_key: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    display_name: str = Field(min_length=1, max_length=120)
    allowed_schemes: list[str] = Field(default_factory=list)
    launch_uri_template: str | None = Field(default=None, max_length=512)
    store_url_template: str | None = Field(default=None, max_length=512)
    id_pattern: str = Field(default=r"^[A-Za-z0-9._-]+$", max_length=256)
    launch_label: str = Field(default="", max_length=120)

    @field_validator("allowed_schemes")
    @classmethod
    def _validate_schemes(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in values:
            scheme = raw.strip().lower().rstrip(":")
            if not _SCHEME_RE.match(scheme) or scheme in FORBIDDEN_URI_SCHEMES:
                raise ValueError(f"Unsupported or forbidden URI scheme '{raw}'")
            if scheme not in cleaned:
                cleaned.append(scheme)
        return cleaned

    @field_validator("id_pattern")
    @classmethod
    def _validate_regex(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"Invalid id_pattern regex: {exc}") from exc
        return value

    @field_validator("store_url_template")
    @classmethod
    def _validate_store_url_template(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return None
        if not (trimmed.startswith("https://") or trimmed.startswith("http://")):
            raise ValueError("store_url_template must start with http:// or https://")
        return trimmed

    @model_validator(mode="after")
    def _validate_launch_template_scheme(self) -> PlatformSpec:
        if self.launch_uri_template:
            tpl = self.launch_uri_template.strip()
            scheme, sep, _ = tpl.partition("://")
            scheme_l = scheme.lower()
            if not sep or not _SCHEME_RE.match(scheme_l) or scheme_l in FORBIDDEN_URI_SCHEMES:
                raise ValueError(f"Invalid launch_uri_template scheme in '{tpl}'")
            if scheme_l not in ("http", "https") and scheme_l not in self.allowed_schemes:
                raise ValueError(
                    f"launch_uri_template scheme '{scheme_l}' must be declared in allowed_schemes"
                )
            self.launch_uri_template = tpl
        return self


class AppearanceSpec(BaseModel):
    theme_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,63}$")
    display_name: str = Field(min_length=1, max_length=120)
    theme_file: str | None = Field(default=None, max_length=256)
    tokens: dict[str, str] = Field(default_factory=dict)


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
    min_deerport_version: str = Field(default="2.0.0", max_length=32)
    description: str = Field(default="", max_length=500)
    categories: list[PluginCategory] = Field(default_factory=list)
    runtime: RuntimeType = "python_inproc"
    entrypoint: str | None = Field(default=None, max_length=256)
    capabilities: list[CapabilitySpec] = Field(default_factory=list)
    platform_specs: list[PlatformSpec] = Field(default_factory=list)
    appearance_spec: AppearanceSpec | None = None
    permissions: list[str] = Field(default_factory=list)
    hooks: list[HookSpec] = Field(default_factory=list)
    node_type_schemas: list[PluginNodeTypeSpec] = Field(default_factory=list)
    config_schema: dict[str, Any] = Field(default_factory=dict)
    ui_slots: list[UiSlotSpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_runtime_entrypoint(self) -> PluginManifest:
        if self.runtime == "python_inproc":
            if not self.entrypoint or not self.entrypoint.strip():
                raise ValueError("python_inproc plugins must declare a non-empty entrypoint")
            self.entrypoint = self.entrypoint.strip()
        elif self.runtime == "declarative":
            if self.entrypoint and self.entrypoint.strip():
                raise ValueError("declarative plugins must not declare an executable entrypoint")
            self.entrypoint = None
        return self
