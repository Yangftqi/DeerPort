"""Phase 3.0b tests: plugin categories, declarative runtime, Host SDK, and Steam decoupling."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from deerport.plugins.manifest import PluginManifest


def test_steam_platform_registry_decoupled_and_toggled_dynamically(
    owner_client: TestClient,
) -> None:
    # 1. Built-in plugins declare categories and Steam provides its platform_spec via plugin manifest
    plugins_resp = owner_client.get("/api/v1/plugins")
    assert plugins_resp.status_code == 200
    plugins = plugins_resp.json()["items"]
    by_id = {p["plugin_id"]: p for p in plugins}
    assert "external_library" in by_id["deerport.builtin.steam-local-importer"]["categories"]
    assert "launch_provider" in by_id["deerport.builtin.steam-local-importer"]["categories"]
    assert "media_adapter" in by_id["deerport.builtin.local-media-kit"]["categories"]

    # Category filter works on GET /api/v1/plugins?category=...
    launch_plugins = owner_client.get("/api/v1/plugins?category=launch_provider").json()["items"]
    assert [p["plugin_id"] for p in launch_plugins] == ["deerport.builtin.steam-local-importer"]

    # 2. Active platforms registry exposes Steam while Steam plugin is enabled
    platforms = owner_client.get("/api/v1/plugins/platforms").json()["items"]
    steam = next((p for p in platforms if p["platform_key"] == "steam"), None)
    assert steam is not None
    assert steam["provider_plugin_id"] == "deerport.builtin.steam-local-importer"
    assert steam["allowed_schemes"] == ["steam"]

    # 3. Disabling Steam plugin immediately removes Steam from platform registry
    off = owner_client.patch(
        "/api/v1/plugins/deerport.builtin.steam-local-importer",
        json={"enabled": False},
    )
    assert off.status_code == 200
    assert off.json()["enabled"] is False
    platforms_after_disable = owner_client.get("/api/v1/plugins/platforms").json()["items"]
    assert all(p["platform_key"] != "steam" for p in platforms_after_disable)

    # 4. Re-enabling Steam plugin immediately restores it
    on = owner_client.patch(
        "/api/v1/plugins/deerport.builtin.steam-local-importer",
        json={"enabled": True},
    )
    assert on.status_code == 200
    platforms_restored = owner_client.get("/api/v1/plugins/platforms").json()["items"]
    assert any(p["platform_key"] == "steam" for p in platforms_restored)


def test_manifest_rejects_dangerous_schemes_and_supports_declarative_plugins(
    tmp_path: Path,
) -> None:
    # Dangerous URI schemes must be rejected at manifest validation time
    for bad_scheme in ("javascript", "file", "data", "cmd"):
        with pytest.raises(ValueError):
            PluginManifest.model_validate(
                {
                    "plugin_id": "test.bad.scheme",
                    "name": "Bad Scheme",
                    "version": "1.0.0",
                    "runtime": "declarative",
                    "categories": ["launch_provider"],
                    "platform_specs": [
                        {
                            "platform_key": "bad",
                            "display_name": "Bad",
                            "allowed_schemes": [bad_scheme],
                        }
                    ],
                }
            )

    # Declarative plugins must NOT declare an executable entrypoint
    with pytest.raises(ValueError):
        PluginManifest.model_validate(
            {
                "plugin_id": "test.decl.bad",
                "name": "Bad Decl",
                "version": "1.0.0",
                "runtime": "declarative",
                "entrypoint": "plugin:register",
            }
        )

    # Valid declarative appearance/platform plugin parses cleanly without entrypoint
    ok_manifest = PluginManifest.model_validate(
        {
            "plugin_id": "community.gog-adapter",
            "name": "GOG Adapter",
            "version": "1.0.0",
            "runtime": "declarative",
            "categories": ["launch_provider"],
            "platform_specs": [
                {
                    "platform_key": "gog",
                    "display_name": "GOG Galaxy",
                    "allowed_schemes": ["goggalaxy"],
                    "launch_uri_template": "goggalaxy://openGameView/{id}",
                    "store_url_template": "https://www.gog.com/game/{id}",
                    "id_pattern": "^[0-9]+$",
                    "launch_label": "通过 GOG 启动",
                }
            ],
        }
    )
    assert ok_manifest.entrypoint is None
    assert ok_manifest.runtime == "declarative"
    assert json.loads(ok_manifest.model_dump_json())["categories"] == ["launch_provider"]
