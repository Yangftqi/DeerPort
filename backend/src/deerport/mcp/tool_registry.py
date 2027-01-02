"""Unified Tool Registry shared by MCP (Streamable HTTP & stdio) and future Web AI Copilot."""

from __future__ import annotations

from typing import Any

from deerport.domain.errors import (
    ForbiddenError,
    NotFoundError,
    SecurityBoundaryError,
    ValidationError,
)
from deerport.infra.db import Database
from deerport.infra.models import AuditLog, Node
from deerport.services.auth_service import Principal
from deerport.services.node_service import NodeService
from deerport.services.proposal_service import ProposalService
from deerport.services.storage_service import StorageService


class ToolRegistry:
    """Policy-enforced tool layer for AI agents (read + proposal staging + optional trusted direct write)."""

    def __init__(
        self,
        *,
        db: Database,
        node_service: NodeService,
        proposal_service: ProposalService,
        storage_service: StorageService | None = None,
    ) -> None:
        self.db = db
        self.node_service = node_service
        self.proposal_service = proposal_service
        self.storage_service = storage_service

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

    def link_local_file(
        self,
        principal: Principal,
        *,
        root_id: str,
        rel_path: str,
        node_id: str,
        role: str = "primary",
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
                res = self.storage_service.link_local_file(
                    session,
                    root_id=root_id,
                    rel_path=rel_path,
                    node_id=node_id,
                    role=cleaned_role,
                    commit=False,
                )
                session.add(
                    AuditLog(
                        actor_type=principal.actor_type,
                        actor_id=principal.actor_id,
                        action="resource.attach",
                        entity_type="node",
                        entity_id=node_id,
                        before_snapshot_json=None,
                        after_snapshot_json={
                            "resource_id": res["id"],
                            "root_id": root_id,
                            "rel_path": res["normalized_rel_path"],
                            "role": cleaned_role,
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
                res = self.storage_service.link_local_file(
                    session,
                    root_id=root_id,
                    rel_path=rel_path,
                    node_id=node_id,
                    role=cleaned_role,
                    commit=False,
                )
                session.add(
                    AuditLog(
                        actor_type=principal.actor_type,
                        actor_id=principal.actor_id,
                        action="resource.attach",
                        entity_type="node",
                        entity_id=node_id,
                        before_snapshot_json=None,
                        after_snapshot_json={
                            "resource_id": res["id"],
                            "root_id": root_id,
                            "rel_path": res["normalized_rel_path"],
                            "role": cleaned_role,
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
                payload={"root_id": root_id, "rel_path": rel_path, "role": cleaned_role},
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

    def delete_physical_file_guard(self, principal: Principal, resource_id: str) -> None:
        """Hard security redline: AI tools can never physically delete disk files."""
        raise SecurityBoundaryError(
            f"Physical file deletion of resource '{resource_id}' is forbidden for AI/MCP actors",
            code="PHYSICAL_DELETE_FORBIDDEN_FOR_AI",
        )
