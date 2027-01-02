"""Phase 3.3a-1 tests: 0006 migration, .dpplugin checksums/security, path containment, scaffold & export."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from deerport.domain.errors import SecurityBoundaryError, ValidationError
from deerport.plugins.packager import (
    MAX_ARCHIVE_COMPRESSED_BYTES,
    MAX_ARCHIVE_EXTRACTED_BYTES,
    MAX_ARCHIVE_FILES,
    VALID_CATEGORIES,
    compute_directory_content_sha256,
    export_directory_to_dpplugin,
    extract_staged_package_to_dir,
    inspect_dpplugin_bytes,
    resolve_safe_package_path,
    scaffold_plugin_package_bytes,
    stage_dpplugin_bytes,
    validate_css_tokens,
)


def _zip_from_files(files: dict[str, bytes], *, auto_checksums: bool = True) -> bytes:
    all_files = dict(files)
    if auto_checksums and "checksums.json" not in all_files:
        cs = {k: hashlib.sha256(v).hexdigest() for k, v in sorted(all_files.items())}
        all_files["checksums.json"] = json.dumps(cs).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for k, v in all_files.items():
            zf.writestr(k, v)
    return buf.getvalue()


def _base_decl_manifest(plugin_id: str = "community.demo.theme") -> bytes:
    return json.dumps(
        {
            "plugin_id": plugin_id,
            "name": "Demo Theme",
            "version": "1.0.0",
            "categories": ["appearance"],
            "runtime": "declarative",
            "appearance_spec": {
                "theme_id": "demo-theme",
                "display_name": "Demo Theme",
                "theme_file": "theme.json",
            },
        }
    ).encode("utf-8")


def test_migration_0006_upgrade_from_0005_preserves_plugin_configs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "upgrade_0006.db"
    monkeypatch.setenv("DEERPORT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEERPORT_DB_PATH", str(db_file))
    backend_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    command.upgrade(cfg, "0005_node_launch_targets")
    engine = sa.create_engine(f"sqlite:///{db_file.as_posix()}")
    # Simulate an authentic legacy Phase 2 / 0005 plugin_configs table (only 4 pre-0006 columns)
    with engine.begin() as conn:
        conn.execute(sa.text("DROP TABLE plugin_configs"))
        conn.execute(
            sa.text(
                "CREATE TABLE plugin_configs ("
                "plugin_id VARCHAR(128) PRIMARY KEY, "
                "enabled BOOLEAN NOT NULL DEFAULT 1, "
                "config_json JSON NOT NULL DEFAULT '{}', "
                "updated_at_utc DATETIME NOT NULL)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO plugin_configs (plugin_id, enabled, config_json, updated_at_utc) "
                "VALUES ('deerport.builtin.steam_local_importer', 0, '{\"k\": 1}', '2027-01-01T00:00:00')"
            )
        )

    command.upgrade(cfg, "0006_plugin_registry_metadata")
    with engine.connect() as conn:
        cols = {c["name"] for c in sa.inspect(conn).get_columns("plugin_configs")}
        assert {
            "source_type",
            "installed_version",
            "package_sha256",
            "installed_content_sha256",
            "installed_at_utc",
        }.issubset(cols)
        row = conn.execute(
            sa.text(
                "SELECT enabled, config_json, source_type, installed_version, package_sha256, "
                "installed_content_sha256, installed_at_utc "
                "FROM plugin_configs WHERE plugin_id = 'deerport.builtin.steam_local_importer'"
            )
        ).fetchone()
        assert row is not None
        assert row[0] == 0
        assert json.loads(row[1]) == {"k": 1}
        assert row[2] == "builtin"
        assert row[3] is None and row[4] is None and row[5] is None and row[6] is None
        assert conn.execute(sa.text("PRAGMA foreign_key_check")).fetchall() == []
    engine.dispose()


def test_checksums_enforcement_and_archive_security_guards() -> None:
    theme_json = json.dumps({"tokens": {"--dp-accent": "#2563eb"}}).encode("utf-8")

    # 1. Missing checksums.json rejected
    no_cs = _zip_from_files({"manifest.json": _base_decl_manifest(), "theme.json": theme_json}, auto_checksums=False)
    with pytest.raises(ValidationError) as exc_miss:
        inspect_dpplugin_bytes(no_cs)
    assert exc_miss.value.code == "PLUGIN_CHECKSUMS_MISSING"

    # 2. Unrecorded extra file rejected
    base_cs = {
        "manifest.json": hashlib.sha256(_base_decl_manifest()).hexdigest(),
        "theme.json": hashlib.sha256(theme_json).hexdigest(),
    }
    extra_pkg = _zip_from_files(
        {
            "manifest.json": _base_decl_manifest(),
            "theme.json": theme_json,
            "sneaky.txt": b"unrecorded",
            "checksums.json": json.dumps(base_cs).encode("utf-8"),
        },
        auto_checksums=False,
    )
    with pytest.raises(ValidationError) as exc_extra:
        inspect_dpplugin_bytes(extra_pkg)
    assert exc_extra.value.code == "PLUGIN_CHECKSUMS_MISMATCH"

    # 3. Hash mismatch rejected
    bad_cs = dict(base_cs)
    bad_cs["theme.json"] = "0" * 64
    tampered = _zip_from_files(
        {"manifest.json": _base_decl_manifest(), "theme.json": theme_json, "checksums.json": json.dumps(bad_cs).encode("utf-8")},
        auto_checksums=False,
    )
    with pytest.raises(ValidationError) as exc_hash:
        inspect_dpplugin_bytes(tampered)
    assert exc_hash.value.code == "PLUGIN_CHECKSUMS_MISMATCH"

    # 4. Zip Slip rejected
    zip_slip = _zip_from_files({"../escape.txt": b"evil", "manifest.json": _base_decl_manifest()}, auto_checksums=False)
    with pytest.raises(SecurityBoundaryError) as exc_slip:
        inspect_dpplugin_bytes(zip_slip)
    assert exc_slip.value.code == "PLUGIN_PATH_ESCAPE"

    # 5. Symlink inside ZIP rejected
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zi = zipfile.ZipInfo("link.txt")
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, b"/etc/passwd")
    with pytest.raises(SecurityBoundaryError) as exc_sym:
        inspect_dpplugin_bytes(buf.getvalue())
    assert exc_sym.value.code == "PLUGIN_SYMLINK_FORBIDDEN"

    # 6. File count > 200, compressed > 10 MiB, and decompressed zip bomb > 20 MiB rejected
    many_files = {f"f{i}.txt": b"x" for i in range(MAX_ARCHIVE_FILES + 2)}
    with pytest.raises(ValidationError) as exc_cnt:
        inspect_dpplugin_bytes(_zip_from_files(many_files, auto_checksums=False))
    assert exc_cnt.value.code == "PLUGIN_PACKAGE_TOO_LARGE"

    with pytest.raises(ValidationError) as exc_comp:
        inspect_dpplugin_bytes(b"0" * (MAX_ARCHIVE_COMPRESSED_BYTES + 1))
    assert exc_comp.value.code == "PLUGIN_PACKAGE_TOO_LARGE"

    # Compressible 21 MiB zeros -> tiny ZIP (< 50 KB) triggering streaming 20 MiB extraction limit
    bomb_zip = _zip_from_files(
        {"manifest.json": _base_decl_manifest(), "bomb.txt": b"0" * (MAX_ARCHIVE_EXTRACTED_BYTES + 1024)},
        auto_checksums=False,
    )
    assert len(bomb_zip) < MAX_ARCHIVE_COMPRESSED_BYTES
    with pytest.raises(ValidationError) as exc_bomb:
        inspect_dpplugin_bytes(bomb_zip)
    assert exc_bomb.value.code == "PLUGIN_PACKAGE_TOO_LARGE"

    # 7. Builtin plugin namespace hijacking rejected
    hijack = _zip_from_files({"manifest.json": _base_decl_manifest("deerport.builtin.evil"), "theme.json": theme_json})
    with pytest.raises(SecurityBoundaryError) as exc_bi:
        inspect_dpplugin_bytes(hijack)
    assert exc_bi.value.code == "BUILTIN_PLUGIN_CONFLICT"

    # 8. Declarative plugin smuggling .py rejected
    smuggle = _zip_from_files(
        {"manifest.json": _base_decl_manifest(), "theme.json": theme_json, "evil.py": b"import os"}
    )
    with pytest.raises(SecurityBoundaryError) as exc_dec:
        inspect_dpplugin_bytes(smuggle)
    assert exc_dec.value.code == "DECLARATIVE_EXECUTABLE_FORBIDDEN"

    # 9. python_inproc pointing to missing/global module entrypoint rejected (never sys.path fallback)
    bad_entry_manifest = json.dumps(
        {
            "plugin_id": "community.bad.entry",
            "name": "Bad Entry",
            "version": "1.0.0",
            "categories": ["automation_hook"],
            "runtime": "python_inproc",
            "entrypoint": "os:system",
        }
    ).encode("utf-8")
    with pytest.raises(ValidationError) as exc_ent:
        inspect_dpplugin_bytes(_zip_from_files({"manifest.json": bad_entry_manifest}))
    assert exc_ent.value.code == "PLUGIN_ENTRYPOINT_MISSING"


def test_css_token_sanitization_and_path_containment(tmp_path: Path) -> None:
    ok = validate_css_tokens({"--dp-accent": "#0ea5e9", "--dp-radius": "12px"})
    assert ok["--dp-accent"] == "#0ea5e9"

    with pytest.raises(ValidationError):
        validate_css_tokens({"--evil-var": "red"})
    for bad_val in ("url(https://evil.example/x.png)", "expression(alert(1))", "#fff; body{display:none}"):
        with pytest.raises(SecurityBoundaryError):
            validate_css_tokens({"--dp-bg": bad_val})

    # Path containment rejects traversal and Windows junctions / symlinks during export
    pkg_dir = tmp_path / "pkg"
    pkg_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("top-secret", encoding="utf-8")
    (pkg_dir / "manifest.json").write_bytes(_base_decl_manifest("community.safe.pkg"))
    (pkg_dir / "theme.json").write_text('{"tokens": {"--dp-bg": "#fff"}}', encoding="utf-8")

    with pytest.raises(SecurityBoundaryError):
        resolve_safe_package_path(pkg_dir, "../outside/secret.txt")

    link_path = pkg_dir / "linked_out"
    created_link = False
    try:
        os.symlink(outside, link_path, target_is_directory=True)
        created_link = True
    except OSError:
        if sys.platform == "win32":
            res = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(outside)],
                capture_output=True,
                check=False,
            )
            created_link = res.returncode == 0
    if created_link:
        with pytest.raises(SecurityBoundaryError) as exc_junc:
            export_directory_to_dpplugin(pkg_dir)
        assert exc_junc.value.code == "PLUGIN_PATH_ESCAPE"


def test_scaffold_stage_extract_digest_and_export_roundtrip_all_categories(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    for idx, cat in enumerate(VALID_CATEGORIES):
        pid = f"community.test.{cat.replace('_', '')}{idx}"
        pkg_bytes, info = scaffold_plugin_package_bytes(
            plugin_id=pid,
            name=f"Sample {cat}",
            category=cat,
        )
        assert info["plugin_id"] == pid
        assert info["categories"] == [cat]

        staged = stage_dpplugin_bytes(staging, pkg_bytes)
        dest = tmp_path / f"installed_{idx}"
        extracted = extract_staged_package_to_dir(
            staging, staged["staging_id"], staged["package_sha256"], dest
        )
        assert extracted["content_sha256"] == staged["content_sha256"]

        # Runtime __pycache__ / .pyc must NOT perturb canonical installed_content_sha256 (D-R2-2)
        pycache = dest / "__pycache__"
        pycache.mkdir()
        (pycache / "plugin.cpython-314.pyc").write_bytes(b"fake-bytecode")
        assert compute_directory_content_sha256(dest) == staged["content_sha256"]

        # Re-export excludes __pycache__ and produces a freshly valid .dpplugin
        re_bytes, re_summary = export_directory_to_dpplugin(dest)
        assert re_summary["content_sha256"] == staged["content_sha256"]
        re_inspected = inspect_dpplugin_bytes(re_bytes)
        assert re_inspected["plugin_id"] == pid
        assert all("__pycache__" not in f["rel_path"] for f in re_inspected["files"])

        # Verify generated python_inproc scaffolds actually register their declared hook/capability
        if cat == "automation_hook":
            ns: dict[str, object] = {}
            exec((dest / "plugin.py").read_text(encoding="utf-8"), ns)

            class _FakeCtx:
                def __init__(self, plugin_id: str) -> None:
                    self.plugin_id = plugin_id
                    self.hooks: list[tuple[str, int]] = []

                def on_event(self, ev: str, fn: object, *, priority: int = 50) -> None:
                    assert callable(fn)
                    self.hooks.append((ev, priority))

            ctx = _FakeCtx(pid)
            ns["register"](ctx)  # type: ignore[operator]
            assert ctx.hooks == [("node.created", 50)]

    # Export self-validation: rejects missing declared theme_file and >10 MiB incompressible archive
    broken_dir = tmp_path / "broken_theme"
    broken_dir.mkdir()
    (broken_dir / "manifest.json").write_bytes(_base_decl_manifest("community.missing.theme"))
    with pytest.raises(ValidationError) as exc_mt:
        export_directory_to_dpplugin(broken_dir)
    assert exc_mt.value.code == "INVALID_PLUGIN_MANIFEST"

    oversize_dir = tmp_path / "oversize_export"
    oversize_dir.mkdir()
    (oversize_dir / "manifest.json").write_bytes(_base_decl_manifest("community.oversize.export"))
    (oversize_dir / "theme.json").write_text('{"tokens": {"--dp-bg": "#ffffff"}}', encoding="utf-8")
    (oversize_dir / "random.bin").write_bytes(os.urandom(MAX_ARCHIVE_COMPRESSED_BYTES + 256 * 1024))
    with pytest.raises(ValidationError) as exc_ov:
        export_directory_to_dpplugin(oversize_dir)
    assert exc_ov.value.code == "PLUGIN_PACKAGE_TOO_LARGE"
