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
