"""Tests for hybrid plugin kernel, builtin local_media_kit, event isolation, and Alembic migration."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image


def test_builtin_plugin_config_scan_and_thumbnail_extraction(
    owner_client: TestClient, tmp_path: Path
):
    # Built-in reference plugin is discovered and loaded
    plugins_resp = owner_client.get("/api/v1/plugins")
    assert plugins_resp.status_code == 200
    items = plugins_resp.json()["items"]
    kit = next(p for p in items if p["plugin_id"] == "deerport.builtin.local-media-kit")
    assert kit["status"] == "loaded"
    assert kit["enabled"] is True

    # Invalid config rejected by jsonschema
    bad_cfg = owner_client.patch(
        "/api/v1/plugins/deerport.builtin.local-media-kit",
        json={"config": {"max_files_per_scan": -5}},
    )
    assert bad_cfg.status_code == 422

    # Valid config update succeeds
    good_cfg = owner_client.patch(
        "/api/v1/plugins/deerport.builtin.local-media-kit",
        json={
            "config": {
                "ignore_patterns": ["*.tmp", "Thumbs.db"],
                "auto_extract_thumbnail": True,
                "max_files_per_scan": 50,
            }
        },
    )
    assert good_cfg.status_code == 200
    assert good_cfg.json()["config"]["max_files_per_scan"] == 50

    # Prepare a local root with an image, a markdown file, and an ignored .tmp file
    scan_dir = tmp_path / "scan_root"
    scan_dir.mkdir()
    img_path = scan_dir / "poster.png"
    Image.new("RGB", (640, 480), color=(40, 120, 200)).save(img_path)
    (scan_dir / "notes.md").write_text("# Hello\nLine 2\n", encoding="utf-8")
    (scan_dir / "skip_me.tmp").write_text("ignored", encoding="utf-8")

    root = owner_client.post(
        "/api/v1/roots",
        json={"name": "Scan Root", "abs_path": str(scan_dir)},
    ).json()

    # Trigger importer capability
    run_resp = owner_client.post(
        "/api/v1/plugins/deerport.builtin.local-media-kit/importers/local_dir_scanner/run",
        json={"params": {"root_id": root["id"]}},
    )
    assert run_resp.status_code == 200, run_resp.text
    result = run_resp.json()
    assert result["scanned_count"] == 2  # poster.png + notes.md; skip_me.tmp ignored

    # Verify staged inbox nodes + extracted image metadata & generated thumbnail
    inbox_nodes = owner_client.get(
        "/api/v1/nodes", params={"lifecycle_state": "inbox"}
    ).json()["items"]
    assert len(inbox_nodes) == 2

    poster_node = next(n for n in inbox_nodes if n["title"] == "poster")
    detail = owner_client.get(f"/api/v1/nodes/{poster_node['id']}").json()
    assert len(detail["resources"]) == 1
    res = detail["resources"][0]
    assert res["parsed_metadata"]["width"] == 640
    assert res["parsed_metadata"]["height"] == 480
    assert res["has_thumbnail"] is True

    thumb = owner_client.get(f"/api/v1/resources/{res['id']}/thumbnail")
    assert thumb.status_code == 200
    assert thumb.headers["content-type"].startswith("image/jpeg")

    # Repeated scan on the same directory must NOT create duplicate inbox drafts
    rescan = owner_client.post(
        "/api/v1/plugins/deerport.builtin.local-media-kit/importers/local_dir_scanner/run",
        json={"params": {"root_id": root["id"]}},
    )
    assert rescan.status_code == 200
    assert rescan.json()["scanned_count"] == 0
    assert rescan.json()["skipped_count"] == 2
    inbox_after_rescan = owner_client.get(
        "/api/v1/nodes", params={"lifecycle_state": "inbox"}
    ).json()["items"]
    assert len(inbox_after_rescan) == 2

    # Promote one draft to active and add a 3rd file -> only the new file is imported
    owner_client.patch(
        f"/api/v1/nodes/{poster_node['id']}", json={"lifecycle_state": "active"}
    )
    (scan_dir / "chapter2.md").write_text("# Chapter 2\n", encoding="utf-8")
    rescan2 = owner_client.post(
        "/api/v1/plugins/deerport.builtin.local-media-kit/importers/local_dir_scanner/run",
        json={"params": {"root_id": root["id"]}},
    )
    assert rescan2.status_code == 200
    assert rescan2.json()["scanned_count"] == 1
    assert rescan2.json()["skipped_count"] == 2


def test_plugin_sdk_cannot_mutate_active_node_or_foreign_draft(
    owner_client: TestClient, tmp_path: Path
):
    from deerport.domain.errors import ForbiddenError
    from deerport.plugins.sdk import PluginContext

    container = owner_client.app.state.container
    scan_dir = tmp_path / "perm_root"
    scan_dir.mkdir()
    (scan_dir / "file.txt").write_text("hello", encoding="utf-8")

    root = owner_client.post(
        "/api/v1/roots", json={"name": "Perm Root", "abs_path": str(scan_dir)}
    ).json()
    active_node = owner_client.post(
        "/api/v1/nodes", json={"type_key": "item", "title": "User Active Node"}
    ).json()
    user_inbox = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "User Inbox Draft", "lifecycle_state": "inbox"},
    ).json()
    uploaded = owner_client.post(
        "/api/v1/resources/upload",
        data={"node_id": active_node["id"]},
        files={"file": ("a.txt", b"payload", "text/plain")},
    ).json()

    def _make_ctx(plugin_id: str) -> PluginContext:
        return PluginContext(
            plugin_id=plugin_id,
            permissions={"fs:read_library_roots", "proposals:create"},
            db=container.db,
            node_service=container.node_service,
            storage_service=container.storage_service,
            proposal_service=container.proposal_service,
            register_capability=lambda *_: None,
            register_hook=lambda *_: None,
            emit_event=container.event_bus.publish_and_wait,
        )

    plugin_a = _make_ctx("test.plugin.alpha")
    plugin_b = _make_ctx("test.plugin.beta")

    # Cannot attach resource to active node
    with pytest.raises(ForbiddenError):
        plugin_a.attach_resource_to_own_inbox_draft(
            node_id=active_node["id"], resource_id=uploaded["id"]
        )

    # Cannot attach resource to a user-created inbox draft
    with pytest.raises(ForbiddenError):
        plugin_a.attach_resource_to_own_inbox_draft(
            node_id=user_inbox["id"], resource_id=uploaded["id"]
        )

    # Cannot link local file directly onto active node
    with pytest.raises(ForbiddenError):
        plugin_a.link_local_file(
            root_id=root["id"], rel_path="file.txt", node_id=active_node["id"]
        )

    # Plugin A's own inbox draft cannot be mutated by Plugin B
    draft_a = plugin_a.create_inbox_node(type_key="media", title="Plugin A Draft")
    with pytest.raises(ForbiddenError):
        plugin_b.attach_resource_to_own_inbox_draft(
            node_id=draft_a["id"], resource_id=uploaded["id"]
        )

    # Plugin A CAN attach to its own inbox draft
    attached = plugin_a.attach_resource_to_own_inbox_draft(
        node_id=draft_a["id"], resource_id=uploaded["id"]
    )
    assert attached["id"] == uploaded["id"]

    # Atomic helper rolls back BOTH flushed Resource AND Node when attachment fails mid-transaction
    from deerport.infra.models import AuditLog, Node, NodeResource, Resource

    (scan_dir / "atomic_real.txt").write_text("atomic real payload", encoding="utf-8")
    real_attach = container.storage_service._attach_resource_internal
    fail_state = {"boom": True}

    def fail_after_flush(session, node_id, resource_id, *, role="primary"):
        if fail_state["boom"]:
            fail_state["boom"] = False
            raise RuntimeError("Simulated attach failure after Resource and Node flush")
        return real_attach(session, node_id, resource_id, role=role)

    container.storage_service._attach_resource_internal = fail_after_flush
    try:
        with pytest.raises(RuntimeError, match="Simulated attach failure"):
            plugin_a.create_inbox_draft_for_linked_file(
                root_id=root["id"],
                rel_path="atomic_real.txt",
                type_key="media",
                title="Atomic Real Draft",
            )
    finally:
        container.storage_service._attach_resource_internal = real_attach

    # Inspect fresh DB session: zero residual Resource, Node, NodeResource, or AuditLog rows
    with container.db.session() as fresh:
        assert fresh.query(Resource).filter_by(normalized_rel_path="atomic_real.txt").first() is None
        assert fresh.query(Node).filter_by(title="Atomic Real Draft").first() is None
        assert (
            fresh.query(AuditLog)
            .filter_by(actor_id="test.plugin.alpha", action="node.create")
            .count()
            == 1  # Only draft_a created earlier
        )

    # Retry now succeeds cleanly with exactly 1 draft and 1 linked resource
    draft_ok, res_ok = plugin_a.create_inbox_draft_for_linked_file(
        root_id=root["id"],
        rel_path="atomic_real.txt",
        type_key="media",
        title="Atomic Real Draft",
    )
    with container.db.session() as fresh:
        assert fresh.query(Resource).filter_by(id=res_ok["id"]).count() == 1
        assert fresh.query(Node).filter_by(id=draft_ok["id"]).count() == 1
        assert (
            fresh.query(NodeResource)
            .filter_by(node_id=draft_ok["id"], resource_id=res_ok["id"])
            .count()
            == 1
        )





@pytest.mark.asyncio
async def test_event_bus_isolates_faulty_plugin_handler(owner_client: TestClient):
    bus = owner_client.app.state.container.event_bus
    called: list[str] = []

    def broken_hook(_payload):
        raise RuntimeError("Simulated plugin crash")

    def healthy_hook(payload):
        called.append(payload["marker"])

    bus.subscribe("test.ping", broken_hook, plugin_id="faulty.plugin", priority=10)
    bus.subscribe("test.ping", healthy_hook, plugin_id="healthy.plugin", priority=20)

    outcomes = await bus.publish_and_wait("test.ping", {"marker": "ok"})
    assert called == ["ok"]
    assert outcomes[0]["status"] == "error"
    assert outcomes[1]["status"] == "ok"
    assert any(dl["plugin_id"] == "faulty.plugin" for dl in bus.dead_letters)


def test_alembic_upgrade_head_from_empty_db(tmp_path: Path):
    backend_dir = Path(__file__).resolve().parents[1]
    data_dir = tmp_path / "alembic_data"
    env = os.environ.copy()
    env["DEERPORT_DATA_DIR"] = str(data_dir)

    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"

    db_file = data_dir / "deerport.db"
    assert db_file.exists()
    conn = sqlite3.connect(db_file)
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {"nodes", "node_type_schemas", "node_links", "resources", "proposals", "audit_logs", "nodes_fts"}.issubset(
            tables
        )
    finally:
        conn.close()
