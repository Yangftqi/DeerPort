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


def test_vault_cross_extension_physical_dedup_and_standalone_upload_inbox(
    owner_client: TestClient, test_settings
):
    same_bytes = b"# Shared Markdown & Text Content\nLine 2\n"

    # Standalone upload #1 (.txt, no node_id) -> enters Inbox automatically
    u1 = owner_client.post(
        "/api/v1/resources/upload",
        files={"file": ("readme.txt", same_bytes, "text/plain")},
    )
    assert u1.status_code == 201, u1.text
    r1 = u1.json()
    assert r1["deduplicated"] is False
    assert r1.get("inbox_node_id") is not None

    # Standalone upload #2 (identical bytes, DIFFERENT extension .md) -> single physical blob & no duplicate Inbox draft
    u2 = owner_client.post(
        "/api/v1/resources/upload",
        files={"file": ("readme.md", same_bytes, "text/markdown")},
    )
    assert u2.status_code == 201, u2.text
    r2 = u2.json()
    assert r2["deduplicated"] is True
    assert r2["id"] == r1["id"]

    # Verify strictly ONE physical file exists in Vault directory
    vault_files = [
        p for p in test_settings.resolved_vault_dir().rglob("*") if p.is_file()
    ]
    assert len(vault_files) == 1

    # Verify strictly ONE Inbox draft was created for the standalone upload
    inbox_items = owner_client.get(
        "/api/v1/nodes", params={"lifecycle_state": "inbox"}
    ).json()["items"]
    assert len(inbox_items) == 1
    assert inbox_items[0]["id"] == r1["inbox_node_id"]

    # Streaming still returns exact bytes
    stream = owner_client.get(f"/api/v1/resources/{r1['id']}/stream")
    assert stream.status_code == 200
    assert stream.content == same_bytes

    # Uploading a brand-new file WITH node_id attaches to that node and does NOT create an Inbox draft
    target = owner_client.post(
        "/api/v1/nodes", json={"type_key": "note", "title": "Existing Note"}
    ).json()
    u3 = owner_client.post(
        "/api/v1/resources/upload",
        data={"node_id": target["id"], "role": "attachment"},
        files={"file": ("attach.txt", b"Attachment specific content", "text/plain")},
    )
    assert u3.status_code == 201
    assert not u3.json().get("inbox_node_id")
    inbox_after = owner_client.get(
        "/api/v1/nodes", params={"lifecycle_state": "inbox"}
    ).json()["items"]
    assert len(inbox_after) == 1


def test_standalone_upload_survives_faulty_hook_and_rolls_back_atomically(
    owner_client: TestClient, monkeypatch
):
    container = owner_client.app.state.container

    # 1. Even if a plugin hook crashes on resource.created, standalone upload STILL atomically enters Inbox
    def crashing_hook(_payload):
        raise RuntimeError("Metadata extractor boom")

    container.event_bus.subscribe(
        "resource.created", crashing_hook, plugin_id="broken.hook", priority=1
    )
    r_ok = owner_client.post(
        "/api/v1/resources/upload",
        files={"file": ("survive.txt", b"survive faulty hook", "text/plain")},
    )
    assert r_ok.status_code == 201, r_ok.text
    assert r_ok.json().get("inbox_node_id") is not None
    inbox = owner_client.get(
        "/api/v1/nodes", params={"lifecycle_state": "inbox"}
    ).json()["items"]
    assert any(n["id"] == r_ok.json()["inbox_node_id"] for n in inbox)
    assert any(dl["plugin_id"] == "broken.hook" for dl in container.event_bus.dead_letters)
    container.event_bus.unsubscribe_plugin("broken.hook")

    # 2. If attaching the resource fails mid-transaction, NO orphan draft or resource is left behind,
    #    and retrying succeeds cleanly with exactly one new Inbox draft
    real_attach = container.storage_service._attach_resource_internal
    call_state = {"fail_once": True}

    def flaky_attach(session, node_id, resource_id, *, role="primary"):
        if call_state["fail_once"]:
            call_state["fail_once"] = False
            raise RuntimeError("Simulated DB attach failure")
        return real_attach(session, node_id, resource_id, role=role)

    monkeypatch.setattr(container.storage_service, "_attach_resource_internal", flaky_attach)

    inbox_before = owner_client.get(
        "/api/v1/nodes", params={"lifecycle_state": "inbox"}
    ).json()["total"]
    res_before = len(owner_client.get("/api/v1/resources").json()["items"])

    safe_tc = TestClient(owner_client.app, raise_server_exceptions=False)
    safe_tc.cookies.update(owner_client.cookies)
    failed = safe_tc.post(
        "/api/v1/resources/upload",
        files={"file": ("retry.txt", b"retry atomic bytes", "text/plain")},
    )
    assert failed.status_code == 500

    assert (
        owner_client.get("/api/v1/nodes", params={"lifecycle_state": "inbox"}).json()["total"]
        == inbox_before
    )
    assert len(owner_client.get("/api/v1/resources").json()["items"]) == res_before

    # Retry now succeeds cleanly
    retried = owner_client.post(
        "/api/v1/resources/upload",
        files={"file": ("retry.txt", b"retry atomic bytes", "text/plain")},
    )
    assert retried.status_code == 201
    assert retried.json().get("inbox_node_id") is not None
    assert (
        owner_client.get("/api/v1/nodes", params={"lifecycle_state": "inbox"}).json()["total"]
        == inbox_before + 1
    )


