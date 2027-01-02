"""Dual-mode storage service: linked (Library Roots whitelist) + managed (Vault dedup), streaming, safe trash."""

from __future__ import annotations

import ipaddress
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from deerport.config import Settings
from deerport.domain.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    SecurityBoundaryError,
    ValidationError,
)
from deerport.infra.filesystem import (
    commit_temp_to_vault_cas,
    compute_sha256_file,
    guess_mime_type,
    move_to_safe_trash,
    open_path_on_host,
    prepare_host_open_preview_copy,
    resolve_safe_path_under_root,
    stream_upload_to_temp,
)
from deerport.infra.models import (
    AuditLog,
    LibraryRoot,
    Node,
    NodeLaunchTarget,
    NodeResource,
    Resource,
)
from deerport.services.node_service import NodeService
from deerport.services.text_preview import MAX_PREVIEW_BYTES, read_safe_text_preview

_ROLE_TO_VISUAL_FIELD: dict[str, str] = {
    "cover_landscape": "cover_resource_id",
    "cover_portrait": "cover_portrait_resource_id",
    "icon": "icon_resource_id",
}


def _serialize_dt(value: Any) -> str | None:
    if value is None:
        return None
    iso = value.isoformat()
    return iso[:-6] + "Z" if iso.endswith("+00:00") else iso


EXECUTABLE_EXTENSIONS = frozenset(
    {
        ".exe",
        ".bat",
        ".cmd",
        ".com",
        ".scr",
        ".ps1",
        ".msi",
        ".msp",
        ".msc",
        ".lnk",
        ".pif",
        ".hta",
        ".vbs",
        ".vbe",
        ".wsf",
        ".wsh",
        ".jar",
        ".sh",
        ".appimage",
        ".command",
    }
)


def is_executable_resource_name(display_name: str, normalized_rel_path: str = "") -> bool:
    return (
        Path(display_name).suffix.lower() in EXECUTABLE_EXTENSIONS
        or Path(normalized_rel_path).suffix.lower() in EXECUTABLE_EXTENSIONS
    )


def _is_executable_filename(name: str) -> bool:
    return Path(name).suffix.lower() in EXECUTABLE_EXTENSIONS


def is_loopback_ip(client_ip: str | None) -> bool:
    if not client_ip:
        return False
    if client_ip in ("testclient", "localhost"):
        return True
    try:
        return ipaddress.ip_address(client_ip).is_loopback
    except ValueError:
        return False


