"""Shared pytest fixtures for isolated DeerPort v2 testing."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from deerport.config import Settings
from deerport.main import create_app


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        allow_lan=False,
        allow_host_open=True,
        session_secret="test-session-secret-deerport-v2",
        login_rate_limit_attempts=3,
        login_rate_limit_window_seconds=60,
    )


@pytest.fixture()
def app(test_settings: Settings):
    return create_app(test_settings)


@pytest.fixture()
def client(app):
    with TestClient(app) as tc:
        yield tc


@pytest.fixture()
def owner_client(client: TestClient) -> TestClient:
    resp = client.post("/api/v1/auth/setup", json={"passcode": "secret1234"})
    assert resp.status_code == 201, resp.text
    return client


def issue_scoped_token(owner_client: TestClient, name: str, scopes: list[str]) -> str:
    resp = owner_client.post(
        "/api/v1/auth/tokens",
        json={"name": name, "scopes": scopes},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["raw_token"]
