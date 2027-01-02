"""Web streaming AI Copilot session and SSE chat endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from deerport.api.deps import AppContainer, get_container, get_db_session, require_owner_session
from deerport.services.auth_service import Principal

router = APIRouter(prefix="/copilot", tags=["copilot"])


class CopilotChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    session_id: str | None = None
    referenced_node_id: str | None = None


@router.get("/sessions")
def list_copilot_sessions(
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return {"items": container.copilot_service.list_sessions(session)}


@router.get("/sessions/{session_id}/messages")
def get_copilot_messages(
    session_id: str,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return {"items": container.copilot_service.get_session_messages(session, session_id)}


@router.delete("/sessions/{session_id}", status_code=204)
def delete_copilot_session(
    session_id: str,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> None:
    container.copilot_service.delete_session(session, session_id)


@router.post("/chat")
async def copilot_chat_stream(
    body: CopilotChatBody,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
) -> StreamingResponse:
    return StreamingResponse(
        container.copilot_service.stream_chat(
            message=body.message,
            session_id=body.session_id,
            referenced_node_id=body.referenced_node_id,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
