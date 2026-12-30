"""Unified Tool Registry shared by MCP (Streamable HTTP & stdio) and future Web AI Copilot."""

from __future__ import annotations

from typing import Any

from deerport.domain.errors import ForbiddenError, SecurityBoundaryError
from deerport.infra.db import Database
from deerport.services.auth_service import Principal
from deerport.services.node_service import NodeService
from deerport.services.proposal_service import ProposalService


class ToolRegistry:
    """Policy-enforced tool layer for AI agents (read + proposal staging + optional trusted direct write)."""

    def __init__(
        self,
        *,
        db: Database,
        node_service: NodeService,
        proposal_service: ProposalService,
    ) -> None:
        self.db = db
        self.node_service = node_service
        self.proposal_service = proposal_service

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

    def delete_physical_file_guard(self, principal: Principal, resource_id: str) -> None:
        """Hard security redline: AI tools can never physically delete disk files."""
        raise SecurityBoundaryError(
            f"Physical file deletion of resource '{resource_id}' is forbidden for AI/MCP actors",
            code="PHYSICAL_DELETE_FORBIDDEN_FOR_AI",
        )
