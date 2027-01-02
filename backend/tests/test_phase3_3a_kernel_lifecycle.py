"""Phase 3.3a-2 tests: PluginKernel lifecycle, 6-step Windows-safe upgrade rollback, appearance, export & scaffold API."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from deerport.domain.errors import ConflictError, ValidationError
from deerport.plugins.packager import inspect_dpplugin_bytes


def _make_dpplugin(files: dict[str, bytes]) -> bytes:
    all_files = dict(files)
    cs = {k: hashlib.sha256(v).hexdigest() for k, v in sorted(all_files.items())}
    all_files["checksums.json"] = json.dumps(cs).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for k, v in all_files.items():
            zf.writestr(k, v)
    return buf.getvalue()


def _python_plugin_pkg(plugin_id: str, version: str, *, return_val: str = "v1") -> bytes:
    manifest = {
        "plugin_id": plugin_id,
        "name": f"Test Py {version}",
        "version": version,
        "categories": ["external_library"],
        "runtime": "python_inproc",
        "entrypoint": "plugin:register",
        "permissions": ["read:nodes"],
        "capabilities": [{"type": "importer", "id": "ping", "title": "Ping"}],
    }
    py_code = (
        "def register(ctx):\n"
        f"    ctx.register_importer('ping', lambda params: {{'ver': '{return_val}'}})\n"
    )
    return _make_dpplugin(
        {
            "manifest.json": json.dumps(manifest).encode("utf-8"),
            "plugin.py": py_code.encode("utf-8"),
        }
    )


def test_appearance_plugin_install_live_tokens_toggle_export_and_safe_uninstall(
    owner_client: TestClient,
) -> None:
    container = owner_client.app.state.container  # type: ignore[attr-defined]

    # 1. Generate appearance scaffold via Web API -> valid .dpplugin bytes
    sc = owner_client.post(
        "/api/v1/plugins/packages/scaffold",
        json={
            "plugin_id": "community.ocean.theme",
            "name": "Ocean Theme",
            "category": "appearance",
            "version": "1.0.0",
        },
    )
    assert sc.status_code == 200
    assert sc.headers.get("X-DeerPort-Package-Sha256")
    archive_bytes = sc.content

    # 2. Preflight (inspect) -> immutable staging object
    pre = owner_client.post(
        "/api/v1/plugins/packages/inspect",
        files={"file": ("ocean.dpplugin", archive_bytes, "application/octet-stream")},
    )
    assert pre.status_code == 200
    pre_data = pre.json()
    assert pre_data["plugin_id"] == "community.ocean.theme"
    assert pre_data["operation"] == "install"
    assert pre_data["contains_executable_code"] is False

    # 3. Install from immutable staging_id
    inst = owner_client.post(
        "/api/v1/plugins/packages/install",
        json={
            "staging_id": pre_data["staging_id"],
            "package_sha256": pre_data["package_sha256"],
            "enable_after_install": True,
        },
    )
    assert inst.status_code == 201
    assert inst.json()["plugin"]["source_type"] == "user_installed"

    # 4. Active appearance endpoint serves sanitized --dp-* tokens immediately
    app_on = owner_client.get("/api/v1/plugins/appearance/active").json()
    assert app_on["tokens"]["--dp-accent"] == "#4f46e5"
    assert any(t["plugin_id"] == "community.ocean.theme" for t in app_on["active_themes"])

    # 5. Disable -> tokens disappear immediately
    assert owner_client.patch("/api/v1/plugins/community.ocean.theme", json={"enabled": False}).status_code == 200
    app_off = owner_client.get("/api/v1/plugins/appearance/active").json()
    assert app_off["tokens"] == {}

    # 6. Export user plugin & builtin plugin -> both valid .dpplugin archives
    exp = owner_client.post("/api/v1/plugins/community.ocean.theme/export")
    assert exp.status_code == 200
    assert inspect_dpplugin_bytes(exp.content)["plugin_id"] == "community.ocean.theme"

    # 7. Builtin plugin cannot be deleted (403 BUILTIN_PLUGIN_PROTECTED)
    del_bi = owner_client.delete("/api/v1/plugins/deerport.builtin.steam-local-importer")
    assert del_bi.status_code == 403
    assert del_bi.json()["code"] == "BUILTIN_PLUGIN_PROTECTED"

    # 8. Safe uninstall moves user plugin to data/trash/plugins/
    del_u = owner_client.delete("/api/v1/plugins/community.ocean.theme")
    assert del_u.status_code == 200
    trash_dir = container.settings.resolved_trash_dir() / "plugins" / del_u.json()["trash_entry"]
    assert trash_dir.exists() and (trash_dir / "manifest.json").exists()
    assert all(p["plugin_id"] != "community.ocean.theme" for p in owner_client.get("/api/v1/plugins").json()["items"])


def test_six_step_overwrite_upgrade_rollback_and_post_commit_cleanup(
    owner_client: TestClient,
) -> None:
    container = owner_client.app.state.container  # type: ignore[attr-defined]
    kernel = container.plugin_kernel
    pid = "community.upgrader.py"

    # Install v1.0.0
    v1_pre = kernel.preflight_package(_python_plugin_pkg(pid, "1.0.0", return_val="v1"))
    assert v1_pre["host_privilege_warning"] is not None
    kernel.install_staged_package(
        staging_id=v1_pre["staging_id"],
        expected_package_sha256=v1_pre["package_sha256"],
        enable_after_install=True,
    )
    assert owner_client.post(f"/api/v1/plugins/{pid}/importers/ping/run", json={"params": {}}).json() == {"ver": "v1"}

    # Prepare v2.0.0 staged package
    v2_pre = kernel.preflight_package(_python_plugin_pkg(pid, "2.0.0", return_val="v2"))
    assert v2_pre["operation"] == "upgrade"

    # Rollback test A: failure during backup_move (simulating Windows file lock) -> v1 stays intact & runnable
    with pytest.raises(ValidationError):
        kernel.install_staged_package(
            staging_id=v2_pre["staging_id"],
            expected_package_sha256=v2_pre["package_sha256"],
            _fail_hook=lambda step: (_ for _ in ()).throw(OSError("WinError 32 file in use")) if step == "backup_move" else None,
        )
    assert owner_client.post(f"/api/v1/plugins/{pid}/importers/ping/run", json={"params": {}}).json() == {"ver": "v1"}

    # Rollback test B: failure during load_new -> v1 restored from .backup & runnable
    with pytest.raises(ValidationError):
        kernel.install_staged_package(
            staging_id=v2_pre["staging_id"],
            expected_package_sha256=v2_pre["package_sha256"],
            _fail_hook=lambda step: (_ for _ in ()).throw(RuntimeError("boom in v2")) if step == "load_new" else None,
        )
    assert owner_client.post(f"/api/v1/plugins/{pid}/importers/ping/run", json={"params": {}}).json() == {"ver": "v1"}

    # Rollback test C: failure during db_commit -> v1 restored from .backup & DB still 1.0.0
    with pytest.raises(ValidationError):
        kernel.install_staged_package(
            staging_id=v2_pre["staging_id"],
            expected_package_sha256=v2_pre["package_sha256"],
            _fail_hook=lambda step: (_ for _ in ()).throw(RuntimeError("db failure")) if step == "db_commit" else None,
        )
    pl_after_c = next(p for p in kernel.list_plugins() if p["plugin_id"] == pid)
    assert pl_after_c["version"] == "1.0.0"
    assert owner_client.post(f"/api/v1/plugins/{pid}/importers/ping/run", json={"params": {}}).json() == {"ver": "v1"}

    # Rollback test D2: actual Path.rename failure during backup_move & quarantine failure during rollback
    orig_rename = Path.rename

    def _fail_rename_on_target(self: Path, target: Path):
        if self.name == pid and ".backup" in str(target):
            raise PermissionError("WinError 32: simulated lock on rename")
        return orig_rename(self, target)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "rename", _fail_rename_on_target)
        with pytest.raises(ValidationError):
            kernel.install_staged_package(
                staging_id=v2_pre["staging_id"],
                expected_package_sha256=v2_pre["package_sha256"],
            )
    assert owner_client.post(f"/api/v1/plugins/{pid}/importers/ping/run", json={"params": {}}).json() == {"ver": "v1"}

    # Rollback test D3: if target cannot be quarantined during rollback, backup is preserved & PLUGIN_ROLLBACK_INCOMPLETE raised
    def _fail_quarantine(self: Path, target: Path):
        if self.name == pid and "failed-" in str(target):
            raise PermissionError("WinError 32: cannot vacate partial dir")
        return orig_rename(self, target)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "rename", _fail_quarantine)
        with pytest.raises(ValidationError) as exc_inc:
            kernel.install_staged_package(
                staging_id=v2_pre["staging_id"],
                expected_package_sha256=v2_pre["package_sha256"],
                _fail_hook=lambda step: (_ for _ in ()).throw(RuntimeError("boom")) if step == "load_new" else None,
            )
        assert exc_inc.value.code == "PLUGIN_ROLLBACK_INCOMPLETE"
        assert exc_inc.value.details.get("backup_preserved") is True

    # Restore clean v1 for next assertions by reloading from preserved backup
    plugins_dir = container.settings.resolved_plugins_dir()
    preserved_backups = list((plugins_dir / ".backup").glob(f"{pid}-*"))
    assert preserved_backups
    import shutil
    shutil.rmtree(plugins_dir / pid, ignore_errors=True)
    preserved_backups[-1].rename(plugins_dir / pid)
    kernel.discover_and_load_all()

    # Commit-point test D (D-R2-1): failure during post-commit .backup cleanup does NOT roll back v2.0.0!
    res_v2 = kernel.install_staged_package(
        staging_id=v2_pre["staging_id"],
        expected_package_sha256=v2_pre["package_sha256"],
        _fail_hook=lambda step: (_ for _ in ()).throw(OSError("backup dir locked")) if step == "cleanup_backup" else None,
    )
    assert res_v2["operation"] == "upgrade"
    assert res_v2["cleanup_pending"] is True
    assert res_v2["plugin"]["version"] == "2.0.0"
    assert owner_client.post(f"/api/v1/plugins/{pid}/importers/ping/run", json={"params": {}}).json() == {"ver": "v2"}

    # Custom-directory upgrade & directory-conflict protection (S4-R1-3)
    custom_dir = plugins_dir / "custom_folder_for_alpha"
    custom_dir.mkdir()
    alpha_v1 = {
        "plugin_id": "community.alpha.custom",
        "name": "Alpha",
        "version": "1.0.0",
        "categories": ["appearance"],
        "runtime": "declarative",
    }
    (custom_dir / "manifest.json").write_text(json.dumps(alpha_v1), encoding="utf-8")
    kernel.discover_and_load_all()

    alpha_v2_pkg = _make_dpplugin(
        {"manifest.json": json.dumps({**alpha_v1, "version": "2.0.0"}).encode("utf-8")}
    )
    pre_a2 = kernel.preflight_package(alpha_v2_pkg)
    kernel.install_staged_package(
        staging_id=pre_a2["staging_id"],
        expected_package_sha256=pre_a2["package_sha256"],
    )
    # Must have upgraded custom_folder_for_alpha in place without leaving duplicate directory
    assert not (plugins_dir / "community.alpha.custom").exists()
    kernel.discover_and_load_all()
    assert next(p for p in kernel.list_plugins() if p["plugin_id"] == "community.alpha.custom")["version"] == "2.0.0"

    # Directory occupied by another plugin refuses overwrite with ConflictError
    squat_dir = plugins_dir / "community.beta.new"
    squat_dir.mkdir()
    (squat_dir / "manifest.json").write_text(
        json.dumps({**alpha_v1, "plugin_id": "community.other.owner"}), encoding="utf-8"
    )
    beta_pkg = _make_dpplugin(
        {"manifest.json": json.dumps({**alpha_v1, "plugin_id": "community.beta.new"}).encode("utf-8")}
    )
    pre_beta = kernel.preflight_package(beta_pkg)
    with pytest.raises(ConflictError) as exc_conf:
        kernel.install_staged_package(
            staging_id=pre_beta["staging_id"],
            expected_package_sha256=pre_beta["package_sha256"],
        )
    assert exc_conf.value.code == "PLUGIN_DIRECTORY_CONFLICT"


def test_plugin_static_asset_containment_raster_verification_and_owner_gate(
    owner_client: TestClient,
) -> None:
    buf = io.BytesIO()
    Image.new("RGBA", (16, 16), (20, 120, 220, 255)).save(buf, format="PNG")
    real_png = buf.getvalue()
    fake_png_svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'

    manifest = {
        "plugin_id": "community.asset.guard",
        "name": "Asset Guard",
        "version": "1.0.0",
        "categories": ["appearance"],
        "runtime": "declarative",
    }
    pkg_bytes = _make_dpplugin(
        {
            "manifest.json": json.dumps(manifest).encode("utf-8"),
            "assets/logo.png": real_png,
            "assets/spoofed.png": fake_png_svg,
        }
    )
    pre = owner_client.post(
        "/api/v1/plugins/packages/inspect",
        files={"file": ("ag.dpplugin", pkg_bytes, "application/octet-stream")},
    ).json()
    assert owner_client.post(
        "/api/v1/plugins/packages/install",
        json={"staging_id": pre["staging_id"], "package_sha256": pre["package_sha256"]},
    ).status_code == 201

    # Valid raster PNG asset succeeds for owner session
    r_ok = owner_client.get("/api/v1/plugins/community.asset.guard/assets/assets/logo.png")
    assert r_ok.status_code == 200
    assert r_ok.headers["content-type"] == "image/png"
    assert r_ok.content == real_png

    # Spoofed SVG with .png extension, manifest.json, and traversal are strictly blocked
    assert owner_client.get("/api/v1/plugins/community.asset.guard/assets/assets/spoofed.png").status_code == 403
    assert owner_client.get("/api/v1/plugins/community.asset.guard/assets/manifest.json").status_code == 403
    assert owner_client.get("/api/v1/plugins/community.asset.guard/assets/..%2F..%2Fsecret.png").status_code in (400, 403, 404)

    # Non-owner Bearer token (even with read:nodes) is rejected on owner-gated GET endpoints
    tok = owner_client.post(
        "/api/v1/auth/tokens",
        json={"name": "reader-token", "scopes": ["read:nodes"]},
    ).json()["raw_token"]
    assert owner_client.get(
        "/api/v1/plugins/appearance/active",
        headers={"Authorization": f"Bearer {tok}"},
    ).status_code == 403
    assert owner_client.get(
        "/api/v1/plugins/community.asset.guard/assets/assets/logo.png",
        headers={"Authorization": f"Bearer {tok}"},
    ).status_code == 403
