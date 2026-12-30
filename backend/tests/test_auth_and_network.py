"""Tests for authentication, scoped API tokens, rate limiting, and Local/LAN network guard."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from deerport.api.middleware.network_guard import LocalLanNetworkGuardMiddleware
from deerport.config import Settings


def test_unauthenticated_blocked_and_passcode_lifecycle(client: TestClient):
    # Health is open locally
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["mode"] == "local_only"

    # Protected routes return 401
    r = client.get("/api/v1/nodes")
    assert r.status_code == 401

    status = client.get("/api/v1/auth/status").json()
    assert status["initialized"] is False
    assert status["authenticated"] is False

    # Setup sets HttpOnly cookie
    setup = client.post("/api/v1/auth/setup", json={"passcode": "pass1234"})
    assert setup.status_code == 201
    assert "deerport_session" in setup.cookies

    # Can now read protected endpoint
    assert client.get("/api/v1/nodes").status_code == 200

    # Logout clears session
    client.post("/api/v1/auth/logout")
    assert client.get("/api/v1/nodes").status_code == 401

    # Wrong passcode triggers rate limit after 3 attempts
    for _ in range(3):
        bad = client.post("/api/v1/auth/login", json={"passcode": "wrong"})
        assert bad.status_code == 401
    limited = client.post("/api/v1/auth/login", json={"passcode": "pass1234"})
    assert limited.status_code == 429


def test_scoped_api_token_enforcement_and_revocation(owner_client: TestClient):
    # Create read-only token
    ro_resp = owner_client.post(
        "/api/v1/auth/tokens",
        json={"name": "readonly-agent", "scopes": ["read:nodes"]},
    )
    assert ro_resp.status_code == 201
    ro_data = ro_resp.json()
    ro_raw = ro_data["raw_token"]
    ro_id = ro_data["id"]

    # Use bare client without cookies (app lifespan is already running via owner_client)
    anon = TestClient(owner_client.app)
    headers = {"Authorization": f"Bearer {ro_raw}"}
    assert anon.get("/api/v1/nodes", headers=headers).status_code == 200
    # Missing write:direct scope -> 403
    denied = anon.post(
        "/api/v1/nodes",
        headers=headers,
        json={"type_key": "item", "title": "Should Fail"},
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "INSUFFICIENT_SCOPE"

    # Revoke token -> subsequent call returns 401
    rev = owner_client.delete(f"/api/v1/auth/tokens/{ro_id}")
    assert rev.status_code == 200
    assert rev.json()["revoked_at_utc"] is not None

    revoked = anon.get("/api/v1/nodes", headers={"Authorization": f"Bearer {ro_raw}"})
    assert revoked.status_code == 401
    assert revoked.json()["code"] == "TOKEN_REVOKED"


def test_local_lan_network_guard_blocks_public_ips(tmp_path: Path):
    # Local-only mode blocks LAN private IP and public IP
    local_settings = Settings(data_dir=tmp_path / "d1", allow_lan=False)
    local_guard = LocalLanNetworkGuardMiddleware(app=None, settings=local_settings)
    assert local_guard._is_client_allowed("127.0.0.1") is True
    assert local_guard._is_client_allowed("::1") is True
    assert local_guard._is_client_allowed("192.168.1.42") is False
    assert local_guard._is_client_allowed("8.8.8.8") is False

    # LAN mode allows RFC1918 private IPs, still strictly blocks public IPs even if misconfigured
    lan_settings = Settings(
        data_dir=tmp_path / "d2",
        allow_lan=True,
        allowed_cidrs="192.168.0.0/16,0.0.0.0/0",
    )
    lan_guard = LocalLanNetworkGuardMiddleware(app=None, settings=lan_settings)
    assert lan_guard._is_client_allowed("127.0.0.1") is True
    assert lan_guard._is_client_allowed("192.168.1.88") is True
    assert lan_guard._is_client_allowed("8.8.8.8") is False
    assert lan_guard._is_client_allowed("1.1.1.1") is False
