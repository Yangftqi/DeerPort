"""FastAPI dependency container, authentication extraction, and scope enforcement."""

from __future__ import annotations

from collections.abc import Callable, Generator
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from deerport.config import Settings
from deerport.domain.errors import ForbiddenError, UnauthorizedError
from deerport.infra.db import Database
from deerport.mcp.tool_registry import ToolRegistry
from deerport.plugins.event_bus import EventBus
from deerport.plugins.kernel import PluginKernel
from deerport.services.auth_service import AuthService, Principal
from deerport.services.copilot_service import CopilotService
from deerport.services.llm_router import LlmRouterService
from deerport.services.node_service import NodeService
from deerport.services.proposal_service import ProposalService
from deerport.services.storage_service import StorageService


@dataclass
class AppContainer:
    settings: Settings
    db: Database
    auth_service: AuthService
    node_service: NodeService
    storage_service: StorageService
    proposal_service: ProposalService
    event_bus: EventBus
    plugin_kernel: PluginKernel
    tool_registry: ToolRegistry
    llm_router: LlmRouterService
    copilot_service: CopilotService


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def get_db_session(container: AppContainer = Depends(get_container)) -> Generator[Session, None, None]:
    with container.db.session() as session:
        yield session


def authenticate_request(
    request: Request,
    container: AppContainer,
    session: Session,
) -> Principal:
    """Authenticate caller via Bearer API Token or HttpOnly session cookie."""
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()
        return container.auth_service.verify_api_token(session, raw_token)

    cookie_val = request.cookies.get(container.settings.session_cookie_name)
    if cookie_val:
        return container.auth_service.verify_session_cookie(cookie_val)

    raise UnauthorizedError("Authentication required", code="AUTH_REQUIRED")


def get_current_principal(
    request: Request,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> Principal:
    return authenticate_request(request, container, session)


def require_scope(scope: str) -> Callable[..., Principal]:
    def _checker(principal: Principal = Depends(get_current_principal)) -> Principal:
        if not principal.has_scope(scope):
            raise ForbiddenError(
                f"Missing required scope '{scope}'",
                code="INSUFFICIENT_SCOPE",
            )
        return principal

    return _checker


def require_owner_session(principal: Principal = Depends(get_current_principal)) -> Principal:
    """Restrict interactive-only endpoints (like physical deletion) to human Web session."""
    if principal.actor_type != "user":
        raise ForbiddenError(
            "This operation requires an interactive owner session",
            code="OWNER_SESSION_REQUIRED",
        )
    return principal