def test_host_open_managed_cas_uses_extension_copy_and_preserves_linked(
    owner_client: TestClient, test_settings, tmp_path: Path, monkeypatch
):
    opened_calls: list[tuple[Path, bool]] = []

    def fake_open(path: Path, *, reveal_in_folder: bool = False):
        opened_calls.append((path, reveal_in_folder))

    monkeypatch.setattr(
        "deerport.services.storage_service.open_path_on_host", fake_open
    )

    # 1. Managed extensionless CAS file (.pdf)
    uploaded = owner_client.post(
        "/api/v1/resources/upload",
        files={"file": ("manual.pdf", b"%PDF-1.4 fake content", "application/pdf")},
    ).json()

    r_open = owner_client.post(
        f"/api/v1/resources/{uploaded['id']}/host-open",
        json={"reveal_in_folder": False},
    )
    assert r_open.status_code == 200
    opened_path, reveal_flag = opened_calls[-1]
    assert reveal_flag is False
    assert opened_path.suffix == ".pdf"
    assert opened_path.is_relative_to(test_settings.resolved_host_open_cache_dir())
    assert opened_path.read_bytes() == b"%PDF-1.4 fake content"

    # 2. reveal_in_folder=True on managed file opens actual Vault CAS path directly
    r_reveal = owner_client.post(
        f"/api/v1/resources/{uploaded['id']}/host-open",
        json={"reveal_in_folder": True},
    )
    assert r_reveal.status_code == 200
    reveal_path, reveal_flag2 = opened_calls[-1]
    assert reveal_flag2 is True
    assert reveal_path.is_relative_to(test_settings.resolved_vault_dir())

    # 3. Linked file opens original in-place path directly
    media_root = tmp_path / "open_root"
    media_root.mkdir()
    doc = media_root / "guide.txt"
    doc.write_text("guide", encoding="utf-8")
    root = owner_client.post(
        "/api/v1/roots", json={"name": "Open Root", "abs_path": str(media_root)}
    ).json()
    linked = owner_client.post(
        "/api/v1/resources/link",
        json={"root_id": root["id"], "rel_path": "guide.txt"},
    ).json()

    r_linked = owner_client.post(
        f"/api/v1/resources/{linked['id']}/host-open",
        json={"reveal_in_folder": False},
    )
    assert r_linked.status_code == 200
    linked_path, _ = opened_calls[-1]
    assert linked_path == doc.resolve()

    # 4. Cache pruning NEVER touches foreign/non-DeerPort files in host_open_cache_dir,
    #    while properly pruning expired DeerPort-owned dp_preview_* copies
    import hashlib
    import os
    import time

    cache_root = test_settings.resolved_host_open_cache_dir()
    foreign_file = cache_root / "user_important.txt"
    foreign_file.write_text("do not delete me", encoding="utf-8")
    foreign_same_prefix = cache_root / "dp_preview_foreign_in_root.pdf"
    foreign_same_prefix.write_text("keep root file even with same prefix", encoding="utf-8")
    old_mtime = time.time() - 48 * 3600
    os.utime(foreign_file, (old_mtime, old_mtime))
    os.utime(foreign_same_prefix, (old_mtime, old_mtime))

    owned_subdir = cache_root / ".deerport_host_open_v1"
    owned_subdir.mkdir(parents=True, exist_ok=True)
    stale_preview = owned_subdir / "dp_preview_000000000000_stale.pdf"
    stale_preview.write_bytes(b"old preview")
    os.utime(stale_preview, (old_mtime, old_mtime))
    foreign_inside_subdir = owned_subdir / "notes.txt"
    foreign_inside_subdir.write_text("foreign inside subdir", encoding="utf-8")
    os.utime(foreign_inside_subdir, (old_mtime, old_mtime))

    # Re-opening same resource reuses existing read-only copy without rewriting (Windows lock safe)
    from deerport.domain.errors import SecurityBoundaryError
    from deerport.infra import filesystem as fs_mod

    write_calls = {"count": 0}
    real_write = fs_mod._write_readonly_preview_exclusive

    def counting_write(*args, **kwargs):
        write_calls["count"] += 1
        return real_write(*args, **kwargs)

    monkeypatch.setattr(fs_mod, "_write_readonly_preview_exclusive", counting_write)
    assert (
        owner_client.post(
            f"/api/v1/resources/{uploaded['id']}/host-open",
            json={"reveal_in_folder": False},
        ).status_code
        == 200
    )
    assert write_calls["count"] == 0  # Reused intact existing read-only copy
    assert fs_mod._is_readonly_file(opened_path) is True
    assert foreign_file.exists() and foreign_file.read_text(encoding="utf-8") == "do not delete me"
    assert (
        foreign_same_prefix.exists()
        and foreign_same_prefix.read_text(encoding="utf-8") == "keep root file even with same prefix"
    )
    assert (
        foreign_inside_subdir.exists()
        and foreign_inside_subdir.read_text(encoding="utf-8") == "foreign inside subdir"
    )
    assert not stale_preview.exists()

    # Old source file (>48h mtime) gets fresh preview mtime and max_cache_entries strictly enforced
    small_cache = tmp_path / "small_cache"
    old_src1 = tmp_path / "old_src1"
    old_src2 = tmp_path / "old_src2"
    old_src3 = tmp_path / "old_src3"
    for p, content in ((old_src1, b"111"), (old_src2, b"222"), (old_src3, b"333")):
        p.write_bytes(content)
        os.utime(p, (old_mtime, old_mtime))
    p1 = fs_mod.prepare_host_open_preview_copy(
        old_src1, small_cache, resource_id="aaaaaaaaaaaa", display_name="a.pdf", max_cache_entries=2
    )
    assert time.time() - p1.stat().st_mtime < 60  # Fresh mtime, not 48h old source mtime
    fs_mod.prepare_host_open_preview_copy(
        old_src2, small_cache, resource_id="bbbbbbbbbbbb", display_name="b.pdf", max_cache_entries=2
    )
    p3 = fs_mod.prepare_host_open_preview_copy(
        old_src3, small_cache, resource_id="cccccccccccc", display_name="c.pdf", max_cache_entries=2
    )
    owned_now = [
        x for x in (small_cache / ".deerport_host_open_v1").iterdir() if x.name.startswith("dp_preview_")
    ]
    assert len(owned_now) == 2
    assert p3 in owned_now

    # Reparse/symlink cache subdirectory or target is strictly rejected BEFORE touching disk
    with monkeypatch.context() as mp_reparse:
        mp_reparse.setattr(
            fs_mod,
            "_is_reparse_or_symlink",
            lambda p: p.name == ".deerport_host_open_v1",
        )
        try:
            fs_mod.prepare_host_open_preview_copy(
                old_src1, small_cache, resource_id="dddddddddddd", display_name="d.pdf"
            )
            raise AssertionError("Expected SecurityBoundaryError for reparse managed_dir")
        except SecurityBoundaryError as exc:
            assert exc.code == "HOST_OPEN_CACHE_UNSAFE"

    # S2-R2-1 regression: (a) chmod(0o444) failure during preview creation fails closed & cleans tmp,
    # (b) failed unlink during prune restores read-only, and (c) a writable preview is never reused
    from deerport.domain.errors import ValidationError

    ro_cache = tmp_path / "ro_cache"
    ro_src = tmp_path / "ro_src"
    ro_src.write_bytes(b"readonly test content")

    orig_chmod = Path.chmod

    def fail_readonly_chmod(self: Path, mode: int):
        if mode == 0o444 and self.parent.name == ".deerport_host_open_v1":
            raise PermissionError("Simulated chmod 0444 failure")
        return orig_chmod(self, mode)

    with monkeypatch.context() as mp_chmod:
        mp_chmod.setattr(Path, "chmod", fail_readonly_chmod)
        try:
            fs_mod.prepare_host_open_preview_copy(
                ro_src, ro_cache, resource_id="eeeeeeeeeeee", display_name="fail.pdf"
            )
            raise AssertionError("Expected ValidationError on chmod(0o444) failure")
        except ValidationError as exc:
            assert exc.code == "HOST_OPEN_PREVIEW_FAILED"
    assert list((ro_cache / ".deerport_host_open_v1").iterdir()) == []

    # Create a real read-only preview, then simulate locked unlink during eviction -> restored to read-only
    locked_copy = fs_mod.prepare_host_open_preview_copy(
        ro_src, ro_cache, resource_id="ffffffffffff", display_name="locked.pdf", max_cache_entries=1
    )
    assert fs_mod._is_readonly_file(locked_copy) is True
    orig_unlink = Path.unlink

    def fail_locked_unlink(self: Path, missing_ok: bool = False):
        if self == locked_copy:
            raise PermissionError("Simulated Windows reader file lock")
        return orig_unlink(self, missing_ok=missing_ok)

    with monkeypatch.context() as mp_unlink:
        mp_unlink.setattr(Path, "unlink", fail_locked_unlink)
        fs_mod.prepare_host_open_preview_copy(
            ro_src, ro_cache, resource_id="111111111111", display_name="other.pdf", max_cache_entries=1
        )
    assert locked_copy.exists() and fs_mod._is_readonly_file(locked_copy) is True

    # If a preview copy was somehow left writable, re-opening must NOT reuse it
    locked_copy.chmod(0o666)
    assert fs_mod._is_readonly_file(locked_copy) is False
    reopened = fs_mod.prepare_host_open_preview_copy(
        ro_src, ro_cache, resource_id="ffffffffffff", display_name="locked.pdf", max_cache_entries=4
    )
    assert reopened != locked_copy
    assert fs_mod._is_readonly_file(reopened) is True

    # S2-R3-1 regression: extensionless managed file (e.g. README) also opens via read-only preview copy,
    # never exposing the mutable Vault CAS original directly when reveal_in_folder=False
    calls_before_readme = len(opened_calls)
    readme_up = owner_client.post(
        "/api/v1/resources/upload",
        files={"file": ("README", b"extensionless readme content", "text/plain")},
    ).json()
    assert (
        owner_client.post(
            f"/api/v1/resources/{readme_up['id']}/host-open",
            json={"reveal_in_folder": False},
        ).status_code
        == 200
    )
    assert len(opened_calls) == calls_before_readme + 1
    readme_opened_path, _ = opened_calls[-1]
    assert readme_opened_path.name.endswith("_README")
    assert readme_opened_path.is_relative_to(test_settings.resolved_host_open_cache_dir())
    assert not readme_opened_path.is_relative_to(test_settings.resolved_vault_dir())
    assert fs_mod._is_readonly_file(readme_opened_path) is True

    # 5. Pre-existing unreferenced CAS file on disk MUST NOT be deleted if a later upload fails,
    #    whereas a brand-new CAS file created by a failing upload IS cleaned up
    pre_bytes = b"pre-existing vault blob without db row"
    pre_sha = hashlib.sha256(pre_bytes).hexdigest()
    pre_cas = test_settings.resolved_vault_dir() / pre_sha[:2] / pre_sha[2:4] / pre_sha
    pre_cas.parent.mkdir(parents=True, exist_ok=True)
    pre_cas.write_bytes(pre_bytes)

    bad_pre = owner_client.post(
        "/api/v1/resources/upload",
        data={"node_id": "non-existent-node-id"},
        files={"file": ("pre.txt", pre_bytes, "text/plain")},
    )
    assert bad_pre.status_code == 404
    assert pre_cas.exists() and pre_cas.read_bytes() == pre_bytes

    fresh_bytes = b"fresh upload destined to fail attach"
    fresh_sha = hashlib.sha256(fresh_bytes).hexdigest()
    fresh_cas = test_settings.resolved_vault_dir() / fresh_sha[:2] / fresh_sha[2:4] / fresh_sha
    bad_fresh = owner_client.post(
        "/api/v1/resources/upload",
        data={"node_id": "non-existent-node-id"},
        files={"file": ("fresh.txt", fresh_bytes, "text/plain")},
    )
    assert bad_fresh.status_code == 404
    assert not fresh_cas.exists()



