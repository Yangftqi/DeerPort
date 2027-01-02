"""FastAPI application factory for DeerPort v2 (REST API + Streamable HTTP MCP + PWA Static Hosting)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import Receive, Scope, Send

from deerport import __version__
from deerport.api.deps import AppContainer, authenticate_request
from deerport.api.middleware.network_guard import LocalLanNetworkGuardMiddleware
from deerport.api.v1 import auth, copilot, llm, nodes, plugins, proposals, resources
from deerport.config import Settings
from deerport.domain.errors import AppError
from deerport.infra.db import Database
from deerport.mcp.server import build_mcp_server, current_mcp_principal
from deerport.mcp.tool_registry import ToolRegistry
from deerport.plugins.event_bus import EventBus
from deerport.plugins.kernel import PluginKernel
from deerport.services.auth_service import AuthService
from deerport.services.copilot_service import CopilotService
from deerport.services.llm_router import LlmRouterService
from deerport.services.node_service import NodeService
from deerport.services.proposal_service import ProposalService
from deerport.services.storage_service import StorageService


def build_container(settings: Settings | None = None) -> AppContainer:
    cfg = settings or Settings()
    cfg.ensure_directories()
    db = Database(cfg)
    db.init_schema()

    auth_service = AuthService(cfg)
    with db.session() as session:
        auth_service.ensure_initial_passcode_from_env(session)

    node_service = NodeService()
    storage_service = StorageService(cfg, node_service=node_service)
    proposal_service = ProposalService(node_service, storage_service=storage_service)
    event_bus = EventBus()
    plugin_kernel = PluginKernel(
        db=db,
        node_service=node_service,
        storage_service=storage_service,
        proposal_service=proposal_service,
        event_bus=event_bus,
    )
    node_service.plugin_kernel = plugin_kernel
    proposal_service.plugin_kernel = plugin_kernel
    plugin_kernel.discover_and_load_all()

    tool_registry = ToolRegistry(
        db=db,
        node_service=node_service,
        proposal_service=proposal_service,
        storage_service=storage_service,
        plugin_kernel=plugin_kernel,
    )
    llm_router = LlmRouterService(cfg)
    copilot_service = CopilotService(
        db=db,
        llm_router=llm_router,
        tool_registry=tool_registry,
        node_service=node_service,
    )

    return AppContainer(
        settings=cfg,
        db=db,
        auth_service=auth_service,
        node_service=node_service,
        storage_service=storage_service,
        proposal_service=proposal_service,
        event_bus=event_bus,
        plugin_kernel=plugin_kernel,
        tool_registry=tool_registry,
        llm_router=llm_router,
        copilot_service=copilot_service,
    )


class AuthenticatedMcpAsgiWrapper:
    """ASGI guard that enforces DeerPort Bearer/Session auth before forwarding to Streamable HTTP MCP."""

    def __init__(self, inner_app, container: AppContainer) -> None:
        self.inner_app = inner_app
        self.container = container

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.inner_app(scope, receive, send)
            return

        request = Request(scope, receive)
        try:
            with self.container.db.session() as session:
                principal = authenticate_request(request, self.container, session)
        except AppError as exc:
            resp = JSONResponse(
                status_code=exc.status_code,
                content={"code": exc.code, "message": exc.message, "details": exc.details},
            )
            await resp(scope, receive, send)
            return

        token_ctx = current_mcp_principal.set(principal)
        try:
            await self.inner_app(scope, receive, send)
        finally:
            current_mcp_principal.reset(token_ctx)


def create_app(settings: Settings | None = None) -> FastAPI:
    container = build_container(settings)
    mcp_server = build_mcp_server(container.tool_registry)
    mcp_http_app = mcp_server.streamable_http_app(
        streamable_http_path="/",
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        ),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with mcp_server.session_manager.run():
            yield
        await container.event_bus.drain()
        container.db.dispose()

    app = FastAPI(
        title="DeerPort v2",
        version=__version__,
        description="Local-First, LAN-accessible, AI-Native Universal Knowledge & Digital Asset Hub",
        lifespan=lifespan,
    )
    app.state.container = container
    app.state.mcp_server = mcp_server

    app.add_middleware(LocalLanNetworkGuardMiddleware, settings=container.settings)

    @app.exception_handler(AppError)
    async def _handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "details": exc.details},
        )

    @app.get("/api/health", tags=["system"])
    def health() -> dict:
        return {
            "status": "ok",
            "version": __version__,
            "mode": "lan" if container.settings.allow_lan else "local_only",
        }

    api_v1 = APIRouter(prefix="/api/v1")
    api_v1.include_router(auth.router)
    api_v1.include_router(nodes.router)
    api_v1.include_router(resources.router)
    api_v1.include_router(proposals.router)
    api_v1.include_router(plugins.router)
    api_v1.include_router(llm.router)
    api_v1.include_router(copilot.router)
    app.include_router(api_v1)

    # Mount Streamable HTTP MCP gateway at /mcp (LAN/local authenticated)
    app.mount("/mcp", AuthenticatedMcpAsgiWrapper(mcp_http_app, container))

    # Optionally serve built React/PWA frontend static bundle
    dist_dir = container.settings.frontend_dist_dir
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            if full_path.startswith("api/") or full_path.startswith("mcp"):
                return JSONResponse(
                    status_code=404,
                    content={"code": "NOT_FOUND", "message": "Endpoint not found"},
                )
            candidate = (dist_dir / full_path).resolve()
            if (
                full_path
                and candidate.is_relative_to(dist_dir.resolve())
                and candidate.is_file()
            ):
                return FileResponse(candidate)
            return FileResponse(dist_dir / "index.html")

    return app

