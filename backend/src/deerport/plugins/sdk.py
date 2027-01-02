"""Python Capability SDK and external process/MCP bridge abstractions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import select

from deerport.domain.errors import ForbiddenError
from deerport.infra.db import Database
from deerport.infra.filesystem import resolve_safe_path_under_root
from deerport.infra.models import AuditLog, LibraryRoot, Node, PluginConfig
from deerport.services.node_service import NodeService
from deerport.services.proposal_service import ProposalService
from deerport.services.storage_service import StorageService


class PluginContext:
    """Permission-scoped Host SDK facade injected into user-trusted python_inproc plugins.

    Note: `permissions` enforces Host SDK call authorization and declares the plugin's
    capability contract; it is not an OS/interpreter sandbox for untrusted arbitrary Python code.
    """

    def __init__(
        self,
        *,
        plugin_id: str,
        permissions: set[str],
        db: Database,
        node_service: NodeService,
        storage_service: StorageService,
        proposal_service: ProposalService,
        register_capability: Callable[[str, str, Any], None],
        register_hook: Callable[[str, Callable[[dict[str, Any]], Any], int], None],
        emit_event: Callable[[str, dict[str, Any]], Any],
    ) -> None:
        self.plugin_id = plugin_id
        self.permissions = frozenset(permissions)
        self._db = db
        self._node_service = node_service
        self._storage_service = storage_service
        self._proposal_service = proposal_service
        self._register_capability = register_capability
        self._register_hook = register_hook
        self._emit_event = emit_event

    def _require(self, perm: str) -> None:
        if perm not in self.permissions:
            raise ForbiddenError(
                f"Plugin '{self.plugin_id}' lacks required permission '{perm}'",
                code="PLUGIN_PERMISSION_DENIED",
            )

    def register_importer(self, capability_id: str, fn: Callable[..., Any]) -> None:
        self._register_capability("importer", capability_id, fn)

    def register_adapter(self, capability_id: str, fn: Callable[..., Any]) -> None:
        self._register_capability("adapter", capability_id, fn)

    def register_scraper(self, capability_id: str, fn: Callable[..., Any]) -> None:
        self._register_capability("scraper", capability_id, fn)

    def on_event(
        self, event_name: str, handler: Callable[[dict[str, Any]], Any], *, priority: int = 50
    ) -> None:
        perm = f"events:subscribe:{event_name}"
        self._require(perm)
        self._register_hook(event_name, handler, priority)

    def get_config(self) -> dict[str, Any]:
        with self._db.session() as session:
            row = session.get(PluginConfig, self.plugin_id)
            return dict(row.config_json) if row and row.config_json else {}

    def get_thumbs_dir(self) -> Path:
        return self._db.settings.resolved_thumbs_dir()

    def list_library_roots(self) -> list[dict[str, Any]]:
        self._require("fs:read_library_roots")
        with self._db.session() as session:
            return self._storage_service.list_roots(session)

    def get_library_root_path(self, root_id: str) -> Path:
        self._require("fs:read_library_roots")
        with self._db.session() as session:
            root = session.get(LibraryRoot, root_id)
            if root is None or not root.enabled:
                raise ForbiddenError(f"Library root '{root_id}' unavailable")
            return Path(root.abs_path).resolve()

    def resolve_resource_path(self, resource_id: str) -> tuple[dict[str, Any], Path]:
        self._require("fs:read_library_roots")
        with self._db.session() as session:
            res, abs_path = self._storage_service.resolve_resource_file(session, resource_id)
            return self._storage_service.serialize_resource(res), abs_path

    def find_linked_resource(
        self, *, root_id: str, rel_path: str
    ) -> dict[str, Any] | None:
        self._require("fs:read_library_roots")
        with self._db.session() as session:
            return self._storage_service.find_linked_resource(
                session, root_id=root_id, rel_path=rel_path
            )

    def get_resource_node_count(self, resource_id: str) -> int:
        self._require("proposals:create")
        with self._db.session() as session:
            return self._storage_service.get_resource_node_count(session, resource_id)

    def _assert_own_inbox_draft(self, session, node_id: str) -> None:
        """Ensure a proposal-only plugin can only attach resources to its own inbox drafts."""
        node = session.get(Node, node_id)
        if node is None or node.lifecycle_state != "inbox":
            raise ForbiddenError(
                f"Plugin '{self.plugin_id}' can only attach resources to its own inbox drafts",
                code="PLUGIN_PERMISSION_DENIED",
            )
        owned = session.scalars(
            select(AuditLog.id).where(
                AuditLog.entity_type == "node",
                AuditLog.entity_id == node_id,
                AuditLog.action == "node.create",
                AuditLog.actor_type == "plugin",
                AuditLog.actor_id == self.plugin_id,
            )
        ).first()
        if owned is None:
            raise ForbiddenError(
                f"Plugin '{self.plugin_id}' cannot mutate drafts created by other actors",
                code="PLUGIN_PERMISSION_DENIED",
            )

    def attach_resource_to_own_inbox_draft(
        self, *, node_id: str, resource_id: str, role: str = "primary"
    ) -> dict[str, Any]:
        """Attach an existing resource strictly to an inbox draft owned by this plugin."""
        self._require("proposals:create")
        with self._db.session() as session:
            self._assert_own_inbox_draft(session, node_id)
            return self._storage_service.attach_resource(
                session, node_id=node_id, resource_id=resource_id, role=role
            )

    def create_inbox_draft_for_linked_file(
        self,
        *,
        root_id: str,
        rel_path: str,
        type_key: str,
        title: str,
        summary: str = "",
        tags: list[str] | None = None,
        role: str = "primary",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Atomically link a whitelisted local file and create a staged inbox draft in one transaction."""
        self._require("fs:read_library_roots")
        self._require("proposals:create")
        with self._db.session() as session:
            # Link/validate file in the same uncommitted transaction so failure leaves zero orphans
            resource = self._storage_service.link_local_file(
                session,
                root_id=root_id,
                rel_path=rel_path,
                node_id=None,
                role=role,
                commit=False,
            )
            draft = self._node_service.create_node(
                session,
                type_key=type_key,
                title=title,
                summary=summary,
                lifecycle_state="inbox",
                tags=tags,
                actor_type="plugin",
                actor_id=self.plugin_id,
                commit=False,
            )
            self._storage_service._attach_resource_internal(
                session, draft["id"], resource["id"], role=role
            )
            session.commit()
            return self._node_service.get_node_detail(session, draft["id"]), resource

    def link_local_file(
        self,
        *,
        root_id: str,
        rel_path: str,
        node_id: str | None = None,
        role: str = "primary",
        auto_bind_visual: bool = True,
        overwrite_visual: bool = False,
    ) -> dict[str, Any]:
        self._require("fs:read_library_roots")
        with self._db.session() as session:
            if node_id is not None:
                self._require("proposals:create")
                self._assert_own_inbox_draft(session, node_id)
            return self._storage_service.link_local_file(
                session,
                root_id=root_id,
                rel_path=rel_path,
                node_id=node_id,
                role=role,
                auto_bind_visual=auto_bind_visual,
                overwrite_visual=overwrite_visual,
            )

    def update_resource_metadata(
        self,
        resource_id: str,
        *,
        parsed_metadata: dict[str, Any],
        thumbnail_rel_path: str | None = None,
    ) -> dict[str, Any]:
        self._require("resources:update_metadata")
        with self._db.session() as session:
            return self._storage_service.update_resource_metadata(
                session,
                resource_id,
                parsed_metadata=parsed_metadata,
                thumbnail_rel_path=thumbnail_rel_path,
            )

    def create_inbox_node(
        self,
        *,
        type_key: str,
        title: str,
        summary: str = "",
        markdown_body: str = "",
        properties: dict[str, Any] | None = None,
        cover_resource_id: str | None = None,
        cover_portrait_resource_id: str | None = None,
        icon_resource_id: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Plugins can only create staged `inbox` drafts (never directly active without approval)."""
        self._require("proposals:create")
        with self._db.session() as session:
            return self._node_service.create_node(
                session,
                type_key=type_key,
                title=title,
                summary=summary,
                markdown_body=markdown_body,
                properties=properties or {},
                lifecycle_state="inbox",
                cover_resource_id=cover_resource_id,
                cover_portrait_resource_id=cover_portrait_resource_id,
                icon_resource_id=icon_resource_id,
                tags=tags,
                actor_type="plugin",
                actor_id=self.plugin_id,
            )

    def find_node_by_external_ref(
        self, *, platform: str, external_id: str
    ) -> dict[str, Any] | None:
        """Find an existing node matching properties.external_ref (platform + id) for idempotent import."""
        self._require("proposals:create")
        index = self.list_external_ref_index(platform=platform)
        return index.get(str(external_id).strip())

    def list_external_ref_index(self, *, platform: str) -> dict[str, dict[str, Any]]:
        """Build a single-query lookup map {external_id -> visual/id summary} for batch idempotent imports."""
        self._require("proposals:create")
        want_platform = platform.strip().lower()
        out: dict[str, dict[str, Any]] = {}
        with self._db.session() as session:
            rows = session.execute(
                select(
                    Node.id,
                    Node.properties_json,
                    Node.cover_resource_id,
                    Node.cover_portrait_resource_id,
                    Node.icon_resource_id,
                )
            ).all()
            for nid, props, cov, cov_p, icon in rows:
                ext = (props or {}).get("external_ref")
                if not isinstance(ext, dict):
                    continue
                if str(ext.get("platform", "")).strip().lower() != want_platform:
                    continue
                ext_id = str(ext.get("id", "")).strip()
                if ext_id and ext_id not in out:
                    out[ext_id] = {
                        "id": nid,
                        "cover_resource_id": cov,
                        "cover_portrait_resource_id": cov_p,
                        "icon_resource_id": icon,
                    }
        return out

    def import_local_file_to_vault(
        self,
        *,
        root_id: str,
        rel_path: str,
        node_id: str | None = None,
        role: str = "attachment",
        auto_bind_visual: bool = True,
        overwrite_visual: bool = False,
    ) -> dict[str, Any]:
        """Copy a whitelisted local file into managed Vault with SHA-256 dedup (no auto inbox draft)."""
        self._require("fs:read_library_roots")
        self._require("proposals:create")
        root_path = self.get_library_root_path(root_id)
        abs_file, _ = resolve_safe_path_under_root(root_path, rel_path)
        if not abs_file.exists() or not abs_file.is_file():
            raise FileNotFoundError(f"File not found inside library root: {rel_path}")
        with self._db.session() as session:
            if node_id is not None:
                self._assert_own_inbox_draft(session, node_id)
            with abs_file.open("rb") as fh:
                return self._storage_service.upload_managed_file(
                    session,
                    file_stream=fh,
                    filename=abs_file.name,
                    node_id=node_id,
                    role=role,
                    auto_bind_visual=auto_bind_visual,
                    overwrite_visual=overwrite_visual,
                    auto_stage_inbox=False,
                    actor_type="plugin",
                    actor_id=self.plugin_id,
                )

    def search_nodes(
        self,
        *,
        q: str | None = None,
        type_key: str | None = None,
        lifecycle_state: str = "active",
        tag: str | None = None,
        page: int = 1,
        page_size: int = 30,
    ) -> dict[str, Any]:
        """Search nodes through the versioned Host SDK (requires `nodes:read`)."""
        self._require("nodes:read")
        with self._db.session() as session:
            return self._node_service.list_nodes(
                session,
                q=q,
                type_key=type_key,
                lifecycle_state=lifecycle_state,
                tag=tag,
                page=page,
                page_size=min(max(page_size, 1), 100),
            )

    def submit_proposal(
        self,
        *,
        action_type: str,
        target_node_id: str | None,
        payload: dict[str, Any],
        rationale: str = "",
    ) -> dict[str, Any]:
        """Submit a structured Proposal for owner review (requires `proposals:create`)."""
        self._require("proposals:create")
        with self._db.session() as session:
            return self._proposal_service.create_proposal(
                session,
                action_type=action_type,
                target_node_id=target_node_id,
                payload=payload,
                source_actor=f"plugin:{self.plugin_id}",
                rationale=rationale,
            )

    def propose_node_update(
        self,
        *,
        target_node_id: str,
        payload: dict[str, Any],
        rationale: str = "",
    ) -> dict[str, Any]:
        self._require("proposals:create")
        with self._db.session() as session:
            return self._proposal_service.create_proposal(
                session,
                action_type="update_node",
                target_node_id=target_node_id,
                payload=payload,
                source_actor=f"plugin:{self.plugin_id}",
                rationale=rationale,
            )

    async def emit(self, event_name: str, payload: dict[str, Any]) -> Any:
        return await self._emit_event(event_name, payload)


class ExternalBridgeAdapter(ABC):
    """Abstract bridge protocol reserved for subprocess_rpc and mcp_bridge plugins (Phase 2/3)."""

    @abstractmethod
    async def health_check(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def invoke(self, capability_id: str, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class SubprocessRpcBridge(ExternalBridgeAdapter):
    """Reserved JSON-RPC over stdio bridge for isolated non-Python plugins."""

    def __init__(self, command: list[str]) -> None:
        self.command = command

    async def health_check(self) -> bool:
        return False

    async def invoke(self, capability_id: str, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError(
            "subprocess_rpc runtime bridge is scheduled for Phase 2/3"
        )


class McpServerBridge(ExternalBridgeAdapter):
    """Reserved bridge to mount external MCP servers as DeerPort plugin capabilities."""

    def __init__(self, server_url: str) -> None:
        self.server_url = server_url

    async def health_check(self) -> bool:
        return False

    async def invoke(self, capability_id: str, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError(
            "mcp_bridge runtime bridge is scheduled for Phase 2/3"
        )
