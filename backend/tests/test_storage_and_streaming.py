"""Tests for dual-mode storage, whitelist security, Vault dedup, HTTP Range streaming, and safe deletion."""

from __future__ import annotations

from pathlib import Path

from conftest import issue_scoped_token
from fastapi.testclient import TestClient


def test_library_root_whitelist_blocks_traversal_and_hides_abs_path(
    owner_client: TestClient, tmp_path: Path
):
    media_root = tmp_path / "media_root"
    media_root.mkdir()
    sample = media_root / "track.txt"
    sample.write_bytes(b"0123456789abcdefghijklmnopqrstuvwxyz")

    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP SECRET", encoding="utf-8")

    root_resp = owner_client.post(
        "/api/v1/roots",
        json={"name": "Test Media", "abs_path": str(media_root)},
    )
    assert root_resp.status_code == 201
    root = root_resp.json()
    assert "abs_path" not in root  # Privacy: do not leak host absolute path

    # Path traversal blocked on browse and link
    trav_browse = owner_client.get(
        f"/api/v1/roots/{root['id']}/browse", params={"rel_path": "../"}
    )
    assert trav_browse.status_code == 403
    assert trav_browse.json()["code"] == "PATH_TRAVERSAL_BLOCKED"

    trav_link = owner_client.post(
        "/api/v1/resources/link",
        json={"root_id": root["id"], "rel_path": "../outside_secret.txt"},
    )
    assert trav_link.status_code == 403

    # Valid link works and supports RFC 7233 HTTP Range streaming
    linked = owner_client.post(
        "/api/v1/resources/link",
        json={"root_id": root["id"], "rel_path": "track.txt"},
    )
    assert linked.status_code == 201
    res = linked.json()
    assert res["storage_mode"] == "linked"
    assert res["normalized_rel_path"] == "track.txt"
    assert str(media_root) not in str(res)

    full = owner_client.get(f"/api/v1/resources/{res['id']}/stream")
    assert full.status_code == 200
    assert full.headers["accept-ranges"] == "bytes"
    assert full.content == b"0123456789abcdefghijklmnopqrstuvwxyz"

    partial = owner_client.get(
        f"/api/v1/resources/{res['id']}/stream", headers={"Range": "bytes=0-9"}
    )
    assert partial.status_code == 206
    assert partial.headers["content-range"] == "bytes 0-9/36"
    assert partial.content == b"0123456789"

    suffix = owner_client.get(
        f"/api/v1/resources/{res['id']}/stream", headers={"Range": "bytes=-6"}
    )
    assert suffix.status_code == 206
    assert suffix.content == b"uvwxyz"

    oob = owner_client.get(
        f"/api/v1/resources/{res['id']}/stream", headers={"Range": "bytes=100-200"}
    )
    assert oob.status_code == 416


def test_managed_vault_upload_dedup_and_safe_trash_redline(
    owner_client: TestClient, test_settings
):
    node = owner_client.post(
        "/api/v1/nodes", json={"type_key": "media", "title": "Uploaded Asset"}
    ).json()

    payload = b"DeerPort binary test payload 1234567890"
    u1 = owner_client.post(
        "/api/v1/resources/upload",
        data={"node_id": node["id"], "role": "primary"},
        files={"file": ("demo.bin", payload, "application/octet-stream")},
    )
    assert u1.status_code == 201
    r1 = u1.json()
    assert r1["storage_mode"] == "managed"
    assert r1["deduplicated"] is False

    # Re-upload identical content -> SHA-256 dedup hit
    u2 = owner_client.post(
        "/api/v1/resources/upload",
        files={"file": ("copy.bin", payload, "application/octet-stream")},
    )
    assert u2.status_code == 201
    r2 = u2.json()
    assert r2["deduplicated"] is True
    assert r2["id"] == r1["id"]

    # Non-user API token (even with admin/write:direct) CANNOT physically delete files
    raw_token = issue_scoped_token(
        owner_client, "trusted-agent", ["read:resources", "write:direct", "admin:system"]
    )
    token_client = TestClient(owner_client.app)
    blocked = token_client.post(
        f"/api/v1/resources/{r1['id']}/delete",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={"delete_physical_file": True, "confirmed": True},
    )
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "PHYSICAL_DELETE_FORBIDDEN_FOR_NON_USER"

    # Human without confirmed=true is blocked
    unconfirmed = owner_client.post(
        f"/api/v1/resources/{r1['id']}/delete",
        json={"delete_physical_file": True, "confirmed": False},
    )
    assert unconfirmed.status_code == 422

    # Human with confirmed=true safely moves file to trash/
    deleted = owner_client.post(
        f"/api/v1/resources/{r1['id']}/delete",
        json={"delete_physical_file": True, "confirmed": True},
    )
    assert deleted.status_code == 200
    body = deleted.json()
    assert body["physical_deleted"] is True
    assert body["trash_location"].startswith("trash/")
    trash_files = list(test_settings.resolved_trash_dir().iterdir())
    assert len(trash_files) == 1
    assert trash_files[0].read_bytes() == payload