class StorageService:
    """Manages Library Roots, dual-mode Resources, streaming resolution, and safe deletion."""

    def __init__(self, settings: Settings, node_service: NodeService | None = None) -> None:
        self.settings = settings
        self.node_service = node_service or NodeService()
        self.settings.ensure_directories()

    # --- Library Roots ---

    def list_roots(self, session: Session) -> list[dict[str, Any]]:
        rows = session.scalars(select(LibraryRoot).order_by(LibraryRoot.name.asc())).all()
        return [self.serialize_root(r) for r in rows]

    def add_root(self, session: Session, *, name: str, abs_path: str) -> dict[str, Any]:
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValidationError("Library root name must not be empty")
        resolved = Path(abs_path).expanduser().resolve()
        if not resolved.exists() or not resolved.is_dir():
            raise ValidationError(f"Directory does not exist: {abs_path}")

        existing = session.scalars(
            select(LibraryRoot).where(
                (LibraryRoot.name == cleaned_name) | (LibraryRoot.abs_path == str(resolved))
            )
        ).first()
        if existing is not None:
            raise ConflictError("A library root with the same name or path already exists")

        row = LibraryRoot(name=cleaned_name, abs_path=str(resolved), enabled=True)
        session.add(row)
        session.commit()
        session.refresh(row)
        return self.serialize_root(row)

    def delete_root(self, session: Session, root_id: str) -> None:
        row = session.get(LibraryRoot, root_id)
        if row is None:
            raise NotFoundError(f"Library root '{root_id}' not found")
        session.delete(row)
        session.commit()

    def browse_root(
        self,
        session: Session,
        root_id: str,
        rel_path: str = "",
        *,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        root = self._get_enabled_root(session, root_id)
        target_dir, norm_rel = resolve_safe_path_under_root(Path(root.abs_path), rel_path)
        if not target_dir.is_dir():
            raise ValidationError("Target path is not a directory")

        capped_limit = min(max(int(limit), 1), 500)
        safe_offset = max(int(offset), 0)
        entries: list[dict[str, Any]] = []
        root_real = Path(root.abs_path).resolve()
        total_entries = 0
        for child in sorted(target_dir.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            try:
                child_real = child.resolve()
                if not child_real.is_relative_to(root_real):
                    continue  # Never list symlinks escaping the root whitelist
                idx = total_entries
                total_entries += 1
                if idx < safe_offset or len(entries) >= capped_limit:
                    continue
                child_rel = child_real.relative_to(root_real).as_posix()
                stat = child_real.stat()
                entries.append(
                    {
                        "name": child.name,
                        "rel_path": child_rel,
                        "is_dir": child_real.is_dir(),
                        "size_bytes": 0 if child_real.is_dir() else stat.st_size,
                        "mime_type": None if child_real.is_dir() else guess_mime_type(child.name),
                    }
                )
            except OSError:
                continue

        truncated = safe_offset + len(entries) < total_entries
        return {
            "root_id": root.id,
            "root_name": root.name,
            "rel_path": norm_rel,
            "entries": entries,
            "offset": safe_offset,
            "next_offset": safe_offset + len(entries) if truncated else None,
            "total_entries": total_entries,
            "truncated": truncated,
        }

    def serialize_root(self, row: LibraryRoot) -> dict[str, Any]:
        path_exists = Path(row.abs_path).exists()
        return {
            "id": row.id,
            "name": row.name,
            "enabled": row.enabled,
            "online": path_exists,
            "created_at_utc": _serialize_dt(row.created_at_utc),
        }

    def _get_enabled_root(self, session: Session, root_id: str) -> LibraryRoot:
        root = session.get(LibraryRoot, root_id)
        if root is None:
            raise NotFoundError(f"Library root '{root_id}' not found")
        if not root.enabled:
            raise ForbiddenError(f"Library root '{root.name}' is disabled")
        return root

    def read_local_text_preview(
        self,
        session: Session,
        *,
        root_id: str,
        rel_path: str,
        max_bytes: int = MAX_PREVIEW_BYTES,
        encoding: str | None = None,
    ) -> dict[str, Any]:
        """Safely read and sanitize a bounded text preview under an enabled LibraryRoot."""
        root = self._get_enabled_root(session, root_id)
        all_roots = session.scalars(select(LibraryRoot)).all()
        redact_paths = [Path(r.abs_path) for r in all_roots if r.abs_path] + [
            self.settings.resolved_data_dir(),
            self.settings.resolved_vault_dir(),
        ]
        return read_safe_text_preview(
            root_id=root.id,
            root_abs_path=Path(root.abs_path),
            rel_path=rel_path,
            max_bytes=max_bytes,
            encoding=encoding,
            host_paths_to_redact=redact_paths,
        )

    def _apply_auto_bind_visual(
        self,
        session: Session,
        *,
        node_id: str,
        resource: Resource,
        role: str,
        auto_bind_visual: bool,
        overwrite_visual: bool,
    ) -> str | None:
        if not auto_bind_visual:
            return None
        field = _ROLE_TO_VISUAL_FIELD.get(role)
        if not field:
            return None
        if not (resource.mime_type or "").lower().startswith("image/"):
            return None
        node = session.get(Node, node_id)
        if node is None:
            return None
        current_val = getattr(node, field, None)
        if current_val is None or overwrite_visual:
            setattr(node, field, resource.id)
            return role
        return None

    # --- Linked & Managed Resources ---

    def link_local_file(
        self,
        session: Session,
        *,
        root_id: str,
        rel_path: str,
        node_id: str | None = None,
        role: str = "primary",
        auto_bind_visual: bool = True,
        overwrite_visual: bool = False,
        commit: bool = True,
    ) -> dict[str, Any]:
        root = self._get_enabled_root(session, root_id)
        abs_file, norm_rel = resolve_safe_path_under_root(Path(root.abs_path), rel_path)
        if not abs_file.exists() or not abs_file.is_file():
            raise NotFoundError(f"File not found inside library root: {rel_path}")

        existing = session.scalars(
            select(Resource).where(
                Resource.storage_mode == "linked",
                Resource.root_id == root.id,
                Resource.normalized_rel_path == norm_rel,
            )
        ).first()

        if existing is None:
            sha_hex = compute_sha256_file(abs_file)
            stat = abs_file.stat()
            resource = Resource(
                storage_mode="linked",
                root_id=root.id,
                normalized_rel_path=norm_rel,
                display_name=abs_file.name,
                sha256=sha_hex,
                mime_type=guess_mime_type(abs_file.name),
                size_bytes=stat.st_size,
                availability="available",
                parsed_metadata_json={},
            )
            session.add(resource)
            session.flush()
        else:
            existing.availability = "available"
            existing.size_bytes = abs_file.stat().st_size
            resource = existing

        bound_visual_slot: str | None = None
        if node_id:
            self._attach_resource_internal(session, node_id, resource.id, role=role)
            bound_visual_slot = self._apply_auto_bind_visual(
                session,
                node_id=node_id,
                resource=resource,
                role=role,
                auto_bind_visual=auto_bind_visual,
                overwrite_visual=overwrite_visual,
            )

        if commit:
            session.commit()
            session.refresh(resource)
        else:
            session.flush()
        data = self.serialize_resource(resource)
        data["bound_visual_slot"] = bound_visual_slot
        return data

    def find_linked_resource(
        self, session: Session, *, root_id: str, rel_path: str
    ) -> dict[str, Any] | None:
        """Find an existing linked Resource by (root_id, normalized_rel_path) with attached node count."""
        root = self._get_enabled_root(session, root_id)
        _, norm_rel = resolve_safe_path_under_root(Path(root.abs_path), rel_path)
        existing = session.scalars(
            select(Resource).where(
                Resource.storage_mode == "linked",
                Resource.root_id == root.id,
                Resource.normalized_rel_path == norm_rel,
            )
        ).first()
        if existing is None:
            return None
        data = self.serialize_resource(existing)
        data["attached_node_count"] = self.get_resource_node_count(session, existing.id)
        return data

    def get_resource_node_count(self, session: Session, resource_id: str) -> int:
        return int(
            session.scalar(
                select(func.count())
                .select_from(NodeResource)
                .where(NodeResource.resource_id == resource_id)
            )
            or 0
        )

    def upload_managed_file(
        self,
        session: Session,
        *,
        file_stream: Any,
        filename: str,
        content_type: str | None = None,
        node_id: str | None = None,
        role: str = "primary",
        auto_bind_visual: bool = True,
        overwrite_visual: bool = False,
        auto_stage_inbox: bool = True,
        actor_type: str = "user",
        actor_id: str = "owner",
    ) -> dict[str, Any]:
        safe_name = Path(filename or "upload.bin").name
        vault_dir = self.settings.resolved_vault_dir()
        tmp_path, sha_hex, size_bytes = stream_upload_to_temp(
            vault_dir, file_stream, max_bytes=self.settings.max_upload_bytes
        )

        created_cas_path: Path | None = None
        try:
            # Check DB for existing managed resource with identical SHA-256 BEFORE placing physical blob
            existing = session.scalars(
                select(Resource).where(
                    Resource.storage_mode == "managed",
                    Resource.sha256 == sha_hex,
                )
            ).first()

            deduplicated = False
            if existing is not None:
                existing_file, _ = resolve_safe_path_under_root(
                    vault_dir, existing.normalized_rel_path
                )
                if existing_file.exists():
                    # Reuse existing physical file regardless of extension; discard temp copy
                    tmp_path.unlink(missing_ok=True)
                else:
                    rel_path, final_path, created_new = commit_temp_to_vault_cas(
                        vault_dir, tmp_path, sha_hex
                    )
                    if created_new:
                        created_cas_path = final_path
                    existing.normalized_rel_path = rel_path
                resource = existing
                resource.availability = "available"
                deduplicated = True
            else:
                rel_path, final_path, created_new = commit_temp_to_vault_cas(
                    vault_dir, tmp_path, sha_hex
                )
                if created_new:
                    created_cas_path = final_path
                mime = (
                    content_type
                    if content_type and content_type != "application/octet-stream"
                    else guess_mime_type(safe_name)
                )
                resource = Resource(
                    storage_mode="managed",
                    root_id=None,
                    normalized_rel_path=rel_path,
                    display_name=safe_name,
                    sha256=sha_hex,
                    mime_type=mime,
                    size_bytes=size_bytes,
                    availability="available",
                    parsed_metadata_json={},
                )
                session.add(resource)
                session.flush()

            inbox_node_id: str | None = None
            bound_visual_slot: str | None = None
            if node_id:
                self._attach_resource_internal(session, node_id, resource.id, role=role)
                bound_visual_slot = self._apply_auto_bind_visual(
                    session,
                    node_id=node_id,
                    resource=resource,
                    role=role,
                    auto_bind_visual=auto_bind_visual,
                    overwrite_visual=overwrite_visual,
                )
            elif auto_stage_inbox and self.get_resource_node_count(session, resource.id) == 0:
                # Atomically stage standalone upload into Inbox within the SAME DB transaction
                title = Path(safe_name).stem or safe_name
                is_image = (resource.mime_type or "").startswith("image/")
                draft = self.node_service.create_node(
                    session,
                    type_key="media",
                    title=title,
                    summary=f"Uploaded file ({safe_name})",
                    lifecycle_state="inbox",
                    cover_resource_id=resource.id if is_image else None,
                    tags=["uploaded"],
                    actor_type=actor_type,
                    actor_id=actor_id,
                    commit=False,
                )
                self._attach_resource_internal(session, draft["id"], resource.id, role="primary")
                inbox_node_id = draft["id"]

            session.commit()
            session.refresh(resource)
            data = self.serialize_resource(resource)
            data["deduplicated"] = deduplicated
            data["bound_visual_slot"] = bound_visual_slot
            if inbox_node_id is not None:
                data["inbox_node_id"] = inbox_node_id
            return data
        except Exception:
            session.rollback()
            tmp_path.unlink(missing_ok=True)
            if created_cas_path is not None:
                # Only remove newly created CAS blob if no committed DB row references it
                remaining = int(
                    session.scalar(
                        select(func.count())
                        .select_from(Resource)
                        .where(Resource.sha256 == sha_hex)
                    )
                    or 0
                )
                if remaining == 0:
                    created_cas_path.unlink(missing_ok=True)
            raise

    def _attach_resource_internal(
        self, session: Session, node_id: str, resource_id: str, *, role: str = "primary"
    ) -> None:
        if session.get(Node, node_id) is None:
            raise NotFoundError(f"Node '{node_id}' not found")
        if session.get(Resource, resource_id) is None:
            raise NotFoundError(f"Resource '{resource_id}' not found")
        existing = session.get(NodeResource, (node_id, resource_id))
        if existing is None:
            count = int(
                session.scalar(
                    select(func.count())
                    .select_from(NodeResource)
                    .where(NodeResource.node_id == node_id)
                )
                or 0
            )
            session.add(
                NodeResource(
                    node_id=node_id,
                    resource_id=resource_id,
                    role=role,
                    sort_order=count,
                )
            )
        else:
            existing.role = role

    def attach_resource(
        self, session: Session, *, node_id: str, resource_id: str, role: str = "primary"
    ) -> dict[str, Any]:
        self._attach_resource_internal(session, node_id, resource_id, role=role)
        session.commit()
        res = session.get(Resource, resource_id)
        assert res is not None
        return self.serialize_resource(res)

    def detach_resource(self, session: Session, *, node_id: str, resource_id: str) -> None:
        node = session.get(Node, node_id)
        if node is not None:
            if node.cover_resource_id == resource_id:
                node.cover_resource_id = None
            if node.cover_portrait_resource_id == resource_id:
                node.cover_portrait_resource_id = None
            if node.icon_resource_id == resource_id:
                node.icon_resource_id = None
            # Node-scoped cleanup: remove ONLY launch targets matching BOTH (node_id, resource_id)
            node_targets = session.scalars(
                select(NodeLaunchTarget).where(
                    NodeLaunchTarget.node_id == node_id,
                    NodeLaunchTarget.resource_id == resource_id,
                )
            ).all()
            removed_target_ids = {t.id for t in node_targets}
            if node.default_launch_target_id in removed_target_ids:
                node.default_launch_target_id = None
            for target in node_targets:
                session.delete(target)
        session.execute(
            delete(NodeResource).where(
                NodeResource.node_id == node_id,
                NodeResource.resource_id == resource_id,
            )
        )
        session.commit()

    def list_resources(self, session: Session, *, limit: int = 100) -> list[dict[str, Any]]:
        rows = session.scalars(
            select(Resource).order_by(Resource.created_at_utc.desc()).limit(limit)
        ).all()
        return [self.serialize_resource(r) for r in rows]

    def get_resource(self, session: Session, resource_id: str) -> Resource:
        res = session.get(Resource, resource_id)
        if res is None:
            raise NotFoundError(f"Resource '{resource_id}' not found")
        return res

    def resolve_resource_file(self, session: Session, resource_id: str) -> tuple[Resource, Path]:
        """Resolve a Resource to a validated local Path (internal server use only)."""
        res = self.get_resource(session, resource_id)
        if res.storage_mode == "managed":
            vault_root = self.settings.resolved_vault_dir()
            abs_path, _ = resolve_safe_path_under_root(vault_root, res.normalized_rel_path)
            if not abs_path.exists():
                res.availability = "missing"
                session.commit()
                raise NotFoundError("Managed file is missing from vault")
            return res, abs_path

        if res.storage_mode == "linked":
            if not res.root_id:
                res.availability = "offline_root"
                session.commit()
                raise NotFoundError("Linked resource has no associated library root")
            root = session.get(LibraryRoot, res.root_id)
            if root is None or not root.enabled or not Path(root.abs_path).exists():
                res.availability = "offline_root"
                session.commit()
                raise NotFoundError("Library root is offline or disabled")
            abs_path, _ = resolve_safe_path_under_root(Path(root.abs_path), res.normalized_rel_path)
            if not abs_path.exists():
                res.availability = "missing"
                session.commit()
                raise NotFoundError("Linked file is missing on disk")
            return res, abs_path

        raise ValidationError(f"Unsupported storage_mode '{res.storage_mode}'")

    def update_resource_metadata(
        self,
        session: Session,
        resource_id: str,
        *,
        parsed_metadata: dict[str, Any],
        thumbnail_rel_path: str | None = None,
    ) -> dict[str, Any]:
        res = self.get_resource(session, resource_id)
        merged = dict(res.parsed_metadata_json or {})
        merged.update(parsed_metadata)
        res.parsed_metadata_json = merged
        if thumbnail_rel_path is not None:
            res.thumbnail_rel_path = thumbnail_rel_path
        session.commit()
        session.refresh(res)
        return self.serialize_resource(res)

    def resolve_thumbnail_path(self, session: Session, resource_id: str) -> Path:
        res = self.get_resource(session, resource_id)
        if not res.thumbnail_rel_path:
            raise NotFoundError("Resource has no thumbnail")
        abs_path, _ = resolve_safe_path_under_root(
            self.settings.resolved_thumbs_dir(), res.thumbnail_rel_path
        )
        if not abs_path.exists():
            raise NotFoundError("Thumbnail file missing")
        return abs_path

    # --- Safe Deletion & Host Open ---

    def preview_delete_resource(self, session: Session, resource_id: str) -> dict[str, Any]:
        res = self.get_resource(session, resource_id)
        nodes = session.scalars(
            select(Node)
            .join(NodeResource, NodeResource.node_id == Node.id)
            .where(NodeResource.resource_id == res.id)
        ).all()
        return {
            "resource_id": res.id,
            "display_name": res.display_name,
            "storage_mode": res.storage_mode,
            "size_bytes": res.size_bytes,
            "shared_node_count": len(nodes),
            "referencing_nodes": [{"id": n.id, "title": n.title} for n in nodes],
        }

    def delete_resource(
        self,
        session: Session,
        resource_id: str,
        *,
        delete_physical_file: bool = False,
        confirmed: bool = False,
        acknowledge_shared: bool = False,
        actor_type: str = "user",
        actor_id: str = "owner",
    ) -> dict[str, Any]:
        res = self.get_resource(session, resource_id)
        preview = self.preview_delete_resource(session, resource_id)

        if delete_physical_file:
            # Hard security redline: AI / token / plugin can NEVER physically delete files
            if actor_type != "user":
                raise SecurityBoundaryError(
                    "Physical file deletion is strictly restricted to interactive human confirmation",
                    code="PHYSICAL_DELETE_FORBIDDEN_FOR_NON_USER",
                )
            if not confirmed:
                raise ValidationError(
                    "Physical file deletion requires explicit confirmed=true",
                    code="CONFIRMATION_REQUIRED",
                )
            if preview["shared_node_count"] > 1 and not acknowledge_shared:
                raise ConflictError(
                    "Resource is shared across multiple nodes; set acknowledge_shared=true to proceed",
                    code="SHARED_RESOURCE_ACK_REQUIRED",
                    details=preview,
                )

        trash_location: str | None = None
        if delete_physical_file:
            other_refs = int(
                session.scalar(
                    select(func.count())
                    .select_from(Resource)
                    .where(
                        Resource.id != res.id,
                        Resource.storage_mode == res.storage_mode,
                        Resource.normalized_rel_path == res.normalized_rel_path,
                    )
                )
                or 0
            )
            if other_refs == 0:
                _, abs_path = self.resolve_resource_file(session, res.id)
                trash_location = move_to_safe_trash(
                    abs_path,
                    self.settings.resolved_trash_dir(),
                    prefer_os_recycle=False,
                )

        before = self.serialize_resource(res)
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action="resource.delete_physical" if delete_physical_file else "resource.unlink",
                entity_type="resource",
                entity_id=res.id,
                before_snapshot_json=before,
                after_snapshot_json={"trash_location": trash_location} if trash_location else None,
            )
        )
        session.delete(res)
        session.commit()

        return {
            "deleted_resource_id": resource_id,
            "physical_deleted": delete_physical_file,
            "trash_location": trash_location,
        }

    def host_open_resource(
        self,
        session: Session,
        resource_id: str,
        *,
        client_ip: str | None,
        reveal_in_folder: bool = False,
    ) -> dict[str, Any]:
        if not self.settings.allow_host_open:
            raise ForbiddenError("Host-open capability is disabled in configuration")
        if not is_loopback_ip(client_ip):
            raise ForbiddenError(
                "Host-open capability is strictly limited to loopback access on the host machine",
                code="HOST_OPEN_LOOPBACK_ONLY",
            )
        res, abs_path = self.resolve_resource_file(session, resource_id)
        open_target = abs_path
        if not reveal_in_folder and res.storage_mode == "managed":
            if _is_executable_filename(res.display_name) or _is_executable_filename(
                res.normalized_rel_path
            ):
                raise ForbiddenError(
                    "Direct execution of managed uploaded executables is forbidden; "
                    "use reveal_in_folder or mount a trusted local library file instead",
                    code="EXECUTABLE_MANAGED_OPEN_FORBIDDEN",
                )
            open_target = prepare_host_open_preview_copy(
                abs_path,
                self.settings.resolved_host_open_cache_dir(),
                resource_id=res.id,
                display_name=res.display_name,
            )
        open_path_on_host(open_target, reveal_in_folder=reveal_in_folder)
        return {"status": "opened", "resource_id": res.id, "reveal_in_folder": reveal_in_folder}

    def serialize_resource(self, res: Resource) -> dict[str, Any]:
        """Never exposes raw host absolute path."""
        return {
            "id": res.id,
            "storage_mode": res.storage_mode,
            "root_id": res.root_id,
            "normalized_rel_path": res.normalized_rel_path,
            "display_name": res.display_name,
            "sha256": res.sha256,
            "mime_type": res.mime_type,
            "size_bytes": res.size_bytes,
            "availability": res.availability,
            "parsed_metadata": res.parsed_metadata_json or {},
            "has_thumbnail": bool(res.thumbnail_rel_path),
            "is_executable": is_executable_resource_name(
                res.display_name, res.normalized_rel_path
            ),
            "created_at_utc": _serialize_dt(res.created_at_utc),
        }
