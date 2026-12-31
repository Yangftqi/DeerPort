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

        # Actual write call over stdio: create staged inbox node
        proc.stdin.write(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "create_node",
                        "arguments": {
                            "title": "Stdio Draft Node",
                            "type_key": "item",
                            "summary": "Created over stdio MCP",
                        },
                    },
                }
            )
            + "\n"
        )
        proc.stdin.flush()
        create_resp = json.loads(proc.stdout.readline())
        assert create_resp["id"] == 3
        assert not create_resp["result"].get("isError")
        created_data = create_resp["result"]["structuredContent"]
        assert created_data["mode"] == "inbox_draft"
        draft_id = created_data["node"]["id"]

        # Actual read call over stdio: search inbox nodes
        proc.stdin.write(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "search_nodes",
                        "arguments": {"q": "Stdio Draft", "lifecycle_state": "inbox"},
                    },
                }
            )
            + "\n"
        )
        proc.stdin.flush()
        search_resp = json.loads(proc.stdout.readline())
        assert search_resp["id"] == 4
        assert search_resp["result"]["structuredContent"]["total"] == 1

        # Actual update proposal call over stdio
        proc.stdin.write(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "update_node",
                        "arguments": {
                            "node_id": draft_id,
                            "summary": "Proposed summary via stdio",
                            "rationale": "Enrich draft summary",
                        },
                    },
                }
            )
            + "\n"
        )
        proc.stdin.flush()
        upd_resp = json.loads(proc.stdout.readline())
        assert upd_resp["id"] == 5
        assert not upd_resp["result"].get("isError")
        assert upd_resp["result"]["structuredContent"]["mode"] == "proposal_staged"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_selective_rollback_preserves_subsequent_edits_and_detects_conflicts(
    owner_client: TestClient,
):
    node = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "item",
            "title": "Original Title",
            "summary": "Summary v0",
            "properties": {"creator": "Studio A"},
            "tag_ratings": [{"name": "音乐", "rating": 8}],
        },
    ).json()
    nid = node["id"]

    # Edit 1: change summary only
    owner_client.patch(f"/api/v1/nodes/{nid}", json={"summary": "Summary v1"})
    # Edit 2: change title and add a new tag
    owner_client.patch(
        f"/api/v1/nodes/{nid}",
        json={"title": "Edited Title", "add_tags": ["剧情"]},
    )

    logs = owner_client.get("/api/v1/audit-logs", params={"entity_id": nid}).json()["items"]
    summary_log = next(
        lg
        for lg in logs
        if lg["action"] == "node.update"
        and lg["before_snapshot"]["summary"] == "Summary v0"
        and lg["after_snapshot"]["summary"] == "Summary v1"
    )

    # Rollback Edit 1 -> summary reverts to v0, while Edit 2's title & tag remain intact!
    rb1 = owner_client.post(f"/api/v1/audit-logs/{summary_log['id']}/rollback")
    assert rb1.status_code == 200, rb1.text
    assert rb1.json()["reverted_fields"] == ["summary"]
    after_rb1 = owner_client.get(f"/api/v1/nodes/{nid}").json()
    assert after_rb1["summary"] == "Summary v0"
    assert after_rb1["title"] == "Edited Title"
    assert {t["name"] for t in after_rb1["tags"]} == {"音乐", "剧情"}

    # Conflict test: edit summary S0 -> S2, then S2 -> S3; rolling back S0->S2 must 409 conflict!
    owner_client.patch(f"/api/v1/nodes/{nid}", json={"summary": "Summary v2"})
    owner_client.patch(f"/api/v1/nodes/{nid}", json={"summary": "Summary v3"})
    logs2 = owner_client.get("/api/v1/audit-logs", params={"entity_id": nid}).json()["items"]
    s2_log = next(
        lg
        for lg in logs2
        if lg["action"] == "node.update"
        and lg["before_snapshot"]["summary"] == "Summary v0"
        and lg["after_snapshot"]["summary"] == "Summary v2"
    )

    conflict = owner_client.post(f"/api/v1/audit-logs/{s2_log['id']}/rollback")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "ROLLBACK_CONFLICT"
    assert owner_client.get(f"/api/v1/nodes/{nid}").json()["summary"] == "Summary v3"

    # Explicit force=true overrides conflict while still preserving untouched title
    forced = owner_client.post(f"/api/v1/audit-logs/{s2_log['id']}/rollback?force=true")
    assert forced.status_code == 200
    after_force = owner_client.get(f"/api/v1/nodes/{nid}").json()
    assert after_force["summary"] == "Summary v0"
    assert after_force["title"] == "Edited Title"


