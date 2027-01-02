"""DeerPort Read-Write MCP Server supporting both Streamable HTTP (LAN) and local stdio."""

from __future__ import annotations

import contextvars
import json
import logging
import os
from typing import Annotated, Any, NoReturn

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from deerport.domain.errors import AppError
from deerport.mcp.tool_registry import ToolRegistry
from deerport.services.auth_service import Principal

logger = logging.getLogger("deerport.mcp")

current_mcp_principal: contextvars.ContextVar[Principal | None] = contextvars.ContextVar(
    "deerport_mcp_principal", default=None
)

_READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
_WRITE_SAFE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, open_world_hint=False
)
_WRITE_OPEN_WORLD = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, open_world_hint=True
)


def _fail(code: str, message: str, details: dict[str, Any] | None = None) -> NoReturn:
    raise ToolError(
        json.dumps(
            {"code": code, "message": message, "details": details or {}},
            ensure_ascii=False,
            default=str,
        )
    )


def _default_stdio_principal() -> Principal:
    scopes = {"read:nodes", "read:resources", "write:proposals"}
    if os.environ.get("DEERPORT_MCP_STDIO_DIRECT_WRITE", "").lower() in ("1", "true", "yes"):
        scopes.add("write:direct")
    return Principal(
        actor_type="token",
        actor_id="local-stdio",
        scopes=frozenset(scopes),
        token_name="local-stdio",
    )


def _resolve_principal() -> Principal:
    principal = current_mcp_principal.get()
    if principal is not None:
        return principal
    return _default_stdio_principal()


