"""DeerPort CLI: serve HTTP/LAN backend, run local stdio MCP server, or initialize passcode."""

from __future__ import annotations

import argparse
import sys

import uvicorn

from deerport.config import Settings
from deerport.main import build_container, create_app
from deerport.mcp.server import build_mcp_server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="deerport", description="DeerPort v2 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    serve_p = sub.add_parser("serve", help="Run the DeerPort FastAPI server")
    serve_p.add_argument("--host", default=None, help="Bind host (default from DEERPORT_HOST)")
    serve_p.add_argument("--port", type=int, default=None, help="Bind port (default from DEERPORT_PORT)")
    serve_p.add_argument("--lan", action="store_true", help="Enable trusted LAN mode")

    sub.add_parser("mcp-stdio", help="Run DeerPort MCP server over local stdio transport")

    init_p = sub.add_parser("init-passcode", help="Initialize single-user passcode")
    init_p.add_argument("--passcode", required=True, help="Initial owner passcode")

    args = parser.parse_args(argv)

    if args.command == "serve":
        settings = Settings()
        if args.lan:
            settings.allow_lan = True
        host = args.host or ("0.0.0.0" if settings.allow_lan else settings.host)
        port = args.port or settings.port
        app = create_app(settings)
        uvicorn.run(app, host=host, port=port, log_level="info")
        return

    if args.command == "mcp-stdio":
        # Never write non-protocol output to stdout in stdio MCP mode
        settings = Settings()
        container = build_container(settings)
        server = build_mcp_server(container.tool_registry)
        try:
            server.run(transport="stdio")
        finally:
            container.db.dispose()
        return

    if args.command == "init-passcode":
        settings = Settings()
        container = build_container(settings)
        try:
            with container.db.session() as session:
                container.auth_service.setup_passcode(session, args.passcode)
            print("Passcode initialized successfully.", file=sys.stderr)
        finally:
            container.db.dispose()
        return


if __name__ == "__main__":
    main()
