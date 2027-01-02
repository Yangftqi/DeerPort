"""Phase 2.1a tests: 0003 native migration, dual visuals SSOT, host-open exe guard, external_id URL, and new MCP tools."""

from __future__ import annotations

import io
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from conftest import issue_scoped_token
from fastapi.testclient import TestClient
from PIL import Image

from deerport.config import Settings
from deerport.infra.db import Database
from deerport.services import storage_service as storage_mod
from deerport.services.node_service import NodeService


def _png_bytes(color: tuple[int, int, int] = (80, 120, 220), size: tuple[int, int] = (64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="PNG")
    return buf.getvalue()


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


def test_alembic_0003_preserves_phase1_data_fks_and_fts5(tmp_path: Path):
    backend_dir = Path(__file__).resolve().parents[1]
    data_dir = tmp_path / "mig_data"
    env = os.environ.copy()
    env["DEERPORT_DATA_DIR"] = str(data_dir)
    env["PYTHONPATH"] = str(backend_dir / "src")

    # 1. Migrate to Phase 1 head (0002)
    r_0002 = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "0002_node_tag_rating"],
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_0002.returncode == 0, f"alembic 0002 failed:\n{r_0002.stdout}\n{r_0002.stderr}"

    # 2. Seed Phase 1 rows directly via sqlite3 (nodes, resource, cover, node_resource, tag+rating, link, FTS5)
    db_path = data_dir / "deerport.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS nodes_fts USING fts5(
            node_id UNINDEXED, title, summary, markdown_body, properties_text, tokenize='unicode61'
        );
        """
    )
    now = "2026-12-31T00:00:00+00:00"
    conn.execute(
        "INSERT INTO node_type_schemas(type_key, display_name, icon, fields_schema_json, is_builtin, updated_at_utc) "
        "VALUES ('item', 'Item', 'box', '{}', 1, ?)",
        (now,),
    )
    conn.execute(
        "INSERT INTO resources(id, storage_mode, normalized_rel_path, display_name, sha256, mime_type, size_bytes, availability, parsed_metadata_json, created_at_utc) "
        "VALUES ('res_cov_1', 'managed', 'vault/aa/bb/abc', 'cover.png', 'abc123', 'image/png', 100, 'available', '{}', ?)",
        (now,),
    )
    conn.execute(
        "INSERT INTO nodes(id, type_key, title, summary, markdown_body, properties_json, lifecycle_state, cover_resource_id, created_at_utc, updated_at_utc) "
        "VALUES ('n1', 'item', 'RimWorld', 'Colony sim', 'Body 1', '{}', 'active', 'res_cov_1', ?, ?)",
        (now, now),
    )
    conn.execute(
        "INSERT INTO nodes(id, type_key, title, summary, markdown_body, properties_json, lifecycle_state, cover_resource_id, created_at_utc, updated_at_utc) "
        "VALUES ('n2', 'item', 'Stellaris', 'Space 4X', 'Body 2', '{}', 'active', NULL, ?, ?)",
        (now, now),
    )
    conn.execute(
        "INSERT INTO node_resources(node_id, resource_id, role, sort_order) VALUES ('n1', 'res_cov_1', 'cover', 0)"
    )
    conn.execute("INSERT INTO tags(id, name, slug) VALUES ('t1', 'SciFi', 'scifi')")
    conn.execute("INSERT INTO node_tags(node_id, tag_id, rating) VALUES ('n1', 't1', 9)")
    conn.execute(
        "INSERT INTO node_links(id, source_node_id, target_node_id, relation_type, metadata_json, origin, created_at_utc) "
        "VALUES ('l1', 'n1', 'n2', 'related', '{}', 'manual', ?)",
        (now,),
    )
    conn.execute(
        "INSERT INTO nodes_fts(node_id, title, summary, markdown_body, properties_text) VALUES ('n1', 'RimWorld', 'Colony sim', 'Body 1', '')"
    )
    conn.commit()
    conn.close()

    # 3. Upgrade to head (0003_node_visual_assets)
    r_head = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_head.returncode == 0, f"alembic head failed:\n{r_head.stdout}\n{r_head.stderr}"

    # 4. Verify FK integrity, existing rows, new columns, and post-upgrade FTS5 CRUD
    conn = sqlite3.connect(str(db_path))
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    cols = {r[1] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
    assert {"cover_resource_id", "cover_portrait_resource_id", "icon_resource_id"}.issubset(cols)
    assert conn.execute("SELECT cover_resource_id FROM nodes WHERE id='n1'").fetchone()[0] == "res_cov_1"
    assert conn.execute("SELECT rating FROM node_tags WHERE node_id='n1' AND tag_id='t1'").fetchone()[0] == 9
    assert conn.execute("SELECT count(*) FROM node_links WHERE id='l1'").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM node_resources WHERE node_id='n1'").fetchone()[0] == 1
    conn.close()

    # 5. Exercise NodeService create/update/delete + FTS5 sync on upgraded DB
    db = Database(Settings(data_dir=data_dir))
    ns = NodeService()
    try:
        with db.session() as session:
            created = ns.create_node(session, type_key="item", title="Factorio", summary="Automation factory")
            assert any(i["id"] == created["id"] for i in ns.list_nodes(session, q="Factorio")["items"])
            ns.update_node(session, created["id"], summary="Mega factory belts")
            assert any(i["id"] == created["id"] for i in ns.list_nodes(session, q="Mega")["items"])
            ns.delete_node(session, created["id"])
            assert ns.list_nodes(session, q="Factorio")["total"] == 0
    finally:
        db.dispose()


def test_dual_visual_assets_ssot_detach_and_rollback(owner_client: TestClient):
    node = owner_client.post("/api/v1/nodes", json={"type_key": "item", "title": "Hades"}).json()
    node_id = node["id"]

    # Upload 2 images + 1 text file attached to node
    img1 = owner_client.post(
        "/api/v1/resources/upload",
        data={"node_id": node_id, "role": "attachment"},
        files={"file": ("art.png", _png_bytes((200, 50, 50)), "image/png")},
    ).json()
    img2 = owner_client.post(
        "/api/v1/resources/upload",
        data={"node_id": node_id, "role": "gallery"},
        files={"file": ("portrait.png", _png_bytes((50, 200, 50)), "image/png")},
    ).json()
    txt = owner_client.post(
        "/api/v1/resources/upload",
        data={"node_id": node_id, "role": "attachment"},
        files={"file": ("notes.txt", b"not an image", "text/plain")},
    ).json()

    # Non-image resource must be rejected for any visual slot
    bad = owner_client.put(
        f"/api/v1/nodes/{node_id}/visuals",
        json={"icon_resource_id": txt["id"]},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "INVALID_VISUAL_RESOURCE"

    # Assign existing `attachment` img1 to BOTH cover_resource_id and icon_resource_id, and img2 to portrait
    vis = owner_client.put(
        f"/api/v1/nodes/{node_id}/visuals",
        json={
            "cover_resource_id": img1["id"],
            "cover_portrait_resource_id": img2["id"],
            "icon_resource_id": img1["id"],
        },
    )
    assert vis.status_code == 200, vis.text
    detail = vis.json()
    assert detail["cover_resource_id"] == img1["id"]
    assert detail["cover_portrait_resource_id"] == img2["id"]
    assert detail["icon_resource_id"] == img1["id"]
    # Existing attachment role must be preserved
    roles_by_id = {r["id"]: r["role"] for r in detail["resources"]}
    assert roles_by_id[img1["id"]] == "attachment"
    assert roles_by_id[img2["id"]] == "gallery"

    # Clear portrait cover -> resource stays attached
    cleared = owner_client.put(
        f"/api/v1/nodes/{node_id}/visuals",
        json={"clear_cover_portrait": True},
    )
    assert cleared.status_code == 200
    assert cleared.json()["cover_portrait_resource_id"] is None
    assert any(r["id"] == img2["id"] for r in cleared.json()["resources"])

    # Rollback the clear audit log -> portrait cover restored!
    logs = owner_client.get(f"/api/v1/audit-logs?entity_id={node_id}").json()["items"]
    latest_update_log = next(entry for entry in logs if entry["action"] == "node.update")
    rb = owner_client.post(f"/api/v1/audit-logs/{latest_update_log['id']}/rollback")
    assert rb.status_code == 200, rb.text
    assert owner_client.get(f"/api/v1/nodes/{node_id}").json()["cover_portrait_resource_id"] == img2["id"]

    # Detach img1 -> clears BOTH cover_resource_id and icon_resource_id pointing to it
    det = owner_client.delete(f"/api/v1/resources/{img1['id']}/nodes/{node_id}")
    assert det.status_code == 204
    after_detach = owner_client.get(f"/api/v1/nodes/{node_id}").json()
    assert after_detach["cover_resource_id"] is None
    assert after_detach["icon_resource_id"] is None
    assert after_detach["cover_portrait_resource_id"] == img2["id"]


def test_external_id_url_validation_and_managed_exe_host_open_guard(
    owner_client: TestClient, tmp_path: Path, monkeypatch
):
    # /api/v1/auth/status reports host_open_available on loopback
    status = owner_client.get("/api/v1/auth/status").json()
    assert status["host_open_available"] is True

    # Valid https external_ref accepted
    ok = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "item",
            "title": "RimWorld",
            "properties": {
                "category": "game",
                "external_ref": {
                    "platform": "steam",
                    "id": "294100",
                    "url": "https://store.steampowered.com/app/294100/",
                },
            },
        },
    )
    assert ok.status_code == 201, ok.text

    # Dangerous, non-http(s), or malformed URLs in external_ref.url must return 422
    for bad_url in (
        "javascript:alert(1)",
        "steam://rungameid/294100",
        "file:///C:/Windows/System32/calc.exe",
        "data:text/html,<script>alert(1)</script>",
        "https://[::1",
        "https://",
    ):
        resp = owner_client.post(
            "/api/v1/nodes",
            json={
                "type_key": "item",
                "title": "Bad URL Test",
                "properties": {
                    "external_ref": {"platform": "steam", "id": "294100", "url": bad_url}
                },
            },
        )
        assert resp.status_code == 422, f"Expected 422 for {bad_url}, got {resp.status_code}"

    # Host-open guard: managed uploaded executable forbidden for direct open, reveal allowed
    opened_calls: list[tuple[Path, bool]] = []
    monkeypatch.setattr(
        storage_mod,
        "open_path_on_host",
        lambda path, reveal_in_folder=False: opened_calls.append((path, reveal_in_folder)),
    )

    up_exe = owner_client.post(
        "/api/v1/resources/upload",
        data={"node_id": ok.json()["id"], "role": "attachment"},
        files={"file": ("payload.exe", b"MZ-fake-binary", "application/octet-stream")},
    ).json()

    blocked = owner_client.post(
        f"/api/v1/resources/{up_exe['id']}/host-open",
        json={"reveal_in_folder": False},
    )
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "EXECUTABLE_MANAGED_OPEN_FORBIDDEN"
    assert opened_calls == []

    reveal_ok = owner_client.post(
        f"/api/v1/resources/{up_exe['id']}/host-open",
        json={"reveal_in_folder": True},
    )
    assert reveal_ok.status_code == 200
    assert len(opened_calls) == 1 and opened_calls[0][1] is True

    # Linked local executable inside whitelisted LibraryRoot IS allowed on loopback
    lib_dir = tmp_path / "games_root"
    lib_dir.mkdir()
    game_exe = lib_dir / "game.exe"
    game_exe.write_bytes(b"MZ-trusted-local-game")
    root = owner_client.post(
        "/api/v1/roots", json={"name": "Games", "abs_path": str(lib_dir)}
    ).json()
    linked = owner_client.post(
        "/api/v1/resources/link",
        json={"root_id": root["id"], "rel_path": "game.exe", "node_id": ok.json()["id"]},
    ).json()
    launch_ok = owner_client.post(
        f"/api/v1/resources/{linked['id']}/host-open",
        json={"reveal_in_folder": False},
    )
    assert launch_ok.status_code == 200
    assert len(opened_calls) == 2 and opened_calls[1][0].resolve() == game_exe.resolve()


def test_mcp_extended_library_and_visual_tools_respect_boundaries(
    owner_client: TestClient, tmp_path: Path
):
    lib_dir = tmp_path / "steam_lib"
    lib_dir.mkdir()
    (lib_dir / "header.png").write_bytes(_png_bytes((20, 90, 180), (160, 90)))
    (lib_dir / "icon.png").write_bytes(_png_bytes((180, 90, 20), (32, 32)))
    (lib_dir / "launch.exe").write_bytes(b"MZ-demo")

    root = owner_client.post(
        "/api/v1/roots", json={"name": "SteamLib", "abs_path": str(lib_dir)}
    ).json()
    active_node = owner_client.post(
        "/api/v1/nodes", json={"type_key": "item", "title": "Active Game"}
    ).json()
    inbox_node = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "Inbox Game", "lifecycle_state": "inbox"},
    ).json()

    mcp_token = issue_scoped_token(
        owner_client,
        "mcp-phase2",
        ["read:nodes", "read:resources", "write:proposals"],
    )
    mcp_client = TestClient(owner_client.app)

    # Confirm 4 new tools exist and NO host_open / delete tools exist
    tools_resp = _mcp_rpc(mcp_client, mcp_token, "tools/list", {}).json()["result"]["tools"]
    tool_names = {t["name"] for t in tools_resp}
    assert {
        "list_library_roots",
        "browse_library_root",
        "link_local_file",
        "set_node_visuals",
    }.issubset(tool_names)
    assert not any("delete" in n or "host_open" in n for n in tool_names)

    # list_library_roots must NOT leak abs_path
    roots_res = _mcp_rpc(
        mcp_client, mcp_token, "tools/call", {"name": "list_library_roots", "arguments": {}}, 2
    ).json()["result"]
    assert not roots_res.get("isError")
    listed_roots = roots_res["structuredContent"]["items"]
    assert len(listed_roots) == 1
    assert "abs_path" not in listed_roots[0]

    # browse_library_root lists files and rejects traversal
    browse_ok = _mcp_rpc(
        mcp_client,
        mcp_token,
        "tools/call",
        {
            "name": "browse_library_root",
            "arguments": {"root_id": root["id"], "rel_path": "", "limit": 2, "offset": 0},
        },
        3,
    ).json()["result"]
    assert not browse_ok.get("isError")
    page1 = browse_ok["structuredContent"]
    assert page1["total_entries"] == 3
    assert page1["truncated"] is True
    assert page1["next_offset"] == 2
    browse_p2 = _mcp_rpc(
        mcp_client,
        mcp_token,
        "tools/call",
        {
            "name": "browse_library_root",
            "arguments": {"root_id": root["id"], "rel_path": "", "limit": 2, "offset": 2},
        },
        31,
    ).json()["result"]["structuredContent"]
    assert browse_p2["truncated"] is False
    assert browse_p2["next_offset"] is None
    assert {e["name"] for e in page1["entries"] + browse_p2["entries"]} == {
        "header.png",
        "icon.png",
        "launch.exe",
    }

    browse_escape = _mcp_rpc(
        mcp_client,
        mcp_token,
        "tools/call",
        {"name": "browse_library_root", "arguments": {"root_id": root["id"], "rel_path": "../"}},
        4,
    ).json()["result"]
    assert browse_escape.get("isError") is True

    # link_local_file + set_node_visuals on INBOX draft apply directly
    link_inbox = _mcp_rpc(
        mcp_client,
        mcp_token,
        "tools/call",
        {
            "name": "link_local_file",
            "arguments": {
                "root_id": root["id"],
                "rel_path": "header.png",
                "node_id": inbox_node["id"],
                "role": "cover_landscape",
            },
        },
        5,
    ).json()["result"]
    assert not link_inbox.get("isError")
    assert link_inbox["structuredContent"]["mode"] == "inbox_draft"
    header_res_id = link_inbox["structuredContent"]["resource"]["id"]

    vis_inbox = _mcp_rpc(
        mcp_client,
        mcp_token,
        "tools/call",
        {
            "name": "set_node_visuals",
            "arguments": {
                "node_id": inbox_node["id"],
                "cover_resource_id": header_res_id,
            },
        },
        6,
    ).json()["result"]
    assert not vis_inbox.get("isError")
    assert vis_inbox["structuredContent"]["mode"] == "inbox_draft"
    assert vis_inbox["structuredContent"]["node"]["cover_resource_id"] == header_res_id

    # link_local_file + set_node_visuals on ACTIVE node stage Proposals for human review
    link_active = _mcp_rpc(
        mcp_client,
        mcp_token,
        "tools/call",
        {
            "name": "link_local_file",
            "arguments": {
                "root_id": root["id"],
                "rel_path": "launch.exe",
                "node_id": active_node["id"],
                "role": "primary",
                "rationale": "Attach game executable",
            },
        },
        7,
    ).json()["result"]
    assert not link_active.get("isError")
    assert link_active["structuredContent"]["mode"] == "proposal_staged"
    attach_prop_id = link_active["structuredContent"]["proposal"]["id"]
    assert owner_client.get(f"/api/v1/nodes/{active_node['id']}").json()["resource_count"] == 0

    # Owner approves attach_resource proposal -> file attached
    app1 = owner_client.post(f"/api/v1/proposals/{attach_prop_id}/approve")
    assert app1.status_code == 200, app1.text
    assert owner_client.get(f"/api/v1/nodes/{active_node['id']}").json()["resource_count"] == 1

    # Stage visual update proposal on active node and approve
    vis_active = _mcp_rpc(
        mcp_client,
        mcp_token,
        "tools/call",
        {
            "name": "set_node_visuals",
            "arguments": {
                "node_id": active_node["id"],
                "cover_resource_id": header_res_id,
                "rationale": "Set Steam header cover",
            },
        },
        8,
    ).json()["result"]
    assert not vis_active.get("isError")
    assert vis_active["structuredContent"]["mode"] == "proposal_staged"
    vis_prop_id = vis_active["structuredContent"]["proposal"]["id"]

    app2 = owner_client.post(f"/api/v1/proposals/{vis_prop_id}/approve")
    assert app2.status_code == 200, app2.text
    active_after = owner_client.get(f"/api/v1/nodes/{active_node['id']}").json()
    assert active_after["cover_resource_id"] == header_res_id

    # Proposal-only token attempting direct_write=True must be denied (INSUFFICIENT_SCOPE)
    denied_link = _mcp_rpc(
        mcp_client,
        mcp_token,
        "tools/call",
        {
            "name": "link_local_file",
            "arguments": {
                "root_id": root["id"],
                "rel_path": "icon.png",
                "node_id": active_node["id"],
                "direct_write": True,
            },
        },
        9,
    ).json()["result"]
    assert denied_link.get("isError") is True

    denied_vis = _mcp_rpc(
        mcp_client,
        mcp_token,
        "tools/call",
        {
            "name": "set_node_visuals",
            "arguments": {
                "node_id": active_node["id"],
                "clear_cover": True,
                "direct_write": True,
            },
        },
        10,
    ).json()["result"]
    assert denied_vis.get("isError") is True

    # Explicitly authorized write:direct token can perform direct_write with AuditLog
    direct_token = issue_scoped_token(
        owner_client,
        "mcp-direct-phase2",
        ["read:nodes", "read:resources", "write:direct"],
    )
    direct_link = _mcp_rpc(
        mcp_client,
        direct_token,
        "tools/call",
        {
            "name": "link_local_file",
            "arguments": {
                "root_id": root["id"],
                "rel_path": "icon.png",
                "node_id": active_node["id"],
                "role": "icon",
                "direct_write": True,
            },
        },
        11,
    ).json()["result"]
    assert not direct_link.get("isError")
    assert direct_link["structuredContent"]["mode"] == "direct_write"
    icon_res_id = direct_link["structuredContent"]["resource"]["id"]

    direct_vis = _mcp_rpc(
        mcp_client,
        direct_token,
        "tools/call",
        {
            "name": "set_node_visuals",
            "arguments": {
                "node_id": active_node["id"],
                "icon_resource_id": icon_res_id,
                "direct_write": True,
            },
        },
        12,
    ).json()["result"]
    assert not direct_vis.get("isError")
    assert direct_vis["structuredContent"]["mode"] == "direct_write"
    assert direct_vis["structuredContent"]["node"]["icon_resource_id"] == icon_res_id
