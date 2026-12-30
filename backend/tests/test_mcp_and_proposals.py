"""Tests for Read-Write MCP (Streamable HTTP + stdio), Proposal inbox, AuditLog rollback, and redlines."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import issue_scoped_token
from fastapi.testclient import TestClient

from deerport.domain.errors import SecurityBoundaryError
from deerport.services.auth_service import Principal


def _mcp_rpc(client: TestClient, token: str, method: str, params: dict, req_id: int = 1):
    return client.post(
        "/mcp/",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
    )


def test_streamable_http_mcp_auth_proposals_direct_write_and_rollback(owner_client: TestClient):
    # Unauthenticated /mcp rejected with 401
    mcp_client = TestClient(owner_client.app)
    unauth = mcp_client.post(
        "/mcp/",
        headers={"Accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    assert unauth.status_code == 401

    # Seed one active node
    base_node = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "Elden Ring", "summary": "Original summary"},
    ).json()

    # Token 1: default safe MCP token (read:nodes + write:proposals)
    safe_token = issue_scoped_token(owner_client, "safe-mcp", ["read:nodes", "write:proposals"])

    # List tools and confirm NO physical delete tool exists
    listed = _mcp_rpc(mcp_client, safe_token, "tools/list", {})
    assert listed.status_code == 200, listed.text
    tool_names = {t["name"] for t in listed.json()["result"]["tools"]}
    assert {
        "search_nodes",
        "get_node_detail",
        "list_node_types",
        "list_tags",
        "create_node",
        "update_node",
        "link_nodes",
    }.issubset(tool_names)
    assert not any("delete" in name for name in tool_names)

    # Safe token creates a new node -> lands in `inbox` staging area
    c_res = _mcp_rpc(
        mcp_client,
        safe_token,
        "tools/call",
        {
            "name": "create_node",
            "arguments": {
                "title": "Shadow of the Erdtree",
                "type_key": "item",
                "rationale": "Found DLC expansion",
            },
        },
        req_id=2,
    ).json()["result"]
    assert not c_res.get("isError")
    created_payload = c_res["structuredContent"]
    assert created_payload["mode"] == "inbox_draft"
    dlc_id = created_payload["node"]["id"]
    assert created_payload["node"]["lifecycle_state"] == "inbox"

    # Safe token proposes update on existing node -> creates Proposal, does NOT mutate active node yet
    u_res = _mcp_rpc(
        mcp_client,
        safe_token,
        "tools/call",
        {
            "name": "update_node",
            "arguments": {
                "node_id": base_node["id"],
                "summary": "AI-enriched summary of Elden Ring",
                "add_tags": ["soulslike"],
                "rationale": "Enriched summary and genre tag",
            },
        },
        req_id=3,
    ).json()["result"]
    assert not u_res.get("isError")
    prop_id = u_res["structuredContent"]["proposal"]["id"]

    # Safe token attempting direct_write=True is rejected
    denied = _mcp_rpc(
        mcp_client,
        safe_token,
        "tools/call",
        {
            "name": "update_node",
            "arguments": {
                "node_id": base_node["id"],
                "summary": "Bypass attempt",
                "direct_write": True,
            },
        },
        req_id=4,
    ).json()["result"]
    assert denied.get("isError") is True

    # Confirm active node is still unchanged prior to approval
    still_orig = owner_client.get(f"/api/v1/nodes/{base_node['id']}").json()
    assert still_orig["summary"] == "Original summary"

    # Owner approves proposal in Web Inbox
    approved = owner_client.post(f"/api/v1/proposals/{prop_id}/approve")
    assert approved.status_code == 200
    after_approve = owner_client.get(f"/api/v1/nodes/{base_node['id']}").json()
    assert after_approve["summary"] == "AI-enriched summary of Elden Ring"
    assert any(t["name"] == "soulslike" for t in after_approve["tags"])

    # Token 2: explicitly trusted write:direct token
    direct_token = issue_scoped_token(
        owner_client, "trusted-mcp", ["read:nodes", "write:direct"]
    )
    d_res = _mcp_rpc(
        mcp_client,
        direct_token,
        "tools/call",
        {
            "name": "update_node",
            "arguments": {
                "node_id": base_node["id"],
                "summary": "Trusted direct update",
                "direct_write": True,
            },
        },
        req_id=5,
    ).json()["result"]
    assert not d_res.get("isError")
    assert d_res["structuredContent"]["mode"] == "direct_write"

    # Link DLC to base game directly
    l_res = _mcp_rpc(
        mcp_client,
        direct_token,
        "tools/call",
        {
            "name": "link_nodes",
            "arguments": {
                "source_node_id": dlc_id,
                "target_node_id": base_node["id"],
                "relation_type": "part_of",
                "direct_write": True,
            },
        },
        req_id=6,
    ).json()["result"]
    assert not l_res.get("isError")

    # AuditLog rollback restores exact pre-direct-write state!
    logs = owner_client.get(
        "/api/v1/audit-logs", params={"entity_id": base_node["id"]}
    ).json()["items"]
    latest_update_log = next(lg for lg in logs if lg["action"] == "node.update")
    rb = owner_client.post(f"/api/v1/audit-logs/{latest_update_log['id']}/rollback")
    assert rb.status_code == 200
    rolled = owner_client.get(f"/api/v1/nodes/{base_node['id']}").json()
    assert rolled["summary"] == "AI-enriched summary of Elden Ring"

    # Hard redline guard check
    container = owner_client.app.state.container
    with pytest.raises(SecurityBoundaryError):
        container.tool_registry.delete_physical_file_guard(
            Principal("token", "t1", frozenset({"admin:system"})),
            "res-123",
        )


def test_stdio_mcp_subprocess_smoke(tmp_path: Path):
    """Spawn real `deerport mcp-stdio` subprocess and verify JSON-RPC initialize & tools/list."""
    env = os.environ.copy()
    env["DEERPORT_DATA_DIR"] = str(tmp_path / "stdio_data")
    env["PYTHONUTF8"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-m", "deerport.cli", "mcp-stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        assert proc.stdin and proc.stdout
        init_req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "pytest-stdio", "version": "1.0"},
            },
        }
        proc.stdin.write(json.dumps(init_req) + "\n")
        proc.stdin.flush()
        init_line = proc.stdout.readline()
        init_resp = json.loads(init_line)
        assert init_resp["id"] == 1
        assert "result" in init_resp

        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        )
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n"
        )
        proc.stdin.flush()
        tools_resp = json.loads(proc.stdout.readline())
        assert tools_resp["id"] == 2
        names = {t["name"] for t in tools_resp["result"]["tools"]}
        assert "search_nodes" in names
        assert "create_node" in names
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
