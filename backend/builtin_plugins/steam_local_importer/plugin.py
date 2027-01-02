"""Built-in Steam Local Library & Offline librarycache Importer (zero outbound network required)."""

from __future__ import annotations

import datetime as dt
import fnmatch
import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from deerport.plugins.sdk import PluginContext

logger = logging.getLogger("deerport.plugins.steam_local_importer")

IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".ico", ".bmp"})

_VDF_TOKEN_RE = re.compile(r'"((?:\\.|[^"\\])*)"|(\{)|(\})')
_PURE_HASH_STEM_RE = re.compile(r"^[0-9a-f]{32,64}$", re.IGNORECASE)

# Semantic filename rules (case-insensitive stem match)
_LANDSCAPE_SEMANTIC_PRIMARY = frozenset({"library_header", "header"})
_LANDSCAPE_SEMANTIC_FALLBACK = frozenset({"library_hero"})
_PORTRAIT_SEMANTIC = frozenset({"library_capsule", "library_600x900", "library_600x900_2x"})
_ICON_SEMANTIC = frozenset({"icon"})
_EXCLUDED_SEMANTIC = frozenset({"library_hero_blur", "logo"})


def parse_vdf(text: str) -> dict[str, Any]:
    """Lightweight Valve KeyValues (VDF/ACF) parser supporting nested blocks and escaped strings."""
    cleaned_lines = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("//"):
            continue
        cleaned_lines.append(line)
    tokens: list[tuple[str, str]] = []
    for m in _VDF_TOKEN_RE.finditer("\n".join(cleaned_lines)):
        if m.group(1) is not None:
            val = m.group(1).replace("\\\\", "\\").replace('\\"', '"')
            tokens.append(("str", val))
        elif m.group(2) is not None:
            tokens.append(("{", "{"))
        elif m.group(3) is not None:
            tokens.append(("}", "}"))

    idx = 0

    def _parse_block() -> dict[str, Any]:
        nonlocal idx
        result: dict[str, Any] = {}
        while idx < len(tokens):
            kind, val = tokens[idx]
            if kind == "}":
                idx += 1
                break
            if kind != "str":
                idx += 1
                continue
            key = val
            idx += 1
            if idx >= len(tokens):
                break
            next_kind, next_val = tokens[idx]
            if next_kind == "{":
                idx += 1
                result[key] = _parse_block()
            elif next_kind == "str":
                idx += 1
                result[key] = next_val
            else:
                idx += 1
        return result

    return _parse_block()


