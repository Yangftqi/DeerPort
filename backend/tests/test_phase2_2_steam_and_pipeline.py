"""Phase 2.2 tests: Steam offline importer (4 cache fixtures, idempotency, Vault) and EventBus anti-recursion."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from deerport.plugins.event_bus import EventBus


def _save_img(path: Path, size: tuple[int, int], color: tuple[int, int, int] = (90, 120, 200)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color=color).save(path)


def _write_acf(steamapps: Path, appid: str, name: str, installdir: str, size_bytes: int = 1024 * 1024 * 500) -> None:
    steamapps.mkdir(parents=True, exist_ok=True)
    content = f'''"AppState"
{{
    "appid"        "{appid}"
    "name"         "{name}"
    "installdir"   "{installdir}"
    "SizeOnDisk"   "{size_bytes}"
    "LastUpdated"  "1735689600"
    "LastPlayed"   "1735689600"
}}
'''
    (steamapps / f"appmanifest_{appid}.acf").write_text(content, encoding="utf-8")


def test_steam_offline_importer_all_four_cache_fixtures_and_idempotency(
    owner_client: TestClient, tmp_path: Path
):
    steam_dir = tmp_path / "Steam"
    steamapps = steam_dir / "steamapps"
    cache = steam_dir / "appcache" / "librarycache"

    # Fixture 1: Legacy flat layout (appid 1001)
    _write_acf(steamapps, "1001", "Legacy Flat Game", "LegacyFlat")
    _save_img(cache / "1001_header.jpg", (460, 215), (200, 50, 50))
    _save_img(cache / "1001_library_600x900.jpg", (600, 900), (50, 200, 50))
    _save_img(cache / "1001_icon.png", (32, 32), (50, 50, 200))

    # Fixture 2: Modern semantic subdir layout with excluded blur/logo (appid 1002)
    _write_acf(steamapps, "1002", "Modern Subdir Game", "ModernSubdir")
    _save_img(cache / "1002" / "aaa111" / "library_header.jpg", (920, 430), (100, 100, 100))
    _save_img(cache / "1002" / "bbb222" / "library_capsule.jpg", (600, 900), (120, 120, 120))
    _save_img(cache / "1002" / "ccc333" / "icon.png", (64, 64), (140, 140, 140))
    _save_img(cache / "1002" / "ddd444" / "library_hero_blur.jpg", (920, 430), (10, 10, 10))
    _save_img(cache / "1002" / "eee555" / "logo.png", (64, 64), (20, 20, 20))

    # Fixture 3: Pure content-hash filenames (Steam 2024+ style, appid 1003)
    _write_acf(steamapps, "1003", "Pure Hash Cache Game", "PureHash")
    _save_img(cache / "1003" / "addbe3b704b267060b4d5d7649cfb292de61bd70.jpg", (32, 32), (255, 0, 0))
    _save_img(cache / "1003" / "644bff2fcf3a104d1e022b53a7f9c8c58af91c8a.jpg", (600, 900), (0, 255, 0))
    _save_img(cache / "1003" / "88d319d95e4762c667668567b611ccbf50039a25.jpg", (460, 215), (0, 0, 255))

    # Fixture 4: Partial/missing assets (no cache images at all, appid 1004)
    _write_acf(steamapps, "1004", "No Cache Art Game", "NoCacheArt")

    # Filtered runtime entries (must be skipped)
    _write_acf(steamapps, "228980", "Steamworks Common Redistributables", "Steamworks Shared")
    _write_acf(steamapps, "1493710", "Proton Experimental", "Proton - Experimental")

    # Confirm plugin discovered cleanly
    plugins = owner_client.get("/api/v1/plugins").json()["items"]
    assert any(p["plugin_id"] == "deerport.builtin.steam-local-importer" for p in plugins)

    # Register Steam directory as whitelisted LibraryRoot
    root = owner_client.post(
        "/api/v1/roots", json={"name": "SteamOffline", "abs_path": str(steam_dir)}
    ).json()

    # Run offline importer
    run1 = owner_client.post(
        "/api/v1/plugins/deerport.builtin.steam-local-importer/importers/steam_library_importer/run",
        json={"params": {"root_id": root["id"]}},
    )
    assert run1.status_code == 200, run1.text
    res1 = run1.json()
    assert res1["created_count"] == 4
    assert res1["skipped_filtered"] == 2
    assert res1["skipped_existing"] == 0

    inbox = owner_client.get("/api/v1/nodes?lifecycle_state=inbox&page_size=50").json()["items"]
    by_title = {n["title"]: n for n in inbox}
    assert set(by_title) == {
        "Legacy Flat Game",
        "Modern Subdir Game",
        "Pure Hash Cache Game",
        "No Cache Art Game",
    }

    # Fixtures 1, 2, 3 must have all 3 distinct visual pointers bound
    for title in ("Legacy Flat Game", "Modern Subdir Game", "Pure Hash Cache Game"):
        node = by_title[title]
        assert node["cover_resource_id"] is not None, f"{title} missing landscape cover"
        assert node["cover_portrait_resource_id"] is not None, f"{title} missing portrait cover"
        assert node["icon_resource_id"] is not None, f"{title} missing icon"
        assert len(
            {
                node["cover_resource_id"],
                node["cover_portrait_resource_id"],
                node["icon_resource_id"],
            }
        ) == 3

    # Fixture 4 must still be imported with null visual slots
    no_art = by_title["No Cache Art Game"]
    assert no_art["cover_resource_id"] is None
    assert no_art["cover_portrait_resource_id"] is None
    assert no_art["icon_resource_id"] is None

    # Idempotency: second run creates 0 duplicates
    run2 = owner_client.post(
        "/api/v1/plugins/deerport.builtin.steam-local-importer/importers/steam_library_importer/run",
        json={"params": {"root_id": root["id"]}},
    ).json()
    assert run2["created_count"] == 0
    assert run2["skipped_existing"] == 4
    assert run2["proposed_visual_updates"] == []

    # Add newly cached cover + icon for Fixture 4 -> third run proposes visual update without mutating node
    _save_img(cache / "1004" / "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef.jpg", (64, 64), (200, 200, 0))
    _save_img(cache / "1004" / "hdr" / "library_header.jpg", (460, 215), (0, 200, 200))
    run3 = owner_client.post(
        "/api/v1/plugins/deerport.builtin.steam-local-importer/importers/steam_library_importer/run",
        json={"params": {"root_id": root["id"], "import_assets_to_vault": True}},
    ).json()
    assert run3["created_count"] == 0
    assert len(run3["proposed_visual_updates"]) == 1

    # Node still untouched before human approval
    before_approve = owner_client.get(f"/api/v1/nodes/{no_art['id']}").json()
    assert before_approve["cover_resource_id"] is None
    assert before_approve["icon_resource_id"] is None

    # Approve proposal -> visuals bound and stored in managed Vault
    prop_id = run3["proposed_visual_updates"][0]
    app = owner_client.post(f"/api/v1/proposals/{prop_id}/approve")
    assert app.status_code == 200, app.text
    after_approve = owner_client.get(f"/api/v1/nodes/{no_art['id']}").json()
    assert after_approve["cover_resource_id"] is not None
    assert after_approve["icon_resource_id"] is not None
    assert any(r["storage_mode"] == "managed" for r in after_approve["resources"])


@pytest.mark.asyncio
async def test_event_bus_anti_recursion_bounded_concurrency_and_isolation():
    bus = EventBus(max_concurrency=2, max_recursion_depth=3)
    call_count = 0

    async def recursive_pipeline_hook(payload: dict):
        nonlocal call_count
        call_count += 1
        # Re-emit same event with origin="pipeline" -> must be stopped by anti-recursion guard
        return await bus.publish_and_wait(
            "node.updated", {"node_id": payload["node_id"], "origin": "pipeline"}
        )

    async def failing_hook(_payload: dict):
        raise RuntimeError("boom in secondary hook")

    bus.subscribe("node.updated", recursive_pipeline_hook, plugin_id="p.loop", priority=10)
    bus.subscribe("node.updated", failing_hook, plugin_id="p.bad", priority=20)

    res = await bus.publish_and_wait("node.updated", {"node_id": "n-1", "origin": "user"})
    assert call_count == 1
    assert res[0]["status"] == "ok"
    assert res[0]["result"][0]["status"] == "skipped_recursion"
    assert res[1]["status"] == "error"
    assert len(bus.dead_letters) == 1

    # Bounded concurrency check via emit_background
    in_flight = 0
    max_seen = 0

    async def slow_hook(_payload: dict):
        nonlocal in_flight, max_seen
        in_flight += 1
        max_seen = max(max_seen, in_flight)
        await asyncio.sleep(0.03)
        in_flight -= 1

    bus.subscribe("batch.item", slow_hook, plugin_id="p.slow", priority=50)
    for i in range(6):
        bus.emit_background("batch.item", {"entity_id": str(i)})
    await bus.drain()
    assert max_seen <= 2


def test_explicit_scraper_endpoint_invokes_registered_scraper(owner_client: TestClient):
    kernel = owner_client.app.state.container.plugin_kernel
    loaded = next(iter(kernel._plugins.values()))
    loaded.capabilities.setdefault("scraper", {})["mock_scraper"] = lambda params: {
        "candidates": [{"title": params.get("query", ""), "source": "mock"}]
    }

    resp = owner_client.post(
        f"/api/v1/plugins/{loaded.manifest.plugin_id}/scrapers/mock_scraper/run",
        json={"params": {"query": "RimWorld"}},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["candidates"][0]["title"] == "RimWorld"


def test_steam_importer_corrupt_asset_fallback_hash_only_tier2_and_symlink_guard(
    owner_client: TestClient, tmp_path: Path, monkeypatch
):
    steam_dir = tmp_path / "SteamEdge"
    steamapps = steam_dir / "steamapps"
    cache = steam_dir / "appcache" / "librarycache"

    # Case A (appid 2001): Corrupt semantic header.jpg + valid 40-hex hash landscape cover
    _write_acf(steamapps, "2001", "Corrupt Header Fallback", "CorruptFallback")
    corrupt_hdr = cache / "2001" / "header.jpg"
    corrupt_hdr.parent.mkdir(parents=True, exist_ok=True)
    corrupt_hdr.write_bytes(b"not-a-valid-jpeg-header")
    _save_img(
        cache / "2001" / "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.jpg",
        (460, 215),
        (10, 150, 240),
    )

    # Case B (appid 2002): Non-hash ordinary filenames (screenshot.jpg 1920x1080 & promo.png 64x64) -> MUST NOT match Tier 2
    _write_acf(steamapps, "2002", "Ordinary Images Only", "OrdinaryOnly")
    _save_img(cache / "2002" / "screenshot.jpg", (1920, 1080), (200, 100, 50))
    _save_img(cache / "2002" / "promo_square.png", (64, 64), (50, 100, 200))

    # Case C (appid 2003): Mixed ordinary screenshot + valid 40-hex hash cover -> hash wins, screenshot ignored
    _write_acf(steamapps, "2003", "Mixed Hash And Ordinary", "MixedHash")
    _save_img(cache / "2003" / "screenshot.jpg", (1920, 1080), (200, 100, 50))
    valid_hash_cover = cache / "2003" / "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.jpg"
    _save_img(valid_hash_cover, (460, 215), (40, 200, 80))

    # Case D (outside whitelist): Try symlinked ACF pointing outside steam_dir if OS permits symlinks
    outside_dir = tmp_path / "OutsideSecret"
    outside_dir.mkdir()
    outside_acf = outside_dir / "appmanifest_9999.acf"
    _write_acf(outside_dir, "9999", "Escaped Secret Game", "Escaped")
    try:
        (steamapps / "appmanifest_9999.acf").symlink_to(outside_acf)
        symlink_created = True
    except OSError:
        symlink_created = False

    root = owner_client.post(
        "/api/v1/roots", json={"name": "SteamEdgeRoot", "abs_path": str(steam_dir)}
    ).json()

    run = owner_client.post(
        "/api/v1/plugins/deerport.builtin.steam-local-importer/importers/steam_library_importer/run",
        json={"params": {"root_id": root["id"]}},
    )
    assert run.status_code == 200, run.text
    assert run.json()["created_count"] == 3

    inbox = owner_client.get("/api/v1/nodes?lifecycle_state=inbox&page_size=50").json()["items"]
    by_title = {n["title"]: n for n in inbox}
    if symlink_created:
        assert "Escaped Secret Game" not in by_title

    # Case A: fell back cleanly to valid hash cover despite corrupt semantic header.jpg
    assert by_title["Corrupt Header Fallback"]["cover_resource_id"] is not None

    # Case B: ordinary non-hash images degraded gracefully to null without blocking draft creation
    assert by_title["Ordinary Images Only"]["cover_resource_id"] is None
    assert by_title["Ordinary Images Only"]["icon_resource_id"] is None

    # Case C: selected hash cover, not screenshot.jpg
    c_detail = owner_client.get(f"/api/v1/nodes/{by_title['Mixed Hash And Ordinary']['id']}").json()
    assert c_detail["cover_resource_id"] is not None
    cov_res = next(r for r in c_detail["resources"] if r["id"] == c_detail["cover_resource_id"])
    assert cov_res["display_name"] == valid_hash_cover.name

    # Case E: Asset registration failure must still degrade to null and create draft
    _write_acf(steamapps, "2004", "Registration Failure Resilient", "RegFail")
    _save_img(cache / "2004" / "header.jpg", (460, 215), (90, 90, 90))
    storage_svc = owner_client.app.state.container.storage_service
    orig_link = storage_svc.link_local_file

    def _boom_link(*args, **kwargs):
        raise OSError("Simulated transient disk failure during asset link")

    monkeypatch.setattr(storage_svc, "link_local_file", _boom_link)
    try:
        run_fail = owner_client.post(
            "/api/v1/plugins/deerport.builtin.steam-local-importer/importers/steam_library_importer/run",
            json={"params": {"root_id": root["id"]}},
        )
    finally:
        monkeypatch.setattr(storage_svc, "link_local_file", orig_link)
    assert run_fail.status_code == 200, run_fail.text
    assert run_fail.json()["created_count"] == 1
    created_e = owner_client.get(
        f"/api/v1/nodes/{run_fail.json()['created_node_ids'][0]}"
    ).json()
    assert created_e["title"] == "Registration Failure Resilient"
    assert created_e["cover_resource_id"] is None
