"""Proposal staging inbox, approval workflow, and AuditLog rollback endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from deerport.api.deps import (
    AppContainer,
    get_container,
    get_db_session,
    require_owner_session,
    require_scope,
)
from deerport.services.auth_service import Principal

router = APIRouter(tags=["proposals"])


class CreateProposalBody(BaseModel):
    action_type: str
    target_node_id: str | None = None
    payload: dict[str, Any]
    rationale: str = ""


class BatchApproveBody(BaseModel):
    proposal_ids: list[str] = Field(min_length=1)


@router.get("/proposals")
def list_proposals(
    status: str = "pending",
    limit: int = Query(default=100, ge=1, le=500),
    _principal: Principal = Depends(require_scope("read:nodes")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return {
        "items": container.proposal_service.list_proposals(
            session, status=status, limit=limit
        )
    }


@router.post("/proposals", status_code=201)
def create_proposal(
    body: CreateProposalBody,
    principal: Principal = Depends(require_scope("write:proposals")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    actor = (
        f"token:{principal.token_name}"
        if principal.token_name
        else f"{principal.actor_type}:{principal.actor_id}"
    )
    return container.proposal_service.create_proposal(
        session,
        action_type=body.action_type,
        target_node_id=body.target_node_id,
        payload=body.payload,
        source_actor=actor,
        rationale=body.rationale,
    )


@router.post("/proposals/{proposal_id}/approve")
def approve_proposal(
    proposal_id: str,
    owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.proposal_service.approve_proposal(
        session, proposal_id, reviewer=owner.actor_id
    )


@router.post("/proposals/batch-approve")
def batch_approve_proposals(
    body: BatchApproveBody,
    owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.proposal_service.batch_approve_proposals(
        session, body.proposal_ids, reviewer=owner.actor_id
    )


@router.post("/proposals/{proposal_id}/reject")
def reject_proposal(
    proposal_id: str,
    owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.proposal_service.reject_proposal(
        session, proposal_id, reviewer=owner.actor_id
    )


@router.get("/audit-logs")
def list_audit_logs(
    entity_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    _principal: Principal = Depends(require_scope("read:nodes")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return {
        "items": container.proposal_service.list_audit_logs(
            session, entity_id=entity_id, limit=limit
        )
    }


@router.post("/audit-logs/{audit_id}/rollback")
def rollback_audit_log(
    audit_id: str,
    force: bool = Query(default=False),
    owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.proposal_service.rollback_audit_log(
        session, audit_id, actor_id=owner.actor_id, force=force
    )