def test_selective_rollback_properties_tags_and_node_create_protection(
    owner_client: TestClient,
):
    from deerport.infra.models import AuditLog

    node = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "item",
            "title": "PropTag Node",
            "summary": "S0",
            "properties": {"creator": "Studio A", "rating": 8},
            "tag_ratings": [
                {"name": "音乐", "rating": 8},
                {"name": "美术", "rating": 7},
            ],
        },
    ).json()
    nid = node["id"]

    # Log A: add property `release_date`, remove `rating`, change `音乐` rating 8->10, add tag `神作`
    owner_client.patch(
        f"/api/v1/nodes/{nid}",
        json={
            "properties": {"creator": "Studio A", "release_date": "2026-01-01"},
            "merge_properties": False,
            "tag_ratings": [
                {"name": "音乐", "rating": 10},
                {"name": "美术", "rating": 7},
                {"name": "神作", "rating": 9},
            ],
            "replace_tag_ratings": True,
        },
    )
    # Log B: touch DIFFERENT property (`creator`) and DIFFERENT tag (`美术` -> 9, add `独立`)
    owner_client.patch(
        f"/api/v1/nodes/{nid}",
        json={
            "properties": {"creator": "Studio B"},
            "merge_properties": True,
            "tag_ratings": [
                {"name": "美术", "rating": 9},
                {"name": "独立", "rating": 8},
            ],
        },
    )

    logs = owner_client.get("/api/v1/audit-logs", params={"entity_id": nid}).json()["items"]
    log_a = next(
        lg
        for lg in logs
        if lg["action"] == "node.update"
        and lg["after_snapshot"]["properties"].get("release_date") == "2026-01-01"
        and lg["after_snapshot"]["properties"].get("creator") == "Studio A"
    )

    # Selective rollback of Log A: removes `release_date`, restores `rating=8`, restores `音乐=8`, removes `神作`,
    # while PRESERVING Log B's `creator="Studio B"`, `美术=9`, and `独立=8`!
    rb = owner_client.post(f"/api/v1/audit-logs/{log_a['id']}/rollback")
    assert rb.status_code == 200, rb.text
    after_rb = owner_client.get(f"/api/v1/nodes/{nid}").json()
    assert after_rb["properties"] == {"creator": "Studio B", "rating": 8.0}
    tag_scores = {t["name"]: t["rating"] for t in after_rb["tags"]}
    assert tag_scores == {"音乐": 8, "美术": 9, "独立": 8}

    # Partial-conflict atomicity test: Log C changes BOTH `summary` and `properties.rating`,
    # then Log D changes `properties.rating` again. Rolling back Log C MUST 409 and NOT mutate `summary`!
    owner_client.patch(
        f"/api/v1/nodes/{nid}",
        json={"summary": "S1", "properties": {"rating": 9}, "merge_properties": True},
    )
    owner_client.patch(
        f"/api/v1/nodes/{nid}",
        json={"properties": {"rating": 10}, "merge_properties": True},
    )
    logs2 = owner_client.get("/api/v1/audit-logs", params={"entity_id": nid}).json()["items"]
    log_c = next(
        lg
        for lg in logs2
        if lg["action"] == "node.update"
        and lg["before_snapshot"]["summary"] == "S0"
        and lg["after_snapshot"]["summary"] == "S1"
    )
    conflict = owner_client.post(f"/api/v1/audit-logs/{log_c['id']}/rollback")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "ROLLBACK_CONFLICT"
    conflict_fields = {c["field"] for c in conflict.json()["details"]["conflicts"]}
    assert "properties.rating" in conflict_fields
    # Zero partial writes: summary MUST remain S1
    still_cur = owner_client.get(f"/api/v1/nodes/{nid}").json()
    assert still_cur["summary"] == "S1"
    assert still_cur["properties"]["rating"] == 10.0

    # Force rollback of Log C reverts summary & rating while keeping creator="Studio B" and tags intact
    forced = owner_client.post(f"/api/v1/audit-logs/{log_c['id']}/rollback?force=true")
    assert forced.status_code == 200
    after_force = owner_client.get(f"/api/v1/nodes/{nid}").json()
    assert after_force["summary"] == "S0"
    assert after_force["properties"] == {"creator": "Studio B", "rating": 8.0}

    # Tag-rating conflict atomicity test: Log T1 changes `summary` S0->ST1 AND tag `音乐` 8->9,
    # then Log T2 changes tag `音乐` 9->10 and adds unrelated tag `经典`.
    # Rolling back Log T1 MUST 409 on `tag:音乐` with zero partial write to `summary`,
    # and force=true reverts `音乐`->8 & `summary`->S0 while keeping `经典` intact!
    owner_client.patch(
        f"/api/v1/nodes/{nid}",
        json={"summary": "ST1", "tag_ratings": [{"name": "音乐", "rating": 9}]},
    )
    owner_client.patch(
        f"/api/v1/nodes/{nid}",
        json={
            "tag_ratings": [
                {"name": "音乐", "rating": 10},
                {"name": "经典", "rating": 10},
            ]
        },
    )
    logs_t = owner_client.get("/api/v1/audit-logs", params={"entity_id": nid}).json()["items"]
    log_t1 = next(
        lg
        for lg in logs_t
        if lg["action"] == "node.update"
        and lg["before_snapshot"]["summary"] == "S0"
        and lg["after_snapshot"]["summary"] == "ST1"
    )
    tag_conflict = owner_client.post(f"/api/v1/audit-logs/{log_t1['id']}/rollback")
    assert tag_conflict.status_code == 409
    assert tag_conflict.json()["code"] == "ROLLBACK_CONFLICT"
    t_conflict_fields = {c["field"] for c in tag_conflict.json()["details"]["conflicts"]}
    assert "tag:音乐" in t_conflict_fields
    # Zero partial write: summary must still be ST1
    mid_node = owner_client.get(f"/api/v1/nodes/{nid}").json()
    assert mid_node["summary"] == "ST1"
    assert next(t for t in mid_node["tags"] if t["name"] == "音乐")["rating"] == 10

    forced_t = owner_client.post(f"/api/v1/audit-logs/{log_t1['id']}/rollback?force=true")
    assert forced_t.status_code == 200
    after_t = owner_client.get(f"/api/v1/nodes/{nid}").json()
    assert after_t["summary"] == "S0"
    scores_after_t = {t["name"]: t["rating"] for t in after_t["tags"]}
    assert scores_after_t["音乐"] == 8
    assert scores_after_t["经典"] == 10

    # --- node.create rollback protections ---
    # 1. Unmodified created node -> rolls back cleanly
    n_clean = owner_client.post(
        "/api/v1/nodes", json={"type_key": "note", "title": "Clean Draft"}
    ).json()
    clean_logs = owner_client.get(
        "/api/v1/audit-logs", params={"entity_id": n_clean["id"]}
    ).json()["items"]
    clean_create_log = next(lg for lg in clean_logs if lg["action"] == "node.create")
    assert owner_client.post(
        f"/api/v1/audit-logs/{clean_create_log['id']}/rollback"
    ).status_code == 200
    assert owner_client.get(f"/api/v1/nodes/{n_clean['id']}").status_code == 404

    # 2. Edited created node -> 409 ROLLBACK_CONFLICT with detailed conflicts & destructive_delete flag
    create_log = next(lg for lg in logs2 if lg["action"] == "node.create")
    blocked_create = owner_client.post(
        f"/api/v1/audit-logs/{create_log['id']}/rollback"
    )
    assert blocked_create.status_code == 409
    assert blocked_create.json()["code"] == "ROLLBACK_CONFLICT"
    assert blocked_create.json()["details"]["destructive_delete"] is True
    assert len(blocked_create.json()["details"]["conflicts"]) > 0

    # 3. Missing after_snapshot_json on node.create -> MUST NOT delete without force=true
    n_nosnap = owner_client.post(
        "/api/v1/nodes", json={"type_key": "note", "title": "No Snapshot Node"}
    ).json()
    container = owner_client.app.state.container
    with container.db.session() as session:
        row = session.query(AuditLog).filter_by(
            entity_id=n_nosnap["id"], action="node.create"
        ).one()
        row.after_snapshot_json = None
        nosnap_log_id = row.id
        session.commit()

    blocked_nosnap = owner_client.post(
        f"/api/v1/audit-logs/{nosnap_log_id}/rollback"
    )
    assert blocked_nosnap.status_code == 409
    assert blocked_nosnap.json()["code"] == "ROLLBACK_CONFLICT"
    assert blocked_nosnap.json()["details"]["destructive_delete"] is True
    assert owner_client.get(f"/api/v1/nodes/{n_nosnap['id']}").status_code == 200

    # Explicit force=true deletes it cleanly
    forced_del = owner_client.post(
        f"/api/v1/audit-logs/{nosnap_log_id}/rollback?force=true"
    )
    assert forced_del.status_code == 200
    assert owner_client.get(f"/api/v1/nodes/{n_nosnap['id']}").status_code == 404

    # 4. ABA edit-and-revert history conflict:
    #    summary: A0 -> A1 (log1) -> A2 -> A1; rolling back log1 MUST return 409 because
    #    summary was subsequently modified even though current value matches A1 again!
    n_aba = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "item",
            "title": "ABA Node",
            "summary": "A0",
            "properties": {"creator": "C0"},
            "tag_ratings": [{"name": "音乐", "rating": 7}],
        },
    ).json()
    aba_id = n_aba["id"]
    owner_client.patch(
        f"/api/v1/nodes/{aba_id}",
        json={"summary": "A1", "properties": {"creator": "C1"}, "merge_properties": True},
    )
    owner_client.patch(
        f"/api/v1/nodes/{aba_id}",
        json={"summary": "A2", "properties": {"creator": "C2"}, "merge_properties": True},
    )
    owner_client.patch(
        f"/api/v1/nodes/{aba_id}",
        json={"summary": "A1", "properties": {"creator": "C1"}, "merge_properties": True},
    )
    aba_logs = owner_client.get("/api/v1/audit-logs", params={"entity_id": aba_id}).json()["items"]
    aba_log1 = next(
        lg
        for lg in aba_logs
        if lg["action"] == "node.update"
        and lg["before_snapshot"]["summary"] == "A0"
        and lg["after_snapshot"]["summary"] == "A1"
    )
    aba_conflict = owner_client.post(f"/api/v1/audit-logs/{aba_log1['id']}/rollback")
    assert aba_conflict.status_code == 409
    assert aba_conflict.json()["code"] == "ROLLBACK_CONFLICT"
    aba_fields = {c["field"] for c in aba_conflict.json()["details"]["conflicts"]}
    assert {"summary", "properties.creator"}.issubset(aba_fields)
    # Zero writes occurred
    assert owner_client.get(f"/api/v1/nodes/{aba_id}").json()["summary"] == "A1"

    # 5. node.create ABA edit-and-revert protection (title changed then reverted back to initial title)
    n_caba = owner_client.post(
        "/api/v1/nodes", json={"type_key": "item", "title": "Init Title"}
    ).json()
    owner_client.patch(f"/api/v1/nodes/{n_caba['id']}", json={"title": "Temp Title"})
    owner_client.patch(f"/api/v1/nodes/{n_caba['id']}", json={"title": "Init Title"})
    caba_logs = owner_client.get(
        "/api/v1/audit-logs", params={"entity_id": n_caba["id"]}
    ).json()["items"]
    caba_create = next(lg for lg in caba_logs if lg["action"] == "node.create")
    caba_blocked = owner_client.post(f"/api/v1/audit-logs/{caba_create['id']}/rollback")
    assert caba_blocked.status_code == 409
    assert caba_blocked.json()["details"]["destructive_delete"] is True
    assert owner_client.get(f"/api/v1/nodes/{n_caba['id']}").status_code == 200

    # 6. node.create missing-key vs explicit null property conflict detection
    from deerport.infra.models import Node as NodeModel

    n_null = owner_client.post(
        "/api/v1/nodes", json={"type_key": "item", "title": "Null Prop Node"}
    ).json()
    with container.db.session() as session:
        db_node = session.get(NodeModel, n_null["id"])
        assert db_node is not None
        db_node.properties_json = {"creator": None}
        session.commit()
    null_logs = owner_client.get(
        "/api/v1/audit-logs", params={"entity_id": n_null["id"]}
    ).json()["items"]
    null_create = next(lg for lg in null_logs if lg["action"] == "node.create")
    null_blocked = owner_client.post(f"/api/v1/audit-logs/{null_create['id']}/rollback")
    assert null_blocked.status_code == 409
    null_conflicts = null_blocked.json()["details"]["conflicts"]
    assert any(
        c["field"] == "properties.creator"
        and c["expected_present"] is False
        and c["current_present"] is True
        for c in null_conflicts
    )



