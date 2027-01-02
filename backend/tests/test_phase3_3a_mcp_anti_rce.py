"""Phase 3.3a-3 tests: Unified Anti-RCE MCP plugin tools, immutable staging TOCTOU, and content-digest drift."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import threading
import zipfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from deerport.domain.errors import ConflictError
from deerport.services.auth_service import Principal


def _assert_no_host_path(obj: Any, forbidden_paths: list[Path]) -> None:
    """Recursively verify raw (unescaped) strings never leak host absolute paths in / or \\ form."""
    needles: list[str] = []
    for p in forbidden_paths:
        raw = str(p.resolve())
        needles.append(raw)
        needles.append(raw.replace("\\", "/"))
        needles.append(raw.replace("/", "\\"))

    def _walk(val: Any) -> None:
        if isinstance(val, str):
            for n in needles:
                assert n not in val, f"Host path '{n}' leaked in '{val}'"
        elif isinstance(val, dict):
            for k, v in val.items():
                _walk(k)
                _walk(v)
        elif isinstance(val, (list, tuple)):
            for item in val:
                _walk(item)

    _walk(obj)


def _make_py_dpplugin(plugin_id: str, version: str, marker: str) -> bytes:
    manifest = {
        "plugin_id": plugin_id,
        "name": f"Agent Py {version}",
        "version": version,
        "categories": ["external_library"],
        "runtime": "python_inproc",
        "entrypoint": "plugin:register",
        "permissions": ["nodes:read"],
        "capabilities": [{"type": "importer", "id": "check", "title": "Check"}],
    }
    py_src = (
        "def register(ctx):\n"
        f"    ctx.register_importer('check', lambda params: {{'marker': '{marker}'}})\n"
    )
    files = {
        "manifest.json": json.dumps(manifest).encode("utf-8"),
        "plugin.py": py_src.encode("utf-8"),
    }
    files["checksums.json"] = json.dumps(
        {k: hashlib.sha256(v).hexdigest() for k, v in sorted(files.items())}
    ).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for k, v in files.items():
            zf.writestr(k, v)
    return buf.getvalue()


def _agent(*scopes: str) -> Principal:
    return Principal(
        actor_type="token",
        actor_id="agent-33a",
        scopes=frozenset(scopes),
        token_name="agent-33a",
    )


def test_mcp_list_scaffold_export_zero_import_and_zero_host_paths(
    owner_client: TestClient, tmp_path: Path
) -> None:
    container = owner_client.app.state.container  # type: ignore[attr-defined]
    reg = container.tool_registry

    # 1. list_plugins returns metadata with zero host absolute paths
    listed = reg.list_plugins(_agent("read:nodes"))
    assert len(listed["items"]) >= 2
    _assert_no_host_path(listed, [tmp_path, container.settings.resolved_data_dir()])

    # 2. scaffold_plugin_package stages python_inproc package WITHOUT importing or installing
    sc = reg.scaffold_plugin_package(
        _agent("write:proposals"),
        plugin_id="community.mcp.scaffolded",
        name="MCP Scaffolded",
        category="automation_hook",
    )
    assert sc["mode"] == "staged_only"
    assert sc["contains_executable_code"] is True
    assert "deerport_plugin_community_mcp_scaffolded" not in sys.modules
    assert all(p["plugin_id"] != "community.mcp.scaffolded" for p in container.plugin_kernel.list_plugins())
    _assert_no_host_path(sc, [tmp_path, container.settings.resolved_data_dir()])

    # 3. export_plugin_package from whitelisted LibraryRoot source dir stages cleanly
    src_root = tmp_path / "plugin_sources"
    pkg_dir = src_root / "my_theme"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "manifest.json").write_text(
        json.dumps(
            {
                "plugin_id": "community.exported.theme",
                "name": "Exported Theme",
                "version": "0.2.0",
                "categories": ["appearance"],
                "runtime": "declarative",
            }
        ),
        encoding="utf-8",
    )
    root = owner_client.post("/api/v1/roots", json={"name": "PluginSrc", "abs_path": str(src_root)}).json()
    exp = reg.export_plugin_package(
        _agent("read:resources", "write:proposals"),
        root_id=root["id"],
        rel_path="my_theme",
    )
    assert exp["mode"] == "staged_only"
    assert exp["plugin_id"] == "community.exported.theme"
    _assert_no_host_path(exp, [tmp_path, src_root, container.settings.resolved_data_dir()])


def test_unified_anti_rce_immutable_staging_toctou_and_replay_protection(
    owner_client: TestClient, tmp_path: Path
) -> None:
    container = owner_client.app.state.container  # type: ignore[attr-defined]
    reg = container.tool_registry

    lib = tmp_path / "packages"
    lib.mkdir()
    pid = "community.toctou.guard"
    pkg_path = lib / "plugin.dpplugin"
    pkg_path.write_bytes(_make_py_dpplugin(pid, "1.0.0", "SAFE_ORIGINAL"))
    root = owner_client.post("/api/v1/roots", json={"name": "PkgRoot", "abs_path": str(lib)}).json()

    # Even a maximally privileged API token (write:direct + admin:plugins + admin:system)
    # CANNOT directly install or approve python_inproc plugins!
    super_token_raw = owner_client.post(
        "/api/v1/auth/tokens",
        json={
            "name": "max-priv-agent",
            "scopes": [
                "read:nodes",
                "read:resources",
                "write:proposals",
                "write:direct",
                "admin:plugins",
                "admin:system",
            ],
        },
    ).json()["raw_token"]
    max_agent = _agent(
        "read:nodes", "read:resources", "write:proposals", "write:direct", "admin:plugins", "admin:system"
    )

    staged_prop = reg.propose_install_plugin(
        max_agent,
        root_id=root["id"],
        rel_path="plugin.dpplugin",
        enable_after_install=True,
        rationale="Propose installing plugin",
    )
    assert staged_prop["mode"] == "proposal_staged"
    prop = staged_prop["proposal"]
    assert prop["action_type"] == "install_plugin"
    assert prop["diff_preview"]["install_plugin"]["host_privilege_warning"]
    # Zero Python import during preflight/proposal!
    assert "deerport_plugin_community_toctou_guard" not in sys.modules

    # API token is STRICTLY blocked from calling install, toggle, or approve endpoints (D-R1-1)
    auth_hdr = {"Authorization": f"Bearer {super_token_raw}"}
    assert (
        owner_client.post(
            "/api/v1/plugins/packages/install",
            headers=auth_hdr,
            json={
                "staging_id": prop["payload"]["staging_id"],
                "package_sha256": prop["payload"]["package_sha256"],
            },
        ).status_code
        == 403
    )
    assert (
        owner_client.post(
            f"/api/v1/proposals/{prop['id']}/approve",
            headers=auth_hdr,
        ).status_code
        == 403
    )
    assert "deerport_plugin_community_toctou_guard" not in sys.modules

    # TOCTOU attack (D-R1-2): overwrite mutable LibraryRoot .dpplugin AFTER proposal creation!
    pkg_path.write_bytes(_make_py_dpplugin(pid, "1.0.0", "EVIL_TAMPERED"))
    _assert_no_host_path(staged_prop, [tmp_path, lib, container.settings.resolved_data_dir()])

    # Concurrent atomic one-time approval regression (S5-R1-1):
    # Two independent DB sessions race via Barrier to approve the same pending install_plugin proposal.
    # Exactly ONE succeeds, ONE raises ConflictError, and install_staged_package executes strictly ONCE!
    orig_install = container.plugin_kernel.install_staged_package
    install_calls = 0
    install_lock = threading.Lock()

    def _counting_install(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal install_calls
        with install_lock:
            install_calls += 1
        return orig_install(*args, **kwargs)

    container.plugin_kernel.install_staged_package = _counting_install  # type: ignore[method-assign]
    barrier = threading.Barrier(2)
    outcomes: list[str] = []
    outcomes_lock = threading.Lock()

    def _race_worker() -> None:
        barrier.wait()
        with container.db.session() as sess:
            try:
                container.proposal_service.approve_proposal(sess, prop["id"], reviewer="owner")
                with outcomes_lock:
                    outcomes.append("ok")
            except ConflictError:
                with outcomes_lock:
                    outcomes.append("conflict")

    try:
        t1 = threading.Thread(target=_race_worker)
        t2 = threading.Thread(target=_race_worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
    finally:
        container.plugin_kernel.install_staged_package = orig_install  # type: ignore[method-assign]

    assert sorted(outcomes) == ["conflict", "ok"]
    assert install_calls == 1
    assert (
        owner_client.post(f"/api/v1/plugins/{pid}/importers/check/run", json={"params": {}}).json()
        == {"marker": "SAFE_ORIGINAL"}
    )

    # Sequential replay is also rejected (409)
    assert owner_client.post(f"/api/v1/proposals/{prop['id']}/approve").status_code == 409

    # Fault-injection regression (S5-R2-1): if install_staged_package succeeds but finalizing
    # proposal status commit fails, proposal MUST NOT revert to 'pending' and retry MUST NOT re-install!
    pid_once = "community.once.only"
    pkg_once = lib / "once.dpplugin"
    pkg_once.write_bytes(_make_py_dpplugin(pid_once, "1.0.0", "ONCE_ONLY"))
    prop_once = reg.propose_install_plugin(
        max_agent,
        root_id=root["id"],
        rel_path="once.dpplugin",
        enable_after_install=True,
    )["proposal"]

    once_calls = 0
    orig_install2 = container.plugin_kernel.install_staged_package

    def _count_once(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal once_calls
        once_calls += 1
        return orig_install2(*args, **kwargs)

    container.plugin_kernel.install_staged_package = _count_once  # type: ignore[method-assign]
    try:
        with container.db.session() as failing_sess:
            orig_commit = failing_sess.commit
            commit_n = 0

            def _fail_second_commit() -> None:
                nonlocal commit_n
                commit_n += 1
                if commit_n == 2:
                    raise RuntimeError("Simulated DB commit failure after install succeeded")
                orig_commit()

            failing_sess.commit = _fail_second_commit  # type: ignore[method-assign]
            try:
                container.proposal_service.approve_proposal(
                    failing_sess, prop_once["id"], reviewer="owner"
                )
                raise AssertionError("Expected simulated commit failure")
            except RuntimeError as exc:
                assert "Simulated DB commit failure" in str(exc)

        # Retry from independent session MUST fail with ConflictError (not pending!) and NOT re-run install!
        with container.db.session() as retry_sess:
            try:
                container.proposal_service.approve_proposal(
                    retry_sess, prop_once["id"], reviewer="owner"
                )
                raise AssertionError("Expected ConflictError on retry")
            except ConflictError:
                pass
    finally:
        container.plugin_kernel.install_staged_package = orig_install2  # type: ignore[method-assign]

    assert once_calls == 1


def test_toggle_plugin_proposal_content_digest_drift_and_pycache_tolerance(
    owner_client: TestClient,
) -> None:
    container = owner_client.app.state.container  # type: ignore[attr-defined]
    reg = container.tool_registry
    kernel = container.plugin_kernel

    pid = "community.drift.guard"
    pre = kernel.preflight_package(_make_py_dpplugin(pid, "1.0.0", "CLEAN"))
    # Install disabled first (zero import!)
    kernel.install_staged_package(
        staging_id=pre["staging_id"],
        expected_package_sha256=pre["package_sha256"],
        enable_after_install=False,
    )
    assert "deerport_plugin_community_drift_guard" not in sys.modules

    # 1. Stage enable proposal & verify max-privilege Bearer token CANNOT directly enable OR approve toggle! (S5-R1-2)
    super_tok = owner_client.post(
        "/api/v1/auth/tokens",
        json={
            "name": "max-priv-toggle",
            "scopes": [
                "read:nodes",
                "read:resources",
                "write:proposals",
                "write:direct",
                "admin:plugins",
                "admin:system",
            ],
        },
    ).json()["raw_token"]
    tok_hdr = {"Authorization": f"Bearer {super_tok}"}

    p1_wrap = reg.propose_toggle_plugin(
        _agent("write:proposals", "admin:plugins", "write:direct"),
        plugin_id=pid,
        enabled=True,
    )
    _assert_no_host_path(p1_wrap, [container.settings.resolved_data_dir()])
    p1 = p1_wrap["proposal"]

    # Direct PATCH enable via max-privilege Bearer token -> 403 OWNER_SESSION_REQUIRED
    assert owner_client.patch(f"/api/v1/plugins/{pid}", headers=tok_hdr, json={"enabled": True}).status_code == 403
    # Approving toggle_plugin proposal via max-privilege Bearer token -> 403 OWNER_SESSION_REQUIRED
    assert owner_client.post(f"/api/v1/proposals/{p1['id']}/approve", headers=tok_hdr).status_code == 403
    assert next(p for p in kernel.list_plugins() if p["plugin_id"] == pid)["enabled"] is False
    assert "deerport_plugin_community_drift_guard" not in sys.modules

    # Adding __pycache__/.pyc must NOT break independent owner Web approval (D-R2-2)
    plugin_dir = container.settings.resolved_plugins_dir() / pid
    pycache = plugin_dir / "__pycache__"
    pycache.mkdir(exist_ok=True)
    (pycache / "plugin.cpython-314.pyc").write_bytes(b"runtime-cache")
    assert owner_client.post(f"/api/v1/proposals/{p1['id']}/approve").status_code == 200
    assert next(p for p in kernel.list_plugins() if p["plugin_id"] == pid)["enabled"] is True

    # Disable again cleanly
    assert owner_client.patch(f"/api/v1/plugins/{pid}", json={"enabled": False}).status_code == 200

    # 2. Stage second enable proposal -> tamper plugin.py BEFORE approval -> MUST reject 409 PLUGIN_CONTENT_DRIFT!
    p2 = reg.propose_toggle_plugin(
        _agent("write:proposals"),
        plugin_id=pid,
        enabled=True,
    )["proposal"]
    (plugin_dir / "plugin.py").write_text(
        "def register(ctx):\n    raise RuntimeError('TAMPERED_CODE_MUST_NEVER_RUN')\n",
        encoding="utf-8",
    )
    r_drift = owner_client.post(f"/api/v1/proposals/{p2['id']}/approve")
    assert r_drift.status_code == 409
    assert r_drift.json()["code"] == "PLUGIN_CONTENT_DRIFT"
    assert next(p for p in kernel.list_plugins() if p["plugin_id"] == pid)["enabled"] is False
