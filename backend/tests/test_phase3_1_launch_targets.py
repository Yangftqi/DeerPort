"""Phase 3.1a tests: generic launch targets, custom defaults, live availability, and detach isolation."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient


def test_linked_executable_third_party_launcher_and_shared_detach_isolation(
    owner_client: TestClient, tmp_path: Path
) -> None:
    lib_dir = tmp_path / "games"
    lib_dir.mkdir()
    rim_exe = lib_dir / "RimWorld.exe"
    rim_exe.write_bytes(b"MZ-fake-game")
    rimsort_exe = lib_dir / "RimSort.exe"
    rimsort_exe.write_bytes(b"MZ-fake-launcher")

    root = owner_client.post(
        "/api/v1/roots",
        json={"name": "GamesRoot", "abs_path": str(lib_dir)},
    ).json()

    node_a = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "item",
            "title": "RimWorld",
            "properties": {"external_ref": {"platform": "steam", "id": "294100"}},
        },
    ).json()
    node_b = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "RimWorld Modpack B"},
    ).json()

    # Before explicit default is set, node_a falls back deterministically to active Steam platform
    assert node_a["default_launch_target"]["is_fallback"] is True
    assert node_a["default_launch_target"]["uri"] == "steam://rungameid/294100"

    # Link RimSort.exe to BOTH node_a and node_b
    res_a = owner_client.post(
        "/api/v1/resources/link",
        json={
            "root_id": root["id"],
            "rel_path": "RimSort.exe",
            "node_id": node_a["id"],
            "role": "attachment",
        },
    ).json()
    res_b = owner_client.post(
        "/api/v1/resources/link",
        json={
            "root_id": root["id"],
            "rel_path": "RimSort.exe",
            "node_id": node_b["id"],
            "role": "attachment",
        },
    ).json()
    assert res_a["id"] == res_b["id"]

    # Configure RimSort.exe as custom default launcher on BOTH nodes
    lt_a = owner_client.post(
        f"/api/v1/nodes/{node_a['id']}/launch-targets",
        json={
            "target_type": "linked_executable",
            "label": "RimSort Mod 启动器",
            "resource_id": res_a["id"],
            "set_as_default": True,
        },
    )
    assert lt_a.status_code == 201
    lt_a_data = lt_a.json()
    assert lt_a_data["is_default"] is True
    assert lt_a_data["available"] is True
    assert lt_a_data["display_name"] == "RimSort.exe"

    lt_b = owner_client.post(
        f"/api/v1/nodes/{node_b['id']}/launch-targets",
        json={
            "target_type": "linked_executable",
            "label": "RimSort for Modpack B",
            "resource_id": res_b["id"],
            "set_as_default": True,
        },
    )
    assert lt_b.status_code == 201
    lt_b_id = lt_b.json()["id"]

    # NodeSummary now surfaces custom RimSort default instead of Steam fallback
    listed = owner_client.get("/api/v1/nodes").json()["items"]
    summary_a = next(n for n in listed if n["id"] == node_a["id"])
    assert summary_a["default_launch_target"]["id"] == lt_a_data["id"]
    assert summary_a["default_launch_target"]["is_fallback"] is False
    assert summary_a["default_launch_target"]["label"] == "RimSort Mod 启动器"

    # D-R1-9: Detaching RimSort.exe from node_a cleans ONLY node_a's launch target, leaving node_b intact
    det = owner_client.delete(f"/api/v1/resources/{res_a['id']}/nodes/{node_a['id']}")
    assert det.status_code == 204
    detail_a_after = owner_client.get(f"/api/v1/nodes/{node_a['id']}").json()
    detail_b_after = owner_client.get(f"/api/v1/nodes/{node_b['id']}").json()
    assert detail_a_after["launch_targets"] == []
    assert detail_a_after["default_launch_target_id"] is None
    assert detail_b_after["default_launch_target_id"] == lt_b_id
    assert len(detail_b_after["launch_targets"]) == 1
    assert detail_b_after["default_launch_target"]["available"] is True

    # S1-R1-2: Deleting the executable file on disk (while keeping LibraryRoot) marks launch target unavailable
    rimsort_exe.unlink()
    detail_b_missing = owner_client.get(f"/api/v1/nodes/{node_b['id']}").json()
    assert detail_b_missing["default_launch_target"]["available"] is False
    assert detail_b_missing["default_launch_target"]["unavailable_reason"]


def test_managed_executable_and_dangerous_uri_rejected_as_launch_targets(
    owner_client: TestClient,
) -> None:
    node = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "Security Check"},
    ).json()

    # Upload an executable into managed Vault
    up = owner_client.post(
        "/api/v1/resources/upload",
        data={"node_id": node["id"], "role": "attachment", "auto_stage_inbox": "false"},
        files={"file": ("dropper.exe", b"MZ-managed", "application/octet-stream")},
    )
    assert up.status_code == 201
    managed_res_id = up.json()["id"]

    # Managed executables MUST be forbidden as launch targets
    bad_managed = owner_client.post(
        f"/api/v1/nodes/{node['id']}/launch-targets",
        json={
            "target_type": "linked_executable",
            "label": "Bad Managed Exe",
            "resource_id": managed_res_id,
            "set_as_default": True,
        },
    )
    assert bad_managed.status_code == 403
    assert bad_managed.json()["code"] == "EXECUTABLE_MANAGED_OPEN_FORBIDDEN"

    # Dangerous / malformed URIs (illegal host chars, bad percent-encoding, whitespace, invalid port) MUST be rejected
    for bad_uri in (
        "javascript:alert(1)",
        "file:///C:/Windows/notepad.exe",
        "cmd://calc",
        "http://[invalid-ipv6",
        "http://bad host.example/play",
        "https://bad|host.example/play",
        "https://example.com/%ZZ",
        "https://example.com/%2",
        "https://example.com:99999/play",
        "unknownscheme://launch/123",
    ):
        r = owner_client.post(
            f"/api/v1/nodes/{node['id']}/launch-targets",
            json={"target_type": "external_uri", "label": "Bad URI", "uri": bad_uri},
        )
        assert r.status_code == 422

    # Valid independent HTTPS, IPv6, and IDN web launch targets succeed
    good_web = owner_client.post(
        f"/api/v1/nodes/{node['id']}/launch-targets",
        json={
            "target_type": "external_uri",
            "label": "Web App",
            "uri": "https://example.com/play",
        },
    )
    assert good_web.status_code == 201
    good_id = good_web.json()["id"]
    assert good_web.json()["provider_plugin_id"] is None
    assert good_web.json()["available"] is True

    # Failed PATCH with malformed URI returns 422 and preserves existing URI untouched
    bad_patch = owner_client.patch(
        f"/api/v1/nodes/{node['id']}/launch-targets/{good_id}",
        json={"uri": "https://bad|host.example/%ZZ"},
    )
    assert bad_patch.status_code == 422
    refreshed_good = next(
        t
        for t in owner_client.get(f"/api/v1/nodes/{node['id']}/launch-targets").json()["items"]
        if t["id"] == good_id
    )
    assert refreshed_good["uri"] == "https://example.com/play"

    assert (
        owner_client.post(
            f"/api/v1/nodes/{node['id']}/launch-targets",
            json={"target_type": "external_uri", "label": "IPv6 App", "uri": "http://[::1]:8080/play"},
        ).status_code
        == 201
    )
    assert (
        owner_client.post(
            f"/api/v1/nodes/{node['id']}/launch-targets",
            json={"target_type": "external_uri", "label": "IDN App", "uri": "https://例子.测试/play"},
        ).status_code
        == 201
    )


def test_patch_default_selection_list_contract_and_non_exec_or_unattached_rejection(
    owner_client: TestClient, tmp_path: Path
) -> None:
    lib_dir = tmp_path / "tools"
    lib_dir.mkdir()
    (lib_dir / "game.exe").write_bytes(b"MZ-game")
    (lib_dir / "launcher.exe").write_bytes(b"MZ-launcher")
    (lib_dir / "readme.txt").write_text("hello", encoding="utf-8")
    (lib_dir / "unattached.exe").write_bytes(b"MZ-unattached")

    root = owner_client.post(
        "/api/v1/roots",
        json={"name": "ToolsRoot", "abs_path": str(lib_dir)},
    ).json()

    node1 = owner_client.post("/api/v1/nodes", json={"type_key": "item", "title": "Game One"}).json()
    node2 = owner_client.post("/api/v1/nodes", json={"type_key": "item", "title": "Game Two"}).json()

    res_game = owner_client.post(
        "/api/v1/resources/link",
        json={"root_id": root["id"], "rel_path": "game.exe", "node_id": node1["id"], "role": "primary"},
    ).json()
    res_launcher = owner_client.post(
        "/api/v1/resources/link",
        json={"root_id": root["id"], "rel_path": "launcher.exe", "node_id": node1["id"], "role": "attachment"},
    ).json()
    res_txt = owner_client.post(
        "/api/v1/resources/link",
        json={"root_id": root["id"], "rel_path": "readme.txt", "node_id": node1["id"], "role": "attachment"},
    ).json()
    res_unattached = owner_client.post(
        "/api/v1/resources/link",
        json={"root_id": root["id"], "rel_path": "unattached.exe", "node_id": node2["id"], "role": "primary"},
    ).json()

    # Non-executable linked resource and unattached executable must be rejected with exact codes
    r_non_exec = owner_client.post(
        f"/api/v1/nodes/{node1['id']}/launch-targets",
        json={"target_type": "linked_executable", "label": "Readme", "resource_id": res_txt["id"]},
    )
    assert r_non_exec.status_code == 422
    assert r_non_exec.json()["code"] == "NOT_EXECUTABLE_RESOURCE"

    r_unattached = owner_client.post(
        f"/api/v1/nodes/{node1['id']}/launch-targets",
        json={"target_type": "linked_executable", "label": "Foreign", "resource_id": res_unattached["id"]},
    )
    assert r_unattached.status_code == 422
    assert r_unattached.json()["code"] == "RESOURCE_NOT_ATTACHED"

    # Create two non-default targets on node1 and one on node2
    t1 = owner_client.post(
        f"/api/v1/nodes/{node1['id']}/launch-targets",
        json={"target_type": "linked_executable", "label": "Direct Game", "resource_id": res_game["id"]},
    ).json()
    t2 = owner_client.post(
        f"/api/v1/nodes/{node1['id']}/launch-targets",
        json={"target_type": "linked_executable", "label": "Mod Launcher", "resource_id": res_launcher["id"]},
    ).json()
    t_other = owner_client.post(
        f"/api/v1/nodes/{node2['id']}/launch-targets",
        json={"target_type": "linked_executable", "label": "Node2 Exe", "resource_id": res_unattached["id"]},
    ).json()

    # Select t1 via PATCH /api/v1/nodes/{id}, then switch to t2, verify GET launch-targets contract
    p1 = owner_client.patch(
        f"/api/v1/nodes/{node1['id']}", json={"default_launch_target_id": t1["id"]}
    )
    assert p1.status_code == 200
    assert p1.json()["default_launch_target_id"] == t1["id"]

    # Reject selecting another node's launch target (404), keeping t1 intact
    p_foreign = owner_client.patch(
        f"/api/v1/nodes/{node1['id']}", json={"default_launch_target_id": t_other["id"]}
    )
    assert p_foreign.status_code == 404
    assert owner_client.get(f"/api/v1/nodes/{node1['id']}").json()["default_launch_target_id"] == t1["id"]

    # Switch to t2 and verify GET /api/v1/nodes/{id}/launch-targets
    p2 = owner_client.patch(
        f"/api/v1/nodes/{node1['id']}", json={"default_launch_target_id": t2["id"]}
    )
    assert p2.status_code == 200
    lt_list = owner_client.get(f"/api/v1/nodes/{node1['id']}/launch-targets")
    assert lt_list.status_code == 200
    lt_body = lt_list.json()
    assert lt_body["default_launch_target_id"] == t2["id"]
    assert lt_body["effective_default"]["id"] == t2["id"]
    assert len(lt_body["items"]) == 2
    assert any(item["id"] == t2["id"] and item["is_default"] for item in lt_body["items"])

    # Clear default target via PATCH
    p_clear = owner_client.patch(
        f"/api/v1/nodes/{node1['id']}", json={"clear_default_launch_target": True}
    )
    assert p_clear.status_code == 200
    assert p_clear.json()["default_launch_target_id"] is None


def test_explicit_protocol_and_provider_https_default_track_provider_plugin_lifecycle(
    owner_client: TestClient,
) -> None:
    node = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "Stellaris"},
    ).json()

    # Create explicit Steam protocol launch target AND a provider-bound HTTPS target
    created = owner_client.post(
        f"/api/v1/nodes/{node['id']}/launch-targets",
        json={
            "target_type": "external_uri",
            "label": "通过 Steam 启动 Stellaris",
            "uri": "steam://rungameid/281990",
            "platform_key": "steam",
            "set_as_default": True,
        },
    )
    assert created.status_code == 201
    lt = created.json()
    assert lt["provider_plugin_id"] == "deerport.builtin.steam-local-importer"
    assert lt["available"] is True

    https_bound = owner_client.post(
        f"/api/v1/nodes/{node['id']}/launch-targets",
        json={
            "target_type": "external_uri",
            "label": "Steam Store Web",
            "uri": "https://store.steampowered.com/app/281990/",
            "platform_key": "steam",
            "provider_plugin_id": "deerport.builtin.steam-local-importer",
        },
    )
    assert https_bound.status_code == 201
    https_id = https_bound.json()["id"]

    # D-R1-8 & S3-R1-1: Disabling Steam plugin marks BOTH protocol & provider-bound HTTPS targets unavailable
    assert (
        owner_client.patch(
            "/api/v1/plugins/deerport.builtin.steam-local-importer",
            json={"enabled": False},
        ).status_code
        == 200
    )
    detail_disabled = owner_client.get(f"/api/v1/nodes/{node['id']}").json()
    assert detail_disabled["default_launch_target_id"] == lt["id"]
    assert detail_disabled["default_launch_target"]["available"] is False
    assert detail_disabled["default_launch_target"]["unavailable_reason"]
    https_after_disable = next(t for t in detail_disabled["launch_targets"] if t["id"] == https_id)
    assert https_after_disable["available"] is False

    # Re-enabling Steam plugin immediately restores available=True on both
    assert (
        owner_client.patch(
            "/api/v1/plugins/deerport.builtin.steam-local-importer",
            json={"enabled": True},
        ).status_code
        == 200
    )
    detail_reenabled = owner_client.get(f"/api/v1/nodes/{node['id']}").json()
    assert detail_reenabled["default_launch_target"]["available"] is True
    assert detail_reenabled["default_launch_target"]["unavailable_reason"] is None

    # S3-R2-1: Set provider-bound HTTPS target as default, PATCH label + same URI -> preserves binding
    assert (
        owner_client.patch(
            f"/api/v1/nodes/{node['id']}", json={"default_launch_target_id": https_id}
        ).status_code
        == 200
    )
    upd_https = owner_client.patch(
        f"/api/v1/nodes/{node['id']}/launch-targets/{https_id}",
        json={
            "label": "Steam Store Web Updated",
            "uri": "https://store.steampowered.com/app/281990/",
        },
    )
    assert upd_https.status_code == 200
    assert upd_https.json()["provider_plugin_id"] == "deerport.builtin.steam-local-importer"
    assert upd_https.json()["platform_key"] == "steam"
    # Disabling provider plugin now marks updated provider-bound HTTPS default unavailable
    assert (
        owner_client.patch(
            "/api/v1/plugins/deerport.builtin.steam-local-importer",
            json={"enabled": False},
        ).status_code
        == 200
    )
    https_default_disabled = owner_client.get(f"/api/v1/nodes/{node['id']}").json()
    assert https_default_disabled["default_launch_target_id"] == https_id
    assert https_default_disabled["default_launch_target"]["available"] is False
    assert https_default_disabled["default_launch_target"]["unavailable_reason"]
    # Re-enable Steam plugin so subsequent protocol update & cleanup work cleanly
    assert (
        owner_client.patch(
            "/api/v1/plugins/deerport.builtin.steam-local-importer",
            json={"enabled": True},
        ).status_code
        == 200
    )
    assert (
        owner_client.get(f"/api/v1/nodes/{node['id']}").json()["default_launch_target"]["available"]
        is True
    )

    # Restore lt as default, then update protocol target URI to an independent HTTPS URL -> drops old binding
    assert (
        owner_client.patch(
            f"/api/v1/nodes/{node['id']}", json={"default_launch_target_id": lt["id"]}
        ).status_code
        == 200
    )
    upd = owner_client.patch(
        f"/api/v1/nodes/{node['id']}/launch-targets/{lt['id']}",
        json={"label": "官网直达", "uri": "https://www.paradoxinteractive.com/"},
    )
    assert upd.status_code == 200
    assert upd.json()["label"] == "官网直达"
    assert upd.json()["provider_plugin_id"] is None
    assert upd.json()["platform_key"] is None
    assert (
        owner_client.delete(
            f"/api/v1/nodes/{node['id']}/launch-targets/{lt['id']}"
        ).status_code
        == 204
    )
    assert owner_client.get(f"/api/v1/nodes/{node['id']}").json()["default_launch_target_id"] is None
