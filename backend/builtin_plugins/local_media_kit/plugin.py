"""Built-in reference plugin: Local directory scanner (importer) + Basic media adapter (hook)."""

from __future__ import annotations

import fnmatch
from pathlib import Path
from typing import Any

from PIL import Image

from deerport.plugins.sdk import PluginContext


def _is_ignored(filename: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(filename, pat) for pat in patterns)


def _infer_media_kind(mime_type: str) -> str:
    if mime_type.startswith("image/"):
        return "image"
    if mime_type.startswith("video/"):
        return "video"
    if mime_type.startswith("audio/"):
        return "audio"
    if mime_type == "application/pdf":
        return "ebook"
    return "archive"


def register(ctx: PluginContext) -> None:
    """Register local_dir_scanner importer and basic_media_adapter capabilities."""

    async def scan_local_root(params: dict[str, Any]) -> dict[str, Any]:
        root_id = str(params.get("root_id", "")).strip()
        if not root_id:
            raise ValueError("root_id is required")
        sub_path = str(params.get("rel_path", "")).strip()

        cfg = ctx.get_config()
        ignore_patterns = list(cfg.get("ignore_patterns") or [".DS_Store", "Thumbs.db", "*.tmp"])
        max_files = int(cfg.get("max_files_per_scan") or 200)

        root_path = ctx.get_library_root_path(root_id)
        scan_base = (root_path / sub_path).resolve() if sub_path else root_path
        if not scan_base.is_relative_to(root_path) or not scan_base.is_dir():
            raise ValueError("Invalid scan directory inside library root")

        scanned = 0
        skipped = 0
        created_nodes: list[str] = []
        linked_resources: list[str] = []

        for file_path in sorted(scan_base.rglob("*")):
            if scanned >= max_files:
                break
            if not file_path.is_file():
                continue
            resolved_file = file_path.resolve()
            if not resolved_file.is_relative_to(root_path):
                continue
            if _is_ignored(file_path.name, ignore_patterns):
                continue

            rel_path = resolved_file.relative_to(root_path).as_posix()

            # Idempotency check: skip files already linked and attached to any node
            existing = ctx.find_linked_resource(root_id=root_id, rel_path=rel_path)
            if existing is not None and existing.get("attached_node_count", 0) > 0:
                skipped += 1
                continue

            title = file_path.stem or file_path.name
            draft_node, resource = ctx.create_inbox_draft_for_linked_file(
                root_id=root_id,
                rel_path=rel_path,
                type_key="media",
                title=title,
                summary=f"Auto-scanned from library root ({rel_path})",
                tags=["auto-scanned"],
                role="primary",
            )
            created_nodes.append(draft_node["id"])
            linked_resources.append(resource["id"])
            await ctx.emit(
                "resource.created",
                {
                    "resource_id": resource["id"],
                    "node_id": draft_node["id"],
                    "source": "scanner",
                    "storage_mode": "linked",
                },
            )
            scanned += 1

        return {
            "root_id": root_id,
            "scanned_count": scanned,
            "skipped_count": skipped,
            "created_node_ids": created_nodes,
            "linked_resource_ids": linked_resources,
        }

    ctx.register_importer("local_dir_scanner", scan_local_root)
    ctx.register_adapter("basic_media_adapter", extract_basic_metadata)


def extract_basic_metadata(
    ctx: PluginContext, resource_id: str
) -> dict[str, Any]:
    """Extract safe basic metadata and optional image thumbnail for a resource."""
    res, abs_path = ctx.resolve_resource_path(resource_id)
    cfg = ctx.get_config()
    auto_thumb = bool(cfg.get("auto_extract_thumbnail", True))

    display_name = str(res.get("display_name") or abs_path.name)
    ext = (Path(display_name).suffix or abs_path.suffix).lower()

    meta: dict[str, Any] = {
        "extension": ext,
        "media_kind": _infer_media_kind(res.get("mime_type", "")),
        "extractor": "deerport.builtin.local-media-kit",
    }
    thumb_rel: str | None = None

    try:
        mime = res.get("mime_type", "")
        if mime.startswith("image/"):
            with Image.open(abs_path) as img:
                meta["width"] = img.width
                meta["height"] = img.height
                meta["image_format"] = img.format
                if auto_thumb:
                    thumb = img.copy()
                    thumb.thumbnail((480, 480))
                    if thumb.mode not in ("RGB", "L"):
                        thumb = thumb.convert("RGB")
                    thumb_name = f"{res['id']}.jpg"
                    thumb_path = ctx.get_thumbs_dir() / thumb_name
                    thumb_path.parent.mkdir(parents=True, exist_ok=True)
                    thumb.save(thumb_path, format="JPEG", quality=82)
                    thumb_rel = thumb_name
        elif mime.startswith("text/") or ext in (".md", ".txt", ".json"):
            sample = abs_path.read_text(encoding="utf-8", errors="ignore")[:100_000]
            meta["line_count"] = sample.count("\n") + (1 if sample else 0)
            meta["char_count"] = len(sample)
    except Exception as exc:
        meta["parse_status"] = "partial_error"
        meta["parse_error"] = str(exc)

    return ctx.update_resource_metadata(
        resource_id, parsed_metadata=meta, thumbnail_rel_path=thumb_rel
    )


async def on_resource_created(ctx: PluginContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Event hook triggered when a resource is uploaded or linked.

    Performs optional metadata & thumbnail extraction (mandatory standalone inbox staging
    is handled atomically by StorageService so plugin failures never break uploads).
    """
    resource_id = payload.get("resource_id")
    if not resource_id:
        return {"skipped": True}
    rid = str(resource_id)
    updated = extract_basic_metadata(ctx, rid)
    return {
        "resource_id": rid,
        "parsed_metadata": updated.get("parsed_metadata"),
    }