def parse_appmanifest(path: Path) -> dict[str, Any] | None:
    """Parse a single Steam appmanifest_<appid>.acf file."""
    try:
        parsed = parse_vdf(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    state = parsed.get("AppState") if isinstance(parsed.get("AppState"), dict) else parsed
    if not isinstance(state, dict):
        return None
    appid = str(state.get("appid", "")).strip()
    name = str(state.get("name", "")).strip()
    if not appid.isdigit() or not name:
        return None
    try:
        size_bytes = int(state.get("SizeOnDisk", 0) or 0)
    except (TypeError, ValueError):
        size_bytes = 0
    return {
        "appid": appid,
        "name": name,
        "installdir": str(state.get("installdir", "")).strip(),
        "size_bytes": size_bytes,
        "last_updated": str(state.get("LastUpdated", "")).strip(),
        "last_played": str(state.get("LastPlayed", "")).strip(),
    }


@dataclass(frozen=True)
class _AssetCandidate:
    path: Path
    rel_key: str
    priority_tier: int  # 0 = semantic primary, 1 = semantic fallback, 2 = pure-hash dimension heuristic
    area: int


def _read_image_dimensions(path: Path) -> tuple[int, int] | None:
    try:
        with Image.open(path) as img:
            w, h = img.size
            if w > 0 and h > 0:
                return int(w), int(h)
    except Exception:
        return None
    return None


def _pick_best(candidates: list[_AssetCandidate]) -> Path | None:
    if not candidates:
        return None
    best = min(candidates, key=lambda c: (c.priority_tier, -c.area, c.rel_key))
    return best.path


def _safe_under_root(path: Path, root_real: Path) -> tuple[Path, str] | None:
    try:
        rp = path.resolve()
        if not rp.is_relative_to(root_real):
            return None
        return rp, rp.relative_to(root_real).as_posix()
    except OSError:
        return None


def build_flat_cache_index(cache_dir: Path | None, root_real: Path) -> dict[str, list[tuple[Path, str, str]]]:
    """Index top-level legacy flat cache files once per run: appid -> [(path, rel_key, suffix_stem)]."""
    index: dict[str, list[tuple[Path, str, str]]] = defaultdict(list)
    if cache_dir is None:
        return index
    try:
        children = sorted(cache_dir.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return index

    for child in children:
        name = child.name
        sep = name.find("_")
        if sep <= 0:
            continue
        appid = name[:sep]
        if not appid.isdigit():
            continue
        if child.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        safe = _safe_under_root(child, root_real)
        if safe is None or not safe[0].is_file():
            continue
        suffix_stem = child.stem[sep + 1 :].lower()
        index[appid].append((safe[0], safe[1], suffix_stem))
    return index


def discover_steam_visual_assets(
    cache_dir: Path | None,
    appid: str,
    root_real: Path,
    *,
    flat_index: dict[str, list[tuple[Path, str, str]]] | None = None,
) -> dict[str, Path | None]:
    """Two-tier deterministic offline recognizer for legacy flat, modern nested, and pure-hash caches."""
    out: dict[str, Path | None] = {
        "cover_landscape": None,
        "cover_portrait": None,
        "icon": None,
    }
    if cache_dir is None:
        return out

    landscape_cands: list[_AssetCandidate] = []
    portrait_cands: list[_AssetCandidate] = []
    icon_cands: list[_AssetCandidate] = []

    def _classify_semantic(stem_lower: str, p: Path, rel_key: str) -> bool:
        if stem_lower in _EXCLUDED_SEMANTIC:
            return True
        target_list: list[_AssetCandidate] | None = None
        tier = 0
        if stem_lower in _LANDSCAPE_SEMANTIC_PRIMARY:
            target_list = landscape_cands
            tier = 0
        elif stem_lower in _LANDSCAPE_SEMANTIC_FALLBACK:
            target_list = landscape_cands
            tier = 1
        elif stem_lower in _PORTRAIT_SEMANTIC:
            target_list = portrait_cands
            tier = 0
        elif stem_lower in _ICON_SEMANTIC:
            target_list = icon_cands
            tier = 0
        if target_list is None:
            return False

        # Validate image header before accepting semantic candidate (corrupt files are discarded)
        dims = _read_image_dimensions(p)
        if dims is None:
            return True
        target_list.append(_AssetCandidate(p, rel_key, tier, dims[0] * dims[1]))
        return True

    # 1. Legacy flat layout: librarycache/<appid>_<semantic>.<ext>
    flat_entries = (
        flat_index.get(appid, [])
        if flat_index is not None
        else build_flat_cache_index(cache_dir, root_real).get(appid, [])
    )
    for resolved_file, rel_key, suffix_stem in flat_entries:
        _classify_semantic(suffix_stem, resolved_file, rel_key)

    # 2. Modern Steam 2024+ per-appid directory: librarycache/<appid>/**/*
    app_dir = cache_dir / appid
    safe_app_dir = _safe_under_root(app_dir, root_real)
    if safe_app_dir is not None and safe_app_dir[0].is_dir():
        try:
            nested_paths = sorted(safe_app_dir[0].rglob("*"))
        except OSError:
            nested_paths = []
        for file_path in nested_paths:
            if file_path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            safe_file = _safe_under_root(file_path, root_real)
            if safe_file is None or not safe_file[0].is_file():
                continue
            resolved_file, rel_key = safe_file
            stem_lower = file_path.stem.lower()
            if _classify_semantic(stem_lower, resolved_file, rel_key):
                continue

            # Tier 2: Strictly pure hexadecimal content-hash filenames only (conservative fallback)
            if not _PURE_HASH_STEM_RE.fullmatch(file_path.stem):
                continue
            dims = _read_image_dimensions(resolved_file)
            if dims is None:
                continue
            w, h = dims
            ratio = w / h
            area = w * h
            max_side = max(w, h)
            if 0.9 <= ratio <= 1.1 and 16 <= max_side <= 256:
                icon_cands.append(_AssetCandidate(resolved_file, rel_key, 2, area))
            elif 0.55 <= ratio <= 0.80 and h >= 300:
                portrait_cands.append(_AssetCandidate(resolved_file, rel_key, 2, area))
            elif 1.6 <= ratio <= 2.6 and w >= 300:
                landscape_cands.append(_AssetCandidate(resolved_file, rel_key, 2, area))

    out["cover_landscape"] = _pick_best(landscape_cands)
    out["cover_portrait"] = _pick_best(portrait_cands)
    out["icon"] = _pick_best(icon_cands)
    return out


def _fmt_size(size_bytes: int) -> str:
    if size_bytes >= 1024**3:
        return f"{size_bytes / (1024**3):.2f} GB"
    return f"{size_bytes / (1024**2):.1f} MB"


def _fmt_ts(ts_str: str) -> str:
    try:
        ts = int(ts_str)
    except ValueError:
        return "暂无记录"
    if ts <= 0:
        return "暂无记录"
    return dt.datetime.fromtimestamp(ts, tz=dt.UTC).strftime("%Y-%m-%d")


def register(ctx: PluginContext) -> None:
    """Register the offline Steam library importer capability."""

    async def import_steam_library(params: dict[str, Any]) -> dict[str, Any]:
        root_id = str(params.get("root_id", "")).strip()
        if not root_id:
            raise ValueError("root_id is required")

        cfg = ctx.get_config()
        ignore_appids = {str(x).strip() for x in (cfg.get("ignore_appids") or ["228980"])}
        ignore_patterns = list(
            cfg.get("ignore_name_patterns")
            or ["Steamworks *", "Proton *", "Steam Linux Runtime*"]
        )
        import_to_vault = bool(
            params.get("import_assets_to_vault", cfg.get("import_assets_to_vault", False))
        )
        propose_missing = bool(
            params.get("propose_missing_visuals", cfg.get("propose_missing_visuals", True))
        )

        root_path = ctx.get_library_root_path(root_id)

        # Validate steamapps_dir strictly within whitelisted root_path
        steamapps_candidate = root_path / "steamapps"
        safe_steamapps = _safe_under_root(steamapps_candidate, root_path)
        if safe_steamapps is not None and safe_steamapps[0].is_dir():
            steamapps_dir = safe_steamapps[0]
        else:
            steamapps_dir = root_path

        # Validate cache_dir strictly within whitelisted root_path
        cache_dir: Path | None = None
        for cand in (root_path / "appcache" / "librarycache", root_path / "librarycache"):
            safe_cache = _safe_under_root(cand, root_path)
            if safe_cache is not None and safe_cache[0].is_dir():
                cache_dir = safe_cache[0]
                break

        flat_index = build_flat_cache_index(cache_dir, root_path)
        existing_index = ctx.list_external_ref_index(platform="steam")

        created_node_ids: list[str] = []
        proposed_updates: list[str] = []
        skipped_existing = 0
        skipped_filtered = 0

        def _register_asset(asset_path: Path | None, role: str) -> str | None:
            if asset_path is None:
                return None
            try:
                safe = _safe_under_root(asset_path, root_path)
                if safe is None or not safe[0].is_file():
                    return None
                rel_path = safe[1]
                if import_to_vault:
                    res = ctx.import_local_file_to_vault(
                        root_id=root_id, rel_path=rel_path, role=role
                    )
                else:
                    res = ctx.link_local_file(root_id=root_id, rel_path=rel_path, role=role)
                return str(res["id"])
            except Exception as exc:
                logger.warning("Skipping unreadable/unregistrable Steam asset %s: %s", asset_path, exc)
                return None

        try:
            manifest_candidates = sorted(steamapps_dir.glob("appmanifest_*.acf"))
        except OSError:
            manifest_candidates = []

        for manifest_file in manifest_candidates:
            safe_manifest = _safe_under_root(manifest_file, root_path)
            if safe_manifest is None or not safe_manifest[0].is_file():
                continue
            info = parse_appmanifest(safe_manifest[0])
            if info is None:
                continue
            appid = info["appid"]
            name = info["name"]

            if appid in ignore_appids or any(
                fnmatch.fnmatch(name, pat) for pat in ignore_patterns
            ):
                skipped_filtered += 1
                continue

            existing = existing_index.get(appid)
            if existing is not None:
                skipped_existing += 1
                needs_visual = propose_missing and (
                    not existing.get("cover_resource_id")
                    or not existing.get("cover_portrait_resource_id")
                    or not existing.get("icon_resource_id")
                )
                if needs_visual:
                    visuals = discover_steam_visual_assets(
                        cache_dir, appid, root_path, flat_index=flat_index
                    )
                    patch: dict[str, Any] = {}
                    if not existing.get("cover_resource_id") and visuals["cover_landscape"]:
                        res_id = _register_asset(visuals["cover_landscape"], "cover_landscape")
                        if res_id:
                            patch["cover_resource_id"] = res_id
                    if (
                        not existing.get("cover_portrait_resource_id")
                        and visuals["cover_portrait"]
                    ):
                        res_id = _register_asset(visuals["cover_portrait"], "cover_portrait")
                        if res_id:
                            patch["cover_portrait_resource_id"] = res_id
                    if not existing.get("icon_resource_id") and visuals["icon"]:
                        res_id = _register_asset(visuals["icon"], "icon")
                        if res_id:
                            patch["icon_resource_id"] = res_id
                    if patch:
                        prop = ctx.propose_node_update(
                            target_node_id=existing["id"],
                            payload=patch,
                            rationale=f"从本机 Steam librarycache 离线补齐缺失封面/图标 (AppID {appid})",
                        )
                        proposed_updates.append(prop["id"])
                continue

            visuals = discover_steam_visual_assets(
                cache_dir, appid, root_path, flat_index=flat_index
            )
            cover_land_id = _register_asset(visuals["cover_landscape"], "cover_landscape")
            cover_port_id = _register_asset(visuals["cover_portrait"], "cover_portrait")
            icon_id = _register_asset(visuals["icon"], "icon")

            store_url = f"https://store.steampowered.com/app/{appid}/"
            size_str = _fmt_size(info["size_bytes"])
            markdown_body = "\n".join(
                [
                    f"## {name}",
                    "",
                    f"- **平台**：Steam（AppID `{appid}`）",
                    f"- **商店页面**：{store_url}",
                    f"- **安装目录名**：`{info['installdir']}`",
                    f"- **磁盘占用**：约 {size_str}",
                    f"- **最近游玩日期（UTC）**：{_fmt_ts(info['last_played'])}",
                    f"- **清单更新日期（UTC）**：{_fmt_ts(info['last_updated'])}",
                ]
            )
            draft = ctx.create_inbox_node(
                type_key="item",
                title=name,
                summary=f"Steam 本地库离线导入游戏（AppID {appid}，占用 {size_str}）。",
                markdown_body=markdown_body,
                properties={
                    "category": "game",
                    "external_ref": {
                        "platform": "steam",
                        "id": appid,
                        "url": store_url,
                    },
                },
                cover_resource_id=cover_land_id,
                cover_portrait_resource_id=cover_port_id,
                icon_resource_id=icon_id,
                tags=["Steam", "steam-imported"],
            )
            created_node_ids.append(draft["id"])
            existing_index[appid] = {
                "id": draft["id"],
                "cover_resource_id": cover_land_id,
                "cover_portrait_resource_id": cover_port_id,
                "icon_resource_id": icon_id,
            }

        return {
            "root_id": root_id,
            "created_count": len(created_node_ids),
            "created_node_ids": created_node_ids,
            "skipped_existing": skipped_existing,
            "skipped_filtered": skipped_filtered,
            "proposed_visual_updates": proposed_updates,
            "import_assets_to_vault": import_to_vault,
        }

    ctx.register_importer("steam_library_importer", import_steam_library)