def build_mcp_server(registry: ToolRegistry) -> MCPServer:
    """Create a configured MCPServer instance bound to the unified ToolRegistry."""
    server = MCPServer(
        "deerport",
        instructions=(
            "DeerPort local-first personal knowledge and digital asset hub. "
            "Read tools query nodes, dynamic schemas, tags, links, and pending proposals. "
            "Write tools default to staging drafts in the inbox or creating pending proposals "
            "for user approval; direct_write=true requires an explicitly scoped token. "
            "Physical file deletion is strictly forbidden via MCP."
        ),
    )

    @server.tool(title="Search DeerPort Nodes", annotations=_READ_ONLY)
    def search_nodes(
        q: Annotated[str | None, Field(max_length=200, description="Full-text search query")] = None,
        type_key: Annotated[str | None, Field(description="Filter by NodeTypeSchema type_key")] = None,
        lifecycle_state: Annotated[
            str, Field(description="Filter by lifecycle_state: active, inbox, archived, or all")
        ] = "active",
        tag: Annotated[str | None, Field(description="Filter by tag name, slug, or id")] = None,
        rating_min: Annotated[
            int | None, Field(ge=1, le=10, description="Minimum per-tag rating (1..10)")
        ] = None,
        rating_max: Annotated[
            int | None, Field(ge=1, le=10, description="Maximum per-tag rating (1..10)")
        ] = None,
        sort: Annotated[
            str,
            Field(description="Sort order: updated_desc, created_desc, title_asc, rating_desc"),
        ] = "updated_desc",
        page: Annotated[int, Field(ge=1)] = 1,
        page_size: Annotated[int, Field(ge=1, le=100)] = 30,
    ) -> dict[str, Any]:
        """Search nodes across titles, summaries, markdown bodies, properties, and per-tag ratings."""
        try:
            return registry.search_nodes(
                _resolve_principal(),
                q=q,
                type_key=type_key,
                lifecycle_state=lifecycle_state,
                tag=tag,
                rating_min=rating_min,
                rating_max=rating_max,
                sort=sort,
                page=page,
                page_size=page_size,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Get Node Detail", annotations=_READ_ONLY)
    def get_node_detail(
        node_id: Annotated[str, Field(min_length=1, description="Target node ID")],
    ) -> dict[str, Any]:
        """Read full node detail including markdown body, properties, links, tags, and resources."""
        try:
            return registry.get_node_detail(_resolve_principal(), node_id=node_id)
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="List Node Type Schemas", annotations=_READ_ONLY)
    def list_node_types() -> dict[str, Any]:
        """List all registered NodeTypeSchemas and their field definitions."""
        try:
            return registry.list_node_types(_resolve_principal())
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="List Tags and Categories", annotations=_READ_ONLY)
    def list_tags(
        category_id: Annotated[str | None, Field(description="Optional tag category ID")] = None,
    ) -> dict[str, Any]:
        """List tag categories and tags in the library."""
        try:
            return registry.list_tags(_resolve_principal(), category_id=category_id)
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="List Pending Proposals", annotations=_READ_ONLY)
    def list_pending_proposals(
        status: Annotated[str, Field(description="pending, approved, rejected, or all")] = "pending",
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> dict[str, Any]:
        """List staged proposals awaiting review or already reviewed."""
        try:
            return registry.list_pending_proposals(
                _resolve_principal(), status=status, limit=limit
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Create Node (Draft or Direct)", annotations=_WRITE_SAFE)
    def create_node(
        title: Annotated[str, Field(min_length=1, max_length=300, description="Node title")],
        type_key: Annotated[str, Field(description="Registered NodeTypeSchema type_key")] = "item",
        summary: Annotated[str, Field(description="Short summary")] = "",
        markdown_body: Annotated[str, Field(description="Markdown body supporting [[wiki-link]]")] = "",
        properties: Annotated[
            dict[str, Any] | None, Field(description="Dynamic properties matching NodeTypeSchema")
        ] = None,
        tags: Annotated[list[str] | None, Field(description="Tag names to attach")] = None,
        tag_ratings: Annotated[
            list[dict[str, Any]] | None,
            Field(description="Structured per-tag ratings: [{name, rating: 1..10|null}]"),
        ] = None,
        rationale: Annotated[str, Field(description="Reason for creating this node")] = "",
        direct_write: Annotated[
            bool,
            Field(description="Set true only if token has write:direct; otherwise creates inbox draft"),
        ] = False,
    ) -> dict[str, Any]:
        """Create a node draft in inbox (default) or directly in active state if authorized."""
        try:
            return registry.create_node(
                _resolve_principal(),
                type_key=type_key,
                title=title,
                summary=summary,
                markdown_body=markdown_body,
                properties=properties,
                tags=tags,
                tag_ratings=tag_ratings,
                rationale=rationale,
                direct_write=direct_write,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Propose or Apply Node Update", annotations=_WRITE_SAFE)
    def update_node(
        node_id: Annotated[str, Field(min_length=1, description="Target node ID")],
        title: Annotated[str | None, Field(description="Updated title")] = None,
        summary: Annotated[str | None, Field(description="Updated summary")] = None,
        markdown_body: Annotated[str | None, Field(description="Updated markdown body")] = None,
        properties: Annotated[
            dict[str, Any] | None, Field(description="Partial properties to merge")
        ] = None,
        add_tags: Annotated[list[str] | None, Field(description="Tags to add")] = None,
        tag_ratings: Annotated[
            list[dict[str, Any]] | None,
            Field(description="Per-tag ratings to attach or update: [{name, rating: 1..10|null}]"),
        ] = None,
        rationale: Annotated[str, Field(description="Explanation shown to user during review")] = "",
        direct_write: Annotated[
            bool,
            Field(description="Set true only if token has write:direct; otherwise creates a Proposal"),
        ] = False,
    ) -> dict[str, Any]:
        """Create a pending update Proposal (default) or directly update with AuditLog if authorized."""
        try:
            return registry.update_node(
                _resolve_principal(),
                node_id=node_id,
                title=title,
                summary=summary,
                markdown_body=markdown_body,
                properties=properties,
                add_tags=add_tags,
                tag_ratings=tag_ratings,
                rationale=rationale,
                direct_write=direct_write,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Propose or Create Bidirectional Node Link", annotations=_WRITE_SAFE)
    def link_nodes(
        source_node_id: Annotated[str, Field(min_length=1, description="Source node ID")],
        target_node_id: Annotated[str, Field(min_length=1, description="Target node ID")],
        relation_type: Annotated[
            str, Field(description="Semantic relation, e.g. related, ost_of, review_of, part_of")
        ] = "related",
        rationale: Annotated[str, Field(description="Reason for suggesting this link")] = "",
        direct_write: Annotated[
            bool,
            Field(description="Set true only if token has write:direct; otherwise creates a Proposal"),
        ] = False,
    ) -> dict[str, Any]:
        """Create a pending link Proposal (default) or directly create link if authorized."""
        try:
            return registry.link_nodes(
                _resolve_principal(),
                source_node_id=source_node_id,
                target_node_id=target_node_id,
                relation_type=relation_type,
                rationale=rationale,
                direct_write=direct_write,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="List Whitelisted Library Roots", annotations=_READ_ONLY)
    def list_library_roots() -> dict[str, Any]:
        """List enabled whitelisted Library Roots (never exposes raw host absolute paths)."""
        try:
            return registry.list_library_roots(_resolve_principal())
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Browse Library Root Directory", annotations=_READ_ONLY)
    def browse_library_root(
        root_id: Annotated[str, Field(min_length=1, description="Whitelisted LibraryRoot ID")],
        rel_path: Annotated[
            str, Field(max_length=1024, description="Relative path inside the library root")
        ] = "",
        limit: Annotated[int, Field(ge=1, le=500, description="Max directory entries to return")] = 100,
        offset: Annotated[int, Field(ge=0, description="Zero-based offset for pagination")] = 0,
    ) -> dict[str, Any]:
        """Safely list files and folders under an enabled whitelisted Library Root."""
        try:
            return registry.browse_library_root(
                _resolve_principal(),
                root_id=root_id,
                rel_path=rel_path,
                limit=limit,
                offset=offset,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Read Local Text Preview (Whitelisted)", annotations=_READ_ONLY)
    def read_local_text_preview(
        root_id: Annotated[str, Field(min_length=1, description="Whitelisted LibraryRoot ID")],
        rel_path: Annotated[
            str, Field(min_length=1, max_length=1024, description="Relative text file path")
        ],
        max_bytes: Annotated[
            int,
            Field(strict=True, ge=1, le=16384, description="Maximum bytes to read (1..16384)"),
        ] = 16384,
        encoding: Annotated[
            str | None,
            Field(
                description="Optional explicit encoding override (utf-8, cp932, gb18030, utf-16, etc.)"
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Safely read and sanitize a small clue text file (.url, README.txt, .nfo, .json, etc.) under a Library Root."""
        try:
            return registry.read_local_text_preview(
                _resolve_principal(),
                root_id=root_id,
                rel_path=rel_path,
                max_bytes=max_bytes,
                encoding=encoding,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Link Local Whitelisted File to Node", annotations=_WRITE_SAFE)
    def link_local_file(
        root_id: Annotated[str, Field(min_length=1, description="Whitelisted LibraryRoot ID")],
        rel_path: Annotated[str, Field(min_length=1, max_length=1024, description="Relative file path")],
        node_id: Annotated[str, Field(min_length=1, description="Target node ID")],
        role: Annotated[
            str,
            Field(
                description="Resource role: primary, attachment, cover_landscape, cover_portrait, icon, gallery"
            ),
        ] = "primary",
        auto_bind_visual: Annotated[
            bool,
            Field(
                description="Auto-bind matching cover/icon slot when role is cover_landscape/cover_portrait/icon"
            ),
        ] = True,
        overwrite_visual: Annotated[
            bool,
            Field(description="Overwrite an already occupied visual slot when auto_bind_visual is true"),
        ] = False,
        rationale: Annotated[str, Field(description="Reason for attaching this file")] = "",
        direct_write: Annotated[
            bool,
            Field(description="Set true only if token has write:direct; active nodes default to Proposal"),
        ] = False,
    ) -> dict[str, Any]:
        """Index and attach a whitelisted local file (direct for inbox drafts, Proposal for formal nodes)."""
        try:
            return registry.link_local_file(
                _resolve_principal(),
                root_id=root_id,
                rel_path=rel_path,
                node_id=node_id,
                role=role,
                auto_bind_visual=auto_bind_visual,
                overwrite_visual=overwrite_visual,
                rationale=rationale,
                direct_write=direct_write,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Set Node Visuals (Landscape/Portrait Cover & Icon)", annotations=_WRITE_SAFE)
    def set_node_visuals(
        node_id: Annotated[str, Field(min_length=1, description="Target node ID")],
        cover_resource_id: Annotated[
            str | None, Field(description="Image resource ID for landscape/default cover")
        ] = None,
        clear_cover: Annotated[bool, Field(description="Clear landscape cover pointer")] = False,
        cover_portrait_resource_id: Annotated[
            str | None, Field(description="Image resource ID for portrait cover (e.g. 2:3)")
        ] = None,
        clear_cover_portrait: Annotated[bool, Field(description="Clear portrait cover pointer")] = False,
        icon_resource_id: Annotated[
            str | None, Field(description="Image resource ID for independent top-left square icon")
        ] = None,
        clear_icon: Annotated[bool, Field(description="Clear independent icon pointer")] = False,
        rationale: Annotated[str, Field(description="Reason for updating visuals")] = "",
        direct_write: Annotated[
            bool,
            Field(description="Set true only if token has write:direct; active nodes default to Proposal"),
        ] = False,
    ) -> dict[str, Any]:
        """Set or clear landscape cover, portrait cover, or independent icon on a node."""
        try:
            return registry.set_node_visuals(
                _resolve_principal(),
                node_id=node_id,
                cover_resource_id=cover_resource_id,
                clear_cover=clear_cover,
                cover_portrait_resource_id=cover_portrait_resource_id,
                clear_cover_portrait=clear_cover_portrait,
                icon_resource_id=icon_resource_id,
                clear_icon=clear_icon,
                rationale=rationale,
                direct_write=direct_write,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Import Remote Raster Image into Local Vault", annotations=_WRITE_OPEN_WORLD)
    def import_remote_image(
        url: Annotated[str, Field(min_length=1, max_length=2048, description="Public HTTP/HTTPS image URL")],
        node_id: Annotated[str | None, Field(description="Optional target node ID")] = None,
        visual_slot: Annotated[
            str,
            Field(description="cover_landscape, cover_portrait, icon, gallery, or attachment"),
        ] = "attachment",
        display_name: Annotated[str | None, Field(max_length=160, description="Optional filename")] = None,
        auto_bind_visual: Annotated[bool, Field(description="Auto-bind visual slot when applicable")] = True,
        overwrite_visual: Annotated[bool, Field(description="Overwrite existing occupied visual slot")] = False,
        rationale: Annotated[str, Field(description="Source and image selection rationale")] = "",
        direct_write: Annotated[
            bool,
            Field(description="Set true only if token has write:direct; active nodes default to Proposal"),
        ] = False,
    ) -> dict[str, Any]:
        """Safely fetch a public HTTP/HTTPS raster image (anti-SSRF, Pillow-verified, SHA-256 deduped) into Vault."""
        try:
            return registry.import_remote_image(
                _resolve_principal(),
                url=url,
                node_id=node_id,
                visual_slot=visual_slot,
                display_name=display_name,
                auto_bind_visual=auto_bind_visual,
                overwrite_visual=overwrite_visual,
                rationale=rationale,
                direct_write=direct_write,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Upload Base64 Raster Image into Local Vault", annotations=_WRITE_SAFE)
    def upload_managed_image(
        image_base64: Annotated[str, Field(min_length=1, description="Base64-encoded raster image")],
        filename: Annotated[str, Field(min_length=1, max_length=160)] = "uploaded_image.png",
        node_id: Annotated[str | None, Field(description="Optional target node ID")] = None,
        visual_slot: Annotated[
            str,
            Field(description="cover_landscape, cover_portrait, icon, gallery, or attachment"),
        ] = "attachment",
        auto_bind_visual: Annotated[bool, Field(description="Auto-bind visual slot when applicable")] = True,
        overwrite_visual: Annotated[bool, Field(description="Overwrite existing occupied visual slot")] = False,
        rationale: Annotated[str, Field(description="Selection rationale")] = "",
        direct_write: Annotated[
            bool,
            Field(description="Set true only if token has write:direct; active nodes default to Proposal"),
        ] = False,
    ) -> dict[str, Any]:
        """Validate and store a Base64-encoded raster image into local Vault."""
        try:
            return registry.upload_managed_image(
                _resolve_principal(),
                image_base64=image_base64,
                filename=filename,
                node_id=node_id,
                visual_slot=visual_slot,
                auto_bind_visual=auto_bind_visual,
                overwrite_visual=overwrite_visual,
                rationale=rationale,
                direct_write=direct_write,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Extract Static Icon from Local .exe/.ico to Vault", annotations=_WRITE_SAFE)
    def extract_local_executable_icon(
        root_id: Annotated[str, Field(min_length=1, description="Whitelisted LibraryRoot ID")],
        rel_path: Annotated[str, Field(min_length=1, max_length=1024, description="Relative .exe/.ico path")],
        node_id: Annotated[str | None, Field(description="Optional target node ID")] = None,
        auto_bind_visual: Annotated[bool, Field(description="Auto-bind icon slot on node")] = True,
        overwrite_visual: Annotated[bool, Field(description="Overwrite existing icon slot")] = False,
        rationale: Annotated[str, Field(description="Reason for extracting icon")] = "",
        direct_write: Annotated[
            bool,
            Field(description="Set true only if token has write:direct; active nodes default to Proposal"),
        ] = False,
    ) -> dict[str, Any]:
        """Pure-static extraction of highest-resolution icon from local .exe/.ico into Vault PNG (never executes binary)."""
        try:
            return registry.extract_local_executable_icon(
                _resolve_principal(),
                root_id=root_id,
                rel_path=rel_path,
                node_id=node_id,
                auto_bind_visual=auto_bind_visual,
                overwrite_visual=overwrite_visual,
                rationale=rationale,
                direct_write=direct_write,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="List Installed Plugins", annotations=_READ_ONLY)
    def list_plugins(
        category: Annotated[
            str | None,
            Field(
                description="Optional category filter: appearance, external_library, launch_provider, media_adapter, metadata_scraper, automation_hook"
            ),
        ] = None,
    ) -> dict[str, Any]:
        """List installed DeerPort plugins metadata (never returns host absolute disk paths)."""
        try:
            return registry.list_plugins(_resolve_principal(), category=category)
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Scaffold .dpplugin Package in Immutable Staging", annotations=_WRITE_SAFE)
    def scaffold_plugin_package(
        plugin_id: Annotated[str, Field(min_length=3, max_length=121)],
        name: Annotated[str, Field(min_length=1, max_length=160)],
        category: Annotated[
            str,
            Field(
                description="appearance, external_library, launch_provider, media_adapter, metadata_scraper, or automation_hook"
            ),
        ],
        description: Annotated[str, Field(max_length=500)] = "",
        version: Annotated[str, Field(min_length=1, max_length=32)] = "0.1.0",
    ) -> dict[str, Any]:
        """Generate a valid .dpplugin scaffold stored strictly in immutable host staging (never installs or executes)."""
        try:
            return registry.scaffold_plugin_package(
                _resolve_principal(),
                plugin_id=plugin_id,
                name=name,
                category=category,  # type: ignore[arg-type]
                description=description,
                version=version,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Export Plugin Package to Immutable Staging", annotations=_WRITE_SAFE)
    def export_plugin_package(
        plugin_id: Annotated[str | None, Field(description="Installed plugin_id to export")] = None,
        root_id: Annotated[str | None, Field(description="Whitelisted LibraryRoot ID containing plugin source")] = None,
        rel_path: Annotated[str | None, Field(description="Relative plugin source directory under root_id")] = None,
    ) -> dict[str, Any]:
        """Package an installed plugin or whitelisted source directory into a standard .dpplugin in immutable staging."""
        try:
            return registry.export_plugin_package(
                _resolve_principal(),
                plugin_id=plugin_id,
                root_id=root_id,
                rel_path=rel_path,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Propose Installing or Upgrading a Plugin", annotations=_WRITE_SAFE)
    def propose_install_plugin(
        staging_id: Annotated[str | None, Field(description="Existing immutable staging_id")] = None,
        root_id: Annotated[str | None, Field(description="Whitelisted LibraryRoot ID containing .dpplugin")] = None,
        rel_path: Annotated[str | None, Field(description="Relative path to .dpplugin/.zip under root_id")] = None,
        enable_after_install: Annotated[bool, Field(description="Enable plugin once owner approves")] = True,
        rationale: Annotated[str, Field(description="Reason for installing/upgrading this plugin")] = "",
    ) -> dict[str, Any]:
        """Submit a high-risk install_plugin Proposal bound to immutable staging (requires human Web owner approval)."""
        try:
            return registry.propose_install_plugin(
                _resolve_principal(),
                staging_id=staging_id,
                root_id=root_id,
                rel_path=rel_path,
                enable_after_install=enable_after_install,
                rationale=rationale,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    @server.tool(title="Propose Enabling or Disabling a Plugin", annotations=_WRITE_SAFE)
    def propose_toggle_plugin(
        plugin_id: Annotated[str, Field(min_length=3, max_length=121)],
        enabled: Annotated[bool, Field(description="Desired enabled state")],
        rationale: Annotated[str, Field(description="Reason for toggling this plugin")] = "",
    ) -> dict[str, Any]:
        """Submit a toggle_plugin Proposal bound to exact installed version and content SHA-256."""
        try:
            return registry.propose_toggle_plugin(
                _resolve_principal(),
                plugin_id=plugin_id,
                enabled=enabled,
                rationale=rationale,
            )
        except AppError as exc:
            _fail(exc.code, exc.message, exc.details)

    return server
