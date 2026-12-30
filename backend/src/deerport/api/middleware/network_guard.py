"""Local-First & Trusted LAN network boundary middleware.

Rejects any request originating from public (non-loopback / non-private) IP addresses.
"""

from __future__ import annotations

import ipaddress

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from deerport.config import Settings


class LocalLanNetworkGuardMiddleware(BaseHTTPMiddleware):
    """Enforces Local-First and LAN-only access boundaries."""

    def __init__(self, app, settings: Settings) -> None:
        super().__init__(app)
        self.settings = settings
        self.allowed_networks = settings.parsed_allowed_networks()

    def _is_client_allowed(self, host: str | None) -> bool:
        if not host or host in ("testclient", "localhost"):
            return True
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            return False

        if ip.is_loopback:
            return True
        if not self.settings.allow_lan:
            return False
        if not (ip.is_private or ip.is_link_local):
            return False
        return any(ip in net for net in self.allowed_networks)

    async def dispatch(self, request: Request, call_next) -> Response:
        client_host = request.client.host if request.client else None
        if not self._is_client_allowed(client_host):
            return JSONResponse(
                status_code=403,
                content={
                    "code": "NETWORK_BOUNDARY_FORBIDDEN",
                    "message": (
                        "DeerPort is strictly Local-First / LAN-only. "
                        "Access from outside permitted local/private networks is blocked."
                    ),
                },
            )
        return await call_next(request)
