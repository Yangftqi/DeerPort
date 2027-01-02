"""Unified Tool Registry shared by MCP (Streamable HTTP & stdio) and future Web AI Copilot."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from deerport.domain.errors import (
    ForbiddenError,
    NotFoundError,
    SecurityBoundaryError,
    ValidationError,
)
from deerport.infra.db import Database
from deerport.infra.filesystem import resolve_safe_path_under_root
from deerport.infra.models import AuditLog, LibraryRoot, Node, NodeResource
from deerport.plugins.manifest import PluginCategory
from deerport.plugins.packager import (
    MAX_ARCHIVE_COMPRESSED_BYTES,
    export_directory_to_dpplugin,
    inspect_dpplugin_bytes,
    read_staged_dpplugin_bytes,
    scaffold_plugin_package_bytes,
)
from deerport.services.auth_service import Principal
from deerport.services.node_service import NodeService
from deerport.services.proposal_service import ProposalService
from deerport.services.remote_media import (
    decode_base64_image,
    extract_static_icon_png,
    fetch_remote_image_bytes,
    validate_raster_image_bytes,
)
from deerport.services.storage_service import StorageService

VALID_VISUAL_SLOTS = frozenset(
    {"cover_landscape", "cover_portrait", "icon", "gallery", "attachment"}
)


class ToolRegistry:
    """Policy-enforced tool layer for AI agents (read + proposal staging + optional trusted direct write)."""

    def __init__(
        self,
        *,
        db: Database,
        node_service: NodeService,
        proposal_service: ProposalService,
        storage_service: StorageService | None = None,
        plugin_kernel: Any | None = None,
    ) -> None:
        self.db = db
        self.node_service = node_service
        self.proposal_service = proposal_service
        self.storage_service = storage_service
        self.plugin_kernel = plugin_kernel

    @staticmethod
    def _require_scope(principal: Principal, scope: str) -> None:
        if not principal.has_scope(scope):
            raise ForbiddenError(
                f"Caller lacks required scope '{scope}'",
                code="INSUFFICIENT_SCOPE",
            )

    @staticmethod
    def _actor_label(principal: Principal) -> str:
        if principal.token_name:
            return f"mcp:{principal.token_name}"
        return f"{principal.actor_type}:{principal.actor_id}"

    # --- Read Tools ---

    def search_nodes(
        self,
        principal: Principal,
        *,
        q: str | None = None,
        type_key: str | None = None,
        lifecycle_state: str = "active",
        tag: str | None = None,
        rating_min: int | None = None,
        rating_max: int | None = None,
        sort: str = "updated_desc",
        page: int = 1,
        page_size: int = 30,
    ) -> dict[str, Any]:
        self._require_scope(principal, "read:nodes")
        with self.db.session() as session:
            return self.node_service.list_nodes(
                session,
                q=q,
                type_key=type_key,
                lifecycle_state=lifecycle_state,
                tag=tag,
                rating_min=rating_min,
                rating_max=rating_max,
                sort=sort,
                page=page,
                page_size=min(max(page_size, 1), 100),
            )

    def get_node_detail(self, principal: Principal, *, node_id: str) -> dict[str, Any]:
        self._require_scope(principal, "read:nodes")
        with self.db.session() as session:
            return self.node_service.get_node_detail(session, node_id)

    def list_node_types(self, principal: Principal) -> dict[str, Any]:
        self._require_scope(principal, "read:nodes")
        with self.db.session() as session:
            return {"items": self.node_service.list_schemas(session)}

    def list_tags(
        self, principal: Principal, *, category_id: str | None = None
    ) -> dict[str, Any]:
        self._require_scope(principal, "read:nodes")
        with self.db.session() as session:
            return {
                "categories": self.node_service.list_tag_categories(session),
                "tags": self.node_service.list_tags(session, category_id=category_id),
            }

    def list_pending_proposals(
        self, principal: Principal, *, status: str = "pending", limit: int = 50
    ) -> dict[str, Any]:
        self._require_scope(principal, "read:nodes")
        with self.db.session() as session:
            return {
                "items": self.proposal_service.list_proposals(
                    session, status=status, limit=min(max(limit, 1), 200)
                )
            }

    # --- Write Tools (Default: Inbox / Proposal; Trusted opt-in: Direct Write + AuditLog) ---

    def create_node(
        self,
        principal: Principal,
        *,
        type_key: str = "item",
        title: str,
        summary: str = "",
        markdown_body: str = "",
        properties: dict[str, Any] | None = None,
        tags: list[str] | None = None,
        tag_ratings: list[dict[str, Any]] | None = None,
        rationale: str = "",
        direct_write: bool = False,
    ) -> dict[str, Any]:
        if direct_write:
            self._require_scope(principal, "write:direct")
            with self.db.session() as session:
                node = self.node_service.create_node(
                    session,
                    type_key=type_key,
                    title=title,
                    summary=summary,
                    markdown_body=markdown_body,
                    properties=properties or {},
                    lifecycle_state="active",
                    tags=tags,
                    tag_ratings=tag_ratings,
                    actor_type=principal.actor_type,
                    actor_id=principal.actor_id,
                )
                return {"mode": "direct_write", "node": node}

        # Default safe mode: require write:proposals (or write:direct) and create staged `inbox` node
        if not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError(
                "Caller lacks required scope 'write:proposals'",
                code="INSUFFICIENT_SCOPE",
            )
        with self.db.session() as session:
            node = self.node_service.create_node(
                session,
                type_key=type_key,
                title=title,
                summary=summary,
                markdown_body=markdown_body,
                properties=properties or {},
                lifecycle_state="inbox",
                tags=tags,
                tag_ratings=tag_ratings,
                actor_type=principal.actor_type,
                actor_id=principal.actor_id,
            )
            return {
                "mode": "inbox_draft",
                "message": "Created node in inbox staging area awaiting user review",
                "rationale": rationale,
                "node": node,
            }

    def update_node(
        self,
        principal: Principal,
        *,
        node_id: str,
        title: str | None = None,
        summary: str | None = None,
        markdown_body: str | None = None,
        properties: dict[str, Any] | None = None,
        add_tags: list[str] | None = None,
        tag_ratings: list[dict[str, Any]] | None = None,
        rationale: str = "",
        direct_write: bool = False,
    ) -> dict[str, Any]:
        if direct_write:
            self._require_scope(principal, "write:direct")
            with self.db.session() as session:
                node = self.node_service.update_node(
                    session,
                    node_id,
                    title=title,
                    summary=summary,
                    markdown_body=markdown_body,
                    properties=properties,
                    merge_properties=True,
                    add_tags=add_tags,
                    tag_ratings=tag_ratings,
                    actor_type=principal.actor_type,
                    actor_id=principal.actor_id,
                )
                return {"mode": "direct_write", "node": node}

        if not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError(
                "Caller lacks required scope 'write:proposals'",
                code="INSUFFICIENT_SCOPE",
            )
        payload: dict[str, Any] = {}
        if title is not None:
            payload["title"] = title
        if summary is not None:
            payload["summary"] = summary
        if markdown_body is not None:
            payload["markdown_body"] = markdown_body
        if properties is not None:
            payload["properties"] = properties
        if add_tags is not None:
            payload["add_tags"] = add_tags
        if tag_ratings is not None:
            payload["tag_ratings"] = tag_ratings

        with self.db.session() as session:
            proposal = self.proposal_service.create_proposal(
                session,
                action_type="update_node",
                target_node_id=node_id,
                payload=payload,
                source_actor=self._actor_label(principal),
                rationale=rationale,
            )
            return {
                "mode": "proposal_staged",
                "message": "Created pending proposal in inbox awaiting user approval",
                "proposal": proposal,
            }

    def link_nodes(
        self,
        principal: Principal,
        *,
        source_node_id: str,
        target_node_id: str,
        relation_type: str = "related",
        rationale: str = "",
        direct_write: bool = False,
    ) -> dict[str, Any]:
        if direct_write:
            self._require_scope(principal, "write:direct")
            with self.db.session() as session:
                link = self.node_service.create_link(
                    session,
                    source_node_id=source_node_id,
                    target_node_id=target_node_id,
                    relation_type=relation_type,
                    origin="ai_proposal",
                    actor_type=principal.actor_type,
                    actor_id=principal.actor_id,
                )
                return {"mode": "direct_write", "link": link}

        if not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError(
                "Caller lacks required scope 'write:proposals'",
                code="INSUFFICIENT_SCOPE",
            )
        with self.db.session() as session:
            proposal = self.proposal_service.create_proposal(
                session,
                action_type="create_link",
                target_node_id=source_node_id,
                payload={
                    "source_node_id": source_node_id,
                    "target_node_id": target_node_id,
                    "relation_type": relation_type,
                },
                source_actor=self._actor_label(principal),
                rationale=rationale,
            )
            return {
                "mode": "proposal_staged",
                "message": "Created pending link proposal in inbox awaiting user approval",
                "proposal": proposal,
            }

    def list_library_roots(self, principal: Principal) -> dict[str, Any]:
        """List configured whitelisted Library Roots without exposing raw host abs_path."""
        self._require_scope(principal, "read:resources")
        if self.storage_service is None:
            raise ValidationError("Storage service is unavailable")
        with self.db.session() as session:
            roots = [
                r for r in self.storage_service.list_roots(session) if r.get("enabled")
            ]
            return {"items": roots}

    def browse_library_root(
        self,
        principal: Principal,
        *,
        root_id: str,
        rel_path: str = "",
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Browse entries inside an enabled whitelisted Library Root."""
        self._require_scope(principal, "read:resources")
        if self.storage_service is None:
            raise ValidationError("Storage service is unavailable")
        with self.db.session() as session:
            return self.storage_service.browse_root(
                session,
                root_id,
                rel_path=rel_path,
                limit=min(max(limit, 1), 500),
                offset=max(offset, 0),
            )

    def read_local_text_preview(
        self,
        principal: Principal,
        *,
        root_id: str,
        rel_path: str,
        max_bytes: int = 16384,
        encoding: str | None = None,
    ) -> dict[str, Any]:
        """Safely read and sanitize a bounded text preview under an enabled Library Root."""
        self._require_scope(principal, "read:resources")
        if self.storage_service is None:
            raise ValidationError("Storage service is unavailable")
        with self.db.session() as session:
            return self.storage_service.read_local_text_preview(
                session,
                root_id=root_id,
                rel_path=rel_path,
                max_bytes=max_bytes,
                encoding=encoding,
            )

    def link_local_file(
        self,
        principal: Principal,
        *,
        root_id: str,
        rel_path: str,
        node_id: str,
        role: str = "primary",
        auto_bind_visual: bool = True,
        overwrite_visual: bool = False,
        rationale: str = "",
        direct_write: bool = False,
    ) -> dict[str, Any]:
        """Link a whitelisted local file to a node (direct for inbox/authorized, Proposal for formal nodes)."""
        if self.storage_service is None:
            raise ValidationError("Storage service is unavailable")
        cleaned_role = role.strip() or "primary"
        if direct_write:
            self._require_scope(principal, "write:direct")
            with self.db.session() as session:
                node = session.get(Node, node_id)
                if node is None:
                    raise NotFoundError(f"Node '{node_id}' not found")
                existing_before = self.storage_service.find_linked_resource(
                    session, root_id=root_id, rel_path=rel_path
                )
                existing_nr = (
                    session.get(NodeResource, (node_id, existing_before["id"]))
                    if existing_before
                    else None
                )
                before_visuals = {
                    "cover_resource_id": node.cover_resource_id,
                    "cover_portrait_resource_id": node.cover_portrait_resource_id,
                    "icon_resource_id": node.icon_resource_id,
                    "was_attached": existing_nr is not None,
                    "prior_role": existing_nr.role if existing_nr is not None else None,
                }
                res = self.storage_service.link_local_file(
                    session,
                    root_id=root_id,
                    rel_path=rel_path,
                    node_id=node_id,
                    role=cleaned_role,
                    auto_bind_visual=auto_bind_visual,
                    overwrite_visual=overwrite_visual,
                    commit=False,
                )
                session.flush()
                session.add(
                    AuditLog(
                        actor_type=principal.actor_type,
                        actor_id=principal.actor_id,
                        action="resource.attach",
                        entity_type="node",
                        entity_id=node_id,
                        before_snapshot_json=before_visuals,
                        after_snapshot_json={
                            "resource_id": res["id"],
                            "root_id": root_id,
                            "rel_path": res["normalized_rel_path"],
                            "role": cleaned_role,
                            "bound_visual_slot": res.get("bound_visual_slot"),
                            "cover_resource_id": node.cover_resource_id,
                            "cover_portrait_resource_id": node.cover_portrait_resource_id,
                            "icon_resource_id": node.icon_resource_id,
                        },
                    )
                )
                session.commit()
                return {"mode": "direct_write", "resource": res}

        if not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError(
                "Caller lacks required scope 'write:proposals'",
                code="INSUFFICIENT_SCOPE",
            )
        with self.db.session() as session:
            node = session.get(Node, node_id)
            if node is None:
                raise NotFoundError(f"Node '{node_id}' not found")
            if node.lifecycle_state == "inbox":
                existing_before = self.storage_service.find_linked_resource(
                    session, root_id=root_id, rel_path=rel_path
                )
                existing_nr = (
                    session.get(NodeResource, (node_id, existing_before["id"]))
                    if existing_before
                    else None
                )
                before_visuals = {
                    "cover_resource_id": node.cover_resource_id,
                    "cover_portrait_resource_id": node.cover_portrait_resource_id,
                    "icon_resource_id": node.icon_resource_id,
                    "was_attached": existing_nr is not None,
                    "prior_role": existing_nr.role if existing_nr is not None else None,
                }
                res = self.storage_service.link_local_file(
                    session,
                    root_id=root_id,
                    rel_path=rel_path,
                    node_id=node_id,
                    role=cleaned_role,
                    auto_bind_visual=auto_bind_visual,
                    overwrite_visual=overwrite_visual,
                    commit=False,
                )
                session.flush()
                session.add(
                    AuditLog(
                        actor_type=principal.actor_type,
                        actor_id=principal.actor_id,
                        action="resource.attach",
                        entity_type="node",
                        entity_id=node_id,
                        before_snapshot_json=before_visuals,
                        after_snapshot_json={
                            "resource_id": res["id"],
                            "root_id": root_id,
                            "rel_path": res["normalized_rel_path"],
                            "role": cleaned_role,
                            "bound_visual_slot": res.get("bound_visual_slot"),
                            "cover_resource_id": node.cover_resource_id,
                            "cover_portrait_resource_id": node.cover_portrait_resource_id,
                            "icon_resource_id": node.icon_resource_id,
                        },
                    )
                )
                session.commit()
                return {
                    "mode": "inbox_draft",
                    "message": "Attached local resource directly to inbox draft",
                    "rationale": rationale,
                    "resource": res,
                }
            proposal = self.proposal_service.create_proposal(
                session,
                action_type="attach_resource",
                target_node_id=node_id,
                payload={
                    "root_id": root_id,
                    "rel_path": rel_path,
                    "role": cleaned_role,
                    "auto_bind_visual": auto_bind_visual,
                    "overwrite_visual": overwrite_visual,
                },
                source_actor=self._actor_label(principal),
                rationale=rationale,
            )
            return {
                "mode": "proposal_staged",
                "message": "Created pending attach_resource proposal awaiting user approval",
                "proposal": proposal,
            }

    def set_node_visuals(
        self,
        principal: Principal,
        *,
        node_id: str,
        cover_resource_id: str | None = None,
        clear_cover: bool = False,
        cover_portrait_resource_id: str | None = None,
        clear_cover_portrait: bool = False,
        icon_resource_id: str | None = None,
        clear_icon: bool = False,
        rationale: str = "",
        direct_write: bool = False,
    ) -> dict[str, Any]:
        """Set or clear landscape cover, portrait cover, or independent icon for a node."""
        if direct_write:
            self._require_scope(principal, "write:direct")
            with self.db.session() as session:
                node = self.node_service.set_node_visuals(
                    session,
                    node_id,
                    cover_resource_id=cover_resource_id,
                    clear_cover=clear_cover,
                    cover_portrait_resource_id=cover_portrait_resource_id,
                    clear_cover_portrait=clear_cover_portrait,
                    icon_resource_id=icon_resource_id,
                    clear_icon=clear_icon,
                    actor_type=principal.actor_type,
                    actor_id=principal.actor_id,
                )
                return {"mode": "direct_write", "node": node}

        if not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError(
                "Caller lacks required scope 'write:proposals'",
                code="INSUFFICIENT_SCOPE",
            )
        with self.db.session() as session:
            target = session.get(Node, node_id)
            if target is None:
                raise NotFoundError(f"Node '{node_id}' not found")
            if target.lifecycle_state == "inbox":
                updated = self.node_service.set_node_visuals(
                    session,
                    node_id,
                    cover_resource_id=cover_resource_id,
                    clear_cover=clear_cover,
                    cover_portrait_resource_id=cover_portrait_resource_id,
                    clear_cover_portrait=clear_cover_portrait,
                    icon_resource_id=icon_resource_id,
                    clear_icon=clear_icon,
                    actor_type=principal.actor_type,
                    actor_id=principal.actor_id,
                )
                return {
                    "mode": "inbox_draft",
                    "message": "Updated visual slots on inbox draft",
                    "rationale": rationale,
                    "node": updated,
                }
            payload: dict[str, Any] = {}
            if cover_resource_id is not None:
                payload["cover_resource_id"] = cover_resource_id
            if clear_cover:
                payload["clear_cover"] = True
            if cover_portrait_resource_id is not None:
                payload["cover_portrait_resource_id"] = cover_portrait_resource_id
            if clear_cover_portrait:
                payload["clear_cover_portrait"] = True
            if icon_resource_id is not None:
                payload["icon_resource_id"] = icon_resource_id
            if clear_icon:
                payload["clear_icon"] = True
            proposal = self.proposal_service.create_proposal(
                session,
                action_type="update_node",
                target_node_id=node_id,
                payload=payload,
                source_actor=self._actor_label(principal),
                rationale=rationale,
            )
            return {
                "mode": "proposal_staged",
                "message": "Created pending visual update proposal awaiting user approval",
                "proposal": proposal,
            }

    def _finalize_vault_image_import(
        self,
        principal: Principal,
        *,
        image_bytes: bytes,
        canonical_ext: str,
        canonical_mime: str,
        width: int,
        height: int,
        display_name: str,
        node_id: str | None,
        visual_slot: str,
        auto_bind_visual: bool,
        overwrite_visual: bool,
        source_url: str | None = None,
        source_rel_path: str | None = None,
        rationale: str = "",
        direct_write: bool = False,
    ) -> dict[str, Any]:
        assert self.storage_service is not None
        safe_stem = Path(display_name).stem or "imported_image"
        safe_filename = f"{safe_stem}{canonical_ext}"

        with self.db.session() as session:
            node = session.get(Node, node_id) if node_id else None
            if node_id and node is None:
                raise NotFoundError(f"Node '{node_id}' not found")

            # Always ingest into Vault CAS first (SHA-256 deduplicated, no auto inbox node)
            res = self.storage_service.upload_managed_file(
                session,
                file_stream=io.BytesIO(image_bytes),
                filename=safe_filename,
                content_type=canonical_mime,
                node_id=None,
                role=visual_slot,
                auto_bind_visual=False,
                auto_stage_inbox=False,
                actor_type=principal.actor_type,
                actor_id=principal.actor_id,
            )
            res["width"] = width
            res["height"] = height

            if node is None:
                session.add(
                    AuditLog(
                        actor_type=principal.actor_type,
                        actor_id=principal.actor_id,
                        action="resource.vault_import",
                        entity_type="resource",
                        entity_id=res["id"],
                        before_snapshot_json=None,
                        after_snapshot_json={
                            "resource_id": res["id"],
                            "sha256": res["sha256"],
                            "source_url": source_url,
                            "source_rel_path": source_rel_path,
                            "width": width,
                            "height": height,
                        },
                    )
                )
                session.commit()
                return {
                    "mode": "vault_only",
                    "resource": res,
                    "source_url": source_url,
                    "source_rel_path": source_rel_path,
                }

            if direct_write or node.lifecycle_state == "inbox":
                existing_nr = session.get(NodeResource, (node.id, res["id"]))
                before_visuals = {
                    "cover_resource_id": node.cover_resource_id,
                    "cover_portrait_resource_id": node.cover_portrait_resource_id,
                    "icon_resource_id": node.icon_resource_id,
                    "was_attached": existing_nr is not None,
                    "prior_role": existing_nr.role if existing_nr is not None else None,
                }
                res_obj = self.storage_service.get_resource(session, res["id"])
                self.storage_service._attach_resource_internal(
                    session, node.id, res_obj.id, role=visual_slot
                )
                bound_slot = self.storage_service._apply_auto_bind_visual(
                    session,
                    node_id=node.id,
                    resource=res_obj,
                    role=visual_slot,
                    auto_bind_visual=auto_bind_visual,
                    overwrite_visual=overwrite_visual,
                )
                session.flush()
                res["bound_visual_slot"] = bound_slot
                session.add(
                    AuditLog(
                        actor_type=principal.actor_type,
                        actor_id=principal.actor_id,
                        action="resource.attach",
                        entity_type="node",
                        entity_id=node.id,
                        before_snapshot_json=before_visuals,
                        after_snapshot_json={
                            "resource_id": res["id"],
                            "source_url": source_url,
                            "source_rel_path": source_rel_path,
                            "role": visual_slot,
                            "bound_visual_slot": bound_slot,
                            "cover_resource_id": node.cover_resource_id,
                            "cover_portrait_resource_id": node.cover_portrait_resource_id,
                            "icon_resource_id": node.icon_resource_id,
                        },
                    )
                )
                session.commit()
                return {
                    "mode": "direct_write" if direct_write else "inbox_draft",
                    "resource": res,
                    "bound_visual_slot": bound_slot,
                }

            proposal = self.proposal_service.create_proposal(
                session,
                action_type="attach_vault_resource",
                target_node_id=node.id,
                payload={
                    "resource_id": res["id"],
                    "role": visual_slot,
                    "source_url": source_url,
                    "source_rel_path": source_rel_path,
                    "width": width,
                    "height": height,
                    "auto_bind_visual": auto_bind_visual,
                    "overwrite_visual": overwrite_visual,
                },
                source_actor=self._actor_label(principal),
                rationale=rationale,
            )
            return {
                "mode": "proposal_staged",
                "message": "Imported image into local Vault and staged attach_vault_resource proposal",
                "resource": res,
                "proposal": proposal,
            }

    def import_remote_image(
        self,
        principal: Principal,
        *,
        url: str,
        node_id: str | None = None,
        visual_slot: str = "attachment",
        display_name: str | None = None,
        auto_bind_visual: bool = True,
        overwrite_visual: bool = False,
        rationale: str = "",
        direct_write: bool = False,
        resolver: Any = None,
        client_factory: Any = None,
    ) -> dict[str, Any]:
        """Fetch a remote raster image with anti-SSRF defense into local Vault."""
        if self.storage_service is None:
            raise ValidationError("Storage service is unavailable")
        if direct_write:
            self._require_scope(principal, "write:direct")
        elif not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError(
                "Caller lacks required scope 'write:proposals'",
                code="INSUFFICIENT_SCOPE",
            )
        slot = visual_slot.strip() or "attachment"
        if slot not in VALID_VISUAL_SLOTS:
            raise ValidationError(
                f"Invalid visual_slot '{visual_slot}'",
                details={"allowed": sorted(VALID_VISUAL_SLOTS)},
            )
        # Validate target node exists BEFORE making any outbound HTTP call
        if node_id:
            with self.db.session() as session:
                if session.get(Node, node_id) is None:
                    raise NotFoundError(f"Node '{node_id}' not found")

        fetch_kwargs: dict[str, Any] = {}
        if resolver is not None:
            fetch_kwargs["resolver"] = resolver
        if client_factory is not None:
            fetch_kwargs["client_factory"] = client_factory
        fetched = fetch_remote_image_bytes(url, **fetch_kwargs)
        chosen_name = (display_name or "").strip() or f"remote_{slot}"
        return self._finalize_vault_image_import(
            principal,
            image_bytes=fetched["bytes"],
            canonical_ext=fetched["ext"],
            canonical_mime=fetched["mime_type"],
            width=fetched["width"],
            height=fetched["height"],
            display_name=chosen_name,
            node_id=node_id,
            visual_slot=slot,
            auto_bind_visual=auto_bind_visual,
            overwrite_visual=overwrite_visual,
            source_url=fetched["final_url"],
            rationale=rationale,
            direct_write=direct_write,
        )

    def upload_managed_image(
        self,
        principal: Principal,
        *,
        image_base64: str,
        filename: str = "uploaded_image.png",
        node_id: str | None = None,
        visual_slot: str = "attachment",
        auto_bind_visual: bool = True,
        overwrite_visual: bool = False,
        rationale: str = "",
        direct_write: bool = False,
    ) -> dict[str, Any]:
        """Validate and store a Base64-encoded raster image into local Vault."""
        if self.storage_service is None:
            raise ValidationError("Storage service is unavailable")
        if direct_write:
            self._require_scope(principal, "write:direct")
        elif not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError(
                "Caller lacks required scope 'write:proposals'",
                code="INSUFFICIENT_SCOPE",
            )
        slot = visual_slot.strip() or "attachment"
        if slot not in VALID_VISUAL_SLOTS:
            raise ValidationError(
                f"Invalid visual_slot '{visual_slot}'",
                details={"allowed": sorted(VALID_VISUAL_SLOTS)},
            )
        raw = decode_base64_image(image_base64)
        ext, mime, width, height = validate_raster_image_bytes(raw)
        return self._finalize_vault_image_import(
            principal,
            image_bytes=raw,
            canonical_ext=ext,
            canonical_mime=mime,
            width=width,
            height=height,
            display_name=filename or "uploaded_image",
            node_id=node_id,
            visual_slot=slot,
            auto_bind_visual=auto_bind_visual,
            overwrite_visual=overwrite_visual,
            rationale=rationale,
            direct_write=direct_write,
        )

    def extract_local_executable_icon(
        self,
        principal: Principal,
        *,
        root_id: str,
        rel_path: str,
        node_id: str | None = None,
        auto_bind_visual: bool = True,
        overwrite_visual: bool = False,
        rationale: str = "",
        direct_write: bool = False,
    ) -> dict[str, Any]:
        """Pure-static extraction of .exe/.ico icon into Vault PNG (never executes target binary)."""
        if self.storage_service is None:
            raise ValidationError("Storage service is unavailable")
        self._require_scope(principal, "read:resources")
        if direct_write:
            self._require_scope(principal, "write:direct")
        elif not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError(
                "Caller lacks required scope 'write:proposals'",
                code="INSUFFICIENT_SCOPE",
            )
        with self.db.session() as session:
            root = session.get(LibraryRoot, root_id)
            if root is None:
                raise NotFoundError(f"Library root '{root_id}' not found")
            if not root.enabled:
                raise ForbiddenError(f"Library root '{root.name}' is disabled")
            abs_file, norm_rel = resolve_safe_path_under_root(Path(root.abs_path), rel_path)

        png_bytes, width, height = extract_static_icon_png(abs_file)
        return self._finalize_vault_image_import(
            principal,
            image_bytes=png_bytes,
            canonical_ext=".png",
            canonical_mime="image/png",
            width=width,
            height=height,
            display_name=f"{abs_file.stem}_icon.png",
            node_id=node_id,
            visual_slot="icon",
            auto_bind_visual=auto_bind_visual,
            overwrite_visual=overwrite_visual,
            source_rel_path=norm_rel,
            rationale=rationale or f"Statically extracted icon from {abs_file.name}",
            direct_write=direct_write,
        )

    def delete_physical_file_guard(self, principal: Principal, resource_id: str) -> None:
        """Hard security redline: AI tools can never physically delete disk files."""
        raise SecurityBoundaryError(
            f"Physical file deletion of resource '{resource_id}' is forbidden for AI/MCP actors",
            code="PHYSICAL_DELETE_FORBIDDEN_FOR_AI",
        )

    # --- Controlled Plugin Management Tools (Unified Anti-RCE & Immutable Staging) ---

    def list_plugins(
        self, principal: Principal, *, category: str | None = None
    ) -> dict[str, Any]:
        """List installed plugins metadata without exposing host absolute disk paths."""
        if not (principal.has_scope("read:nodes") or principal.has_scope("read:plugins")):
            raise ForbiddenError(
                "Caller lacks required scope 'read:nodes' or 'read:plugins'",
                code="INSUFFICIENT_SCOPE",
            )
        if self.plugin_kernel is None:
            raise ValidationError("Plugin kernel is unavailable")
        items = []
        for pl in self.plugin_kernel.list_plugins(category=category):
            items.append(
                {
                    "plugin_id": pl["plugin_id"],
                    "name": pl["name"],
                    "version": pl["version"],
                    "source_type": pl.get("source_type", "builtin" if pl.get("builtin") else "user_installed"),
                    "categories": pl["categories"],
                    "runtime": pl["runtime"],
                    "enabled": pl["enabled"],
                    "status": pl["status"],
                    "permissions": pl["permissions"],
                    "capabilities": pl["capabilities"],
                    "installed_content_sha256": pl.get("installed_content_sha256"),
                }
            )
        return {"items": items}

    def scaffold_plugin_package(
        self,
        principal: Principal,
        *,
        plugin_id: str,
        name: str,
        category: PluginCategory,
        description: str = "",
        version: str = "0.1.0",
    ) -> dict[str, Any]:
        """Generate a category .dpplugin scaffold and persist it strictly in immutable host staging (never installs)."""
        if not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError("Caller lacks required scope 'write:proposals'", code="INSUFFICIENT_SCOPE")
        if self.plugin_kernel is None:
            raise ValidationError("Plugin kernel is unavailable")
        archive_bytes, _ = scaffold_plugin_package_bytes(
            plugin_id=plugin_id,
            name=name,
            category=category,
            description=description,
            version=version,
        )
        staged = self.plugin_kernel.preflight_package(archive_bytes)
        return {
            "mode": "staged_only",
            "message": "Generated .dpplugin scaffold in immutable staging (not installed)",
            "staging_id": staged["staging_id"],
            "package_sha256": staged["package_sha256"],
            "content_sha256": staged["content_sha256"],
            "plugin_id": staged["plugin_id"],
            "version": staged["version"],
            "categories": staged["categories"],
            "runtime": staged["runtime"],
            "contains_executable_code": staged["contains_executable_code"],
            "file_count": staged["file_count"],
            "files": staged["files"],
        }

    def export_plugin_package(
        self,
        principal: Principal,
        *,
        plugin_id: str | None = None,
        root_id: str | None = None,
        rel_path: str | None = None,
    ) -> dict[str, Any]:
        """Export an installed plugin OR whitelisted LibraryRoot source directory into immutable host staging."""
        if not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError("Caller lacks required scope 'write:proposals'", code="INSUFFICIENT_SCOPE")
        if self.plugin_kernel is None:
            raise ValidationError("Plugin kernel is unavailable")
        if bool(plugin_id) == bool(root_id):
            raise ValidationError("Specify either plugin_id OR (root_id and rel_path), not both")

        if plugin_id:
            archive_bytes, summary = self.plugin_kernel.export_plugin(plugin_id)
            if summary["plugin_id"].startswith("deerport.builtin."):
                # Built-in exports are returned as staged template bytes only (never re-installable under builtin ID)
                staged_dir = self.plugin_kernel.db.settings.resolved_staging_plugins_dir()
                staged_dir.mkdir(parents=True, exist_ok=True)
                import uuid

                sid = uuid.uuid4().hex
                (staged_dir / f"{sid}.dpplugin").write_bytes(archive_bytes)
                return {
                    "mode": "staged_only",
                    "staging_id": sid,
                    "package_sha256": summary["package_sha256"],
                    "content_sha256": summary["content_sha256"],
                    "plugin_id": summary["plugin_id"],
                    "version": summary["version"],
                    "runtime": summary["runtime"],
                    "file_count": summary["file_count"],
                }
            staged = self.plugin_kernel.preflight_package(archive_bytes)
        else:
            self._require_scope(principal, "read:resources")
            assert root_id is not None
            with self.db.session() as session:
                root = session.get(LibraryRoot, root_id)
                if root is None:
                    raise NotFoundError(f"Library root '{root_id}' not found")
                if not root.enabled:
                    raise ForbiddenError(f"Library root '{root.name}' is disabled")
                abs_dir, _ = resolve_safe_path_under_root(Path(root.abs_path), rel_path or "")
            if not abs_dir.exists() or not abs_dir.is_dir():
                raise NotFoundError("Source plugin directory not found inside LibraryRoot")
            archive_bytes, _ = export_directory_to_dpplugin(abs_dir)
            staged = self.plugin_kernel.preflight_package(archive_bytes)

        return {
            "mode": "staged_only",
            "staging_id": staged["staging_id"],
            "package_sha256": staged["package_sha256"],
            "content_sha256": staged["content_sha256"],
            "plugin_id": staged["plugin_id"],
            "version": staged["version"],
            "categories": staged["categories"],
            "runtime": staged["runtime"],
            "contains_executable_code": staged["contains_executable_code"],
            "file_count": staged["file_count"],
            "files": staged["files"],
        }

    def propose_install_plugin(
        self,
        principal: Principal,
        *,
        staging_id: str | None = None,
        root_id: str | None = None,
        rel_path: str | None = None,
        enable_after_install: bool = True,
        rationale: str = "",
    ) -> dict[str, Any]:
        """Stage a .dpplugin and submit an install/upgrade Proposal requiring independent Web owner approval.

        Anti-RCE Redline: NO MCP/AI token (regardless of write:direct or admin:plugins) may directly
        install or execute python_inproc plugins without independent human Web owner approval.
        """
        if not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError("Caller lacks required scope 'write:proposals'", code="INSUFFICIENT_SCOPE")
        if self.plugin_kernel is None:
            raise ValidationError("Plugin kernel is unavailable")
        if bool(staging_id) == bool(root_id):
            raise ValidationError("Provide either staging_id OR (root_id and rel_path)")

        if root_id:
            self._require_scope(principal, "read:resources")
            if not rel_path:
                raise ValidationError("rel_path is required when installing from a LibraryRoot")
            with self.db.session() as session:
                root = session.get(LibraryRoot, root_id)
                if root is None:
                    raise NotFoundError(f"Library root '{root_id}' not found")
                if not root.enabled:
                    raise ForbiddenError(f"Library root '{root.name}' is disabled")
                abs_file, _ = resolve_safe_path_under_root(Path(root.abs_path), rel_path)
            if not abs_file.exists() or not abs_file.is_file():
                raise NotFoundError("Plugin package file not found inside LibraryRoot")
            if abs_file.stat().st_size > MAX_ARCHIVE_COMPRESSED_BYTES:
                raise ValidationError(
                    f"Plugin archive exceeds maximum compressed size ({MAX_ARCHIVE_COMPRESSED_BYTES} bytes)",
                    code="PLUGIN_PACKAGE_TOO_LARGE",
                )
            # Copy & lock into immutable host staging immediately (anti-TOCTOU, zero Python import)
            staged = self.plugin_kernel.preflight_package(abs_file.read_bytes())
            bound_staging_id = staged["staging_id"]
            bound_sha256 = staged["package_sha256"]
        else:
            assert staging_id is not None
            raw = read_staged_dpplugin_bytes(
                self.plugin_kernel.db.settings.resolved_staging_plugins_dir(),
                staging_id,
            )
            inspected = inspect_dpplugin_bytes(
                raw, builtin_ids=self.plugin_kernel.builtin_plugin_ids()
            )
            bound_staging_id = staging_id
            bound_sha256 = inspected["package_sha256"]

        with self.db.session() as session:
            proposal = self.proposal_service.create_proposal(
                session,
                action_type="install_plugin",
                target_node_id=None,
                payload={
                    "staging_id": bound_staging_id,
                    "package_sha256": bound_sha256,
                    "enable_after_install": enable_after_install,
                },
                source_actor=self._actor_label(principal),
                rationale=rationale or "Plugin install/upgrade proposal staged for owner review",
            )
        return {
            "mode": "proposal_staged",
            "message": "Plugin package locked in immutable staging; human owner approval in Web Inbox is required",
            "proposal": proposal,
        }

    def propose_toggle_plugin(
        self,
        principal: Principal,
        *,
        plugin_id: str,
        enabled: bool,
        rationale: str = "",
    ) -> dict[str, Any]:
        """Submit a toggle_plugin Proposal bound to exact installed version & content SHA-256."""
        if not (principal.has_scope("write:proposals") or principal.has_scope("write:direct")):
            raise ForbiddenError("Caller lacks required scope 'write:proposals'", code="INSUFFICIENT_SCOPE")
        if self.plugin_kernel is None:
            raise ValidationError("Plugin kernel is unavailable")
        with self.db.session() as session:
            proposal = self.proposal_service.create_proposal(
                session,
                action_type="toggle_plugin",
                target_node_id=None,
                payload={"plugin_id": plugin_id, "enabled": bool(enabled)},
                source_actor=self._actor_label(principal),
                rationale=rationale or f"Request to {'enable' if enabled else 'disable'} plugin '{plugin_id}'",
            )
        return {
            "mode": "proposal_staged",
            "message": "Plugin toggle proposal staged; human owner approval in Web Inbox is required",
            "proposal": proposal,
        }
