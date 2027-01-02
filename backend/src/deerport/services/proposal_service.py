"""Proposal staging inbox, approval workflow, and AuditLog rollback service."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from deerport.domain.errors import ConflictError, NotFoundError, ValidationError
from deerport.domain.schema_validator import validate_properties_against_schema
from deerport.infra.filesystem import resolve_safe_path_under_root
from deerport.infra.models import (
    AuditLog,
    LibraryRoot,
    Node,
    NodeLink,
    NodeResource,
    Proposal,
    Resource,
    utc_now,
)
from deerport.plugins.packager import (
    compute_directory_content_sha256,
    inspect_dpplugin_bytes,
    read_staged_dpplugin_bytes,
)
from deerport.services.node_service import NodeService

VALID_PROPOSAL_ACTIONS = {
    "create_node",
    "update_node",
    "create_link",
    "attach_tags",
    "attach_resource",
    "attach_vault_resource",
    "install_plugin",
    "toggle_plugin",
}


def _serialize_dt(value: Any) -> str | None:
    if value is None:
        return None
    iso = value.isoformat()
    return iso[:-6] + "Z" if iso.endswith("+00:00") else iso


class ProposalService:
    """Handles AI/automation proposals, field-level diffs, human approval, and AuditLog rollback."""

    def __init__(
        self,
        node_service: NodeService,
        storage_service: Any | None = None,
        plugin_kernel: Any | None = None,
    ) -> None:
        self.node_service = node_service
        self.storage_service = storage_service
        self.plugin_kernel = plugin_kernel

    def create_proposal(
        self,
        session: Session,
        *,
        action_type: str,
        payload: dict[str, Any],
        source_actor: str,
        rationale: str = "",
        target_node_id: str | None = None,
    ) -> dict[str, Any]:
        if action_type not in VALID_PROPOSAL_ACTIONS:
            raise ValidationError(
                f"Unsupported proposal action_type '{action_type}'",
                details={"allowed": sorted(VALID_PROPOSAL_ACTIONS)},
            )

        diff_preview: dict[str, Any] = {}

        if action_type == "create_node":
            type_key = str(payload.get("type_key", "item"))
            title = str(payload.get("title", "")).strip()
            if not title:
                raise ValidationError("create_node proposal requires non-empty 'title'")
            schema = self.node_service.get_schema(session, type_key)
            validate_properties_against_schema(
                payload.get("properties") or {}, schema.fields_schema_json or {}
            )
            diff_preview = {"before": None, "after": payload}

        elif action_type == "update_node":
            if not target_node_id:
                raise ValidationError("update_node proposal requires target_node_id")
            node = session.get(Node, target_node_id)
            if node is None:
                raise NotFoundError(f"Target node '{target_node_id}' not found")
            before = self.node_service.node_snapshot(session, node)
            target_type = payload.get("type_key") or node.type_key
            schema = self.node_service.get_schema(session, target_type)
            if "properties" in payload and payload["properties"] is not None:
                merged = dict(node.properties_json or {})
                merged.update(payload["properties"])
                validate_properties_against_schema(merged, schema.fields_schema_json or {})
            for field, label in (
                ("cover_resource_id", "Cover"),
                ("cover_portrait_resource_id", "Portrait cover"),
                ("icon_resource_id", "Icon"),
            ):
                if payload.get(field) is not None:
                    self.node_service._validate_image_resource(
                        session, str(payload[field]), label=label
                    )
            diff_preview = self._compute_update_diff(before, payload)

        elif action_type == "create_link":
            src_id = payload.get("source_node_id") or target_node_id
            dst_id = payload.get("target_node_id")
            if not src_id or not dst_id:
                raise ValidationError("create_link proposal requires source_node_id and target_node_id")
            if src_id == dst_id:
                raise ValidationError("Cannot propose self-link")
            src = session.get(Node, src_id)
            dst = session.get(Node, dst_id)
            if src is None or dst is None:
                raise NotFoundError("Source or target node does not exist")
            target_node_id = src_id
            diff_preview = {
                "link": {
                    "source_node_id": src.id,
                    "source_title": src.title,
                    "target_node_id": dst.id,
                    "target_title": dst.title,
                    "relation_type": payload.get("relation_type", "related"),
                }
            }

        elif action_type == "attach_tags":
            if not target_node_id:
                raise ValidationError("attach_tags proposal requires target_node_id")
            node = session.get(Node, target_node_id)
            if node is None:
                raise NotFoundError(f"Target node '{target_node_id}' not found")
            tags = payload.get("tags")
            if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
                raise ValidationError("attach_tags proposal requires 'tags' list of strings")
            before = self.node_service.node_snapshot(session, node)
            merged_tags = sorted(set(before["tag_names"]) | {t.strip() for t in tags if t.strip()})
            diff_preview = {"tags": {"before": before["tag_names"], "after": merged_tags}}

        elif action_type == "attach_resource":
            if not target_node_id:
                raise ValidationError("attach_resource proposal requires target_node_id")
            node = session.get(Node, target_node_id)
            if node is None:
                raise NotFoundError(f"Target node '{target_node_id}' not found")
            root_id = str(payload.get("root_id", "")).strip()
            rel_path = str(payload.get("rel_path", "")).strip()
            role = str(payload.get("role", "primary")).strip() or "primary"
            if not root_id or not rel_path:
                raise ValidationError("attach_resource proposal requires 'root_id' and 'rel_path'")
            root = session.get(LibraryRoot, root_id)
            if root is None:
                raise NotFoundError(f"Library root '{root_id}' not found")
            if not root.enabled:
                raise ValidationError(f"Library root '{root.name}' is disabled")
            abs_file, norm_rel = resolve_safe_path_under_root(Path(root.abs_path), rel_path)
            if not abs_file.exists() or not abs_file.is_file():
                raise NotFoundError(f"File not found inside library root: {rel_path}")
            auto_bind_visual = bool(payload.get("auto_bind_visual", True))
            overwrite_visual = bool(payload.get("overwrite_visual", False))
            payload = {
                "root_id": root.id,
                "rel_path": norm_rel,
                "role": role,
                "display_name": abs_file.name,
                "auto_bind_visual": auto_bind_visual,
                "overwrite_visual": overwrite_visual,
            }
            diff_preview = {
                "attach_resource": {
                    "target_node_id": node.id,
                    "target_title": node.title,
                    "root_id": root.id,
                    "root_name": root.name,
                    "rel_path": norm_rel,
                    "display_name": abs_file.name,
                    "role": role,
                    "auto_bind_visual": auto_bind_visual,
                    "overwrite_visual": overwrite_visual,
                }
            }

        elif action_type == "attach_vault_resource":
            if not target_node_id:
                raise ValidationError("attach_vault_resource proposal requires target_node_id")
            node = session.get(Node, target_node_id)
            if node is None:
                raise NotFoundError(f"Target node '{target_node_id}' not found")
            resource_id = str(payload.get("resource_id", "")).strip()
            if not resource_id:
                raise ValidationError("attach_vault_resource proposal requires 'resource_id'")
            res = session.get(Resource, resource_id)
            if res is None or res.storage_mode != "managed":
                raise NotFoundError(f"Managed vault resource '{resource_id}' not found")
            role = str(payload.get("role", "attachment")).strip() or "attachment"
            auto_bind_visual = bool(payload.get("auto_bind_visual", True))
            overwrite_visual = bool(payload.get("overwrite_visual", False))
            payload = {
                "resource_id": res.id,
                "role": role,
                "display_name": res.display_name,
                "sha256": res.sha256,
                "source_url": payload.get("source_url"),
                "source_rel_path": payload.get("source_rel_path"),
                "width": payload.get("width"),
                "height": payload.get("height"),
                "auto_bind_visual": auto_bind_visual,
                "overwrite_visual": overwrite_visual,
            }
            diff_preview = {
                "attach_vault_resource": {
                    "target_node_id": node.id,
                    "target_title": node.title,
                    "resource_id": res.id,
                    "preview_resource_id": res.id,
                    "display_name": res.display_name,
                    "role": role,
                    "source_url": payload.get("source_url"),
                    "source_rel_path": payload.get("source_rel_path"),
                    "width": payload.get("width"),
                    "height": payload.get("height"),
                    "sha256": res.sha256,
                    "auto_bind_visual": auto_bind_visual,
                    "overwrite_visual": overwrite_visual,
                }
            }

        elif action_type == "install_plugin":
            if self.plugin_kernel is None:
                raise ValidationError("Plugin kernel is unavailable")
            staging_id = str(payload.get("staging_id", "")).strip()
            expected_sha = str(payload.get("package_sha256", "")).strip().lower()
            if not staging_id or not expected_sha:
                raise ValidationError("install_plugin proposal requires staging_id and package_sha256")
            raw = read_staged_dpplugin_bytes(
                self.plugin_kernel.db.settings.resolved_staging_plugins_dir(),
                staging_id,
                expected_sha,
            )
            inspected = inspect_dpplugin_bytes(
                raw, builtin_ids=self.plugin_kernel.builtin_plugin_ids()
            )
            existing = self.plugin_kernel._plugins.get(inspected["plugin_id"])
            operation = "upgrade" if (existing and not existing.builtin) else "install"
            enable_after = bool(payload.get("enable_after_install", True))
            bound_summary = {
                "staging_id": staging_id,
                "package_sha256": inspected["package_sha256"],
                "content_sha256": inspected["content_sha256"],
                "plugin_id": inspected["plugin_id"],
                "name": inspected["name"],
                "version": inspected["version"],
                "runtime": inspected["runtime"],
                "categories": inspected["categories"],
                "permissions": inspected["permissions"],
                "operation": operation,
                "existing_version": existing.manifest.version if existing else None,
                "file_count": inspected["file_count"],
                "executable_files": inspected["executable_files"],
                "contains_executable_code": inspected["contains_executable_code"],
                "host_privilege_warning": inspected["host_privilege_warning"],
                "enable_after_install": enable_after,
            }
            payload = dict(bound_summary)
            target_node_id = None
            diff_preview = {"install_plugin": dict(bound_summary)}

        elif action_type == "toggle_plugin":
            if self.plugin_kernel is None:
                raise ValidationError("Plugin kernel is unavailable")
            plugin_id = str(payload.get("plugin_id", "")).strip()
            if not plugin_id or "enabled" not in payload or not isinstance(payload.get("enabled"), bool):
                raise ValidationError("toggle_plugin proposal requires plugin_id and boolean enabled")
            lp = self.plugin_kernel._plugins.get(plugin_id)
            if lp is None:
                raise NotFoundError(f"Plugin '{plugin_id}' not found")
            live_content_sha = compute_directory_content_sha256(lp.directory)
            want_enabled = bool(payload["enabled"])
            warning = (
                "Enabling this python_inproc plugin executes its code inside the DeerPort host Python process."
                if (want_enabled and lp.manifest.runtime == "python_inproc")
                else None
            )
            bound_toggle = {
                "plugin_id": plugin_id,
                "name": lp.manifest.name,
                "enabled": want_enabled,
                "prior_enabled": lp.enabled,
                "version": lp.manifest.version,
                "installed_content_sha256": live_content_sha,
                "runtime": lp.manifest.runtime,
                "categories": list(lp.manifest.categories),
                "permissions": list(lp.manifest.permissions),
                "host_privilege_warning": warning,
            }
            payload = dict(bound_toggle)
            target_node_id = None
            diff_preview = {"toggle_plugin": dict(bound_toggle)}

        row = Proposal(
            action_type=action_type,
            target_node_id=target_node_id,
            payload_json=payload,
            diff_preview_json=diff_preview,
            status="pending",
            source_actor=source_actor,
            rationale=rationale or "",
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return self.serialize_proposal(row)

    @staticmethod
    def _compute_update_diff(before: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        changes: dict[str, Any] = {}
        for field in (
            "title",
            "summary",
            "markdown_body",
            "type_key",
            "lifecycle_state",
            "cover_resource_id",
            "cover_portrait_resource_id",
            "icon_resource_id",
        ):
            if field in payload and payload[field] is not None and payload[field] != before.get(field):
                changes[field] = {"before": before.get(field), "after": payload[field]}
        for clear_flag, target_field in (
            ("clear_cover", "cover_resource_id"),
            ("clear_cover_portrait", "cover_portrait_resource_id"),
            ("clear_icon", "icon_resource_id"),
        ):
            if payload.get(clear_flag) and before.get(target_field) is not None:
                changes[target_field] = {"before": before.get(target_field), "after": None}
        if "properties" in payload and payload["properties"] is not None:
            before_props = dict(before.get("properties") or {})
            after_props = dict(before_props)
            after_props.update(payload["properties"])
            if after_props != before_props:
                changes["properties"] = {"before": before_props, "after": after_props}
        if "tags" in payload and payload["tags"] is not None:
            changes["tags"] = {"before": before.get("tag_names", []), "after": payload["tags"]}
        if "add_tags" in payload and payload["add_tags"]:
            after_tags = sorted(set(before.get("tag_names", [])) | set(payload["add_tags"]))
            changes["tags"] = {"before": before.get("tag_names", []), "after": after_tags}
        if "tag_ratings" in payload and payload["tag_ratings"]:
            changes["tag_ratings"] = {
                "before": before.get("tag_ratings", []),
                "after": payload["tag_ratings"],
            }
        return changes

    def list_proposals(
        self, session: Session, *, status: str | None = "pending", limit: int = 100
    ) -> list[dict[str, Any]]:
        stmt = select(Proposal).order_by(Proposal.created_at_utc.desc()).limit(limit)
        if status and status != "all":
            stmt = stmt.where(Proposal.status == status)
        rows = session.scalars(stmt).all()
        return [self.serialize_proposal(r) for r in rows]

    def approve_proposal(
        self, session: Session, proposal_id: str, *, reviewer: str = "owner"
    ) -> dict[str, Any]:
        # Atomic single-consumption claim prevents concurrent double-approval side effects
        claimed = session.execute(
            text(
                "UPDATE proposals SET status = 'approving' "
                "WHERE id = :pid AND status = 'pending'"
            ),
            {"pid": proposal_id},
        )
        session.commit()
        if claimed.rowcount != 1:
            existing = session.get(Proposal, proposal_id)
            if existing is None:
                raise NotFoundError(f"Proposal '{proposal_id}' not found")
            raise ConflictError(f"Proposal is already '{existing.status}'")

        prop = session.get(Proposal, proposal_id)
        assert prop is not None
        payload = prop.payload_json or {}
        external_side_effect_done = False

        try:
            applied_result = self._apply_proposal_action(
                session, prop, payload, reviewer=reviewer
            )
            # Plugin install/toggle already committed external filesystem/runtime/DB side effects;
            # never revert status back to 'pending' if finalizing the proposal row fails.
            if prop.action_type in ("install_plugin", "toggle_plugin"):
                external_side_effect_done = True
            prop.status = "approved"
            prop.reviewed_at_utc = utc_now()
            session.commit()
        except Exception:
            session.rollback()
            if not external_side_effect_done:
                session.execute(
                    text(
                        "UPDATE proposals SET status = 'pending' "
                        "WHERE id = :pid AND status = 'approving'"
                    ),
                    {"pid": proposal_id},
                )
                session.commit()
            raise

        session.refresh(prop)
        out = self.serialize_proposal(prop)
        out["applied_result"] = applied_result
        return out

    def _apply_proposal_action(
        self,
        session: Session,
        prop: Proposal,
        payload: dict[str, Any],
        *,
        reviewer: str,
    ) -> dict[str, Any]:
        applied_result: dict[str, Any] = {}
        if prop.action_type == "create_node":
            applied_result = self.node_service.create_node(
                session,
                type_key=payload.get("type_key", "item"),
                title=payload["title"],
                summary=payload.get("summary", ""),
                markdown_body=payload.get("markdown_body", ""),
                properties=payload.get("properties") or {},
                lifecycle_state=payload.get("lifecycle_state", "active"),
                tags=payload.get("tags"),
                tag_ratings=payload.get("tag_ratings"),
                actor_type="user",
                actor_id=reviewer,
                proposal_id=prop.id,
            )
            prop.target_node_id = applied_result["id"]

        elif prop.action_type == "update_node":
            if not prop.target_node_id:
                raise ValidationError("Proposal missing target_node_id")
            applied_result = self.node_service.update_node(
                session,
                prop.target_node_id,
                type_key=payload.get("type_key"),
                title=payload.get("title"),
                summary=payload.get("summary"),
                markdown_body=payload.get("markdown_body"),
                properties=payload.get("properties"),
                merge_properties=True,
                lifecycle_state=payload.get("lifecycle_state"),
                cover_resource_id=payload.get("cover_resource_id"),
                clear_cover=bool(payload.get("clear_cover", False)),
                cover_portrait_resource_id=payload.get("cover_portrait_resource_id"),
                clear_cover_portrait=bool(payload.get("clear_cover_portrait", False)),
                icon_resource_id=payload.get("icon_resource_id"),
                clear_icon=bool(payload.get("clear_icon", False)),
                tags=payload.get("tags"),
                add_tags=payload.get("add_tags"),
                tag_ratings=payload.get("tag_ratings"),
                actor_type="user",
                actor_id=reviewer,
                proposal_id=prop.id,
            )

        elif prop.action_type == "create_link":
            src_id = payload.get("source_node_id") or prop.target_node_id
            dst_id = payload["target_node_id"]
            applied_result = self.node_service.create_link(
                session,
                source_node_id=src_id,
                target_node_id=dst_id,
                relation_type=payload.get("relation_type", "related"),
                metadata=payload.get("metadata") or {},
                origin="ai_proposal",
                actor_type="user",
                actor_id=reviewer,
                proposal_id=prop.id,
            )

        elif prop.action_type == "attach_tags":
            if not prop.target_node_id:
                raise ValidationError("Proposal missing target_node_id")
            applied_result = self.node_service.update_node(
                session,
                prop.target_node_id,
                add_tags=payload.get("tags") or [],
                actor_type="user",
                actor_id=reviewer,
                proposal_id=prop.id,
            )

        elif prop.action_type == "attach_resource":
            if not prop.target_node_id:
                raise ValidationError("Proposal missing target_node_id")
            if self.storage_service is None:
                raise ValidationError("Storage service is unavailable to apply attach_resource")
            target_node = session.get(Node, prop.target_node_id)
            if target_node is None:
                raise NotFoundError(f"Node '{prop.target_node_id}' not found")
            before_visuals = {
                "cover_resource_id": target_node.cover_resource_id,
                "cover_portrait_resource_id": target_node.cover_portrait_resource_id,
                "icon_resource_id": target_node.icon_resource_id,
            }
            existing_before = self.storage_service.find_linked_resource(
                session, root_id=payload["root_id"], rel_path=payload["rel_path"]
            )
            existing_nr = (
                session.get(NodeResource, (prop.target_node_id, existing_before["id"]))
                if existing_before
                else None
            )
            was_attached = existing_nr is not None
            prior_role = existing_nr.role if existing_nr is not None else None
            applied_result = self.storage_service.link_local_file(
                session,
                root_id=payload["root_id"],
                rel_path=payload["rel_path"],
                node_id=prop.target_node_id,
                role=payload.get("role", "primary"),
                auto_bind_visual=bool(payload.get("auto_bind_visual", True)),
                overwrite_visual=bool(payload.get("overwrite_visual", False)),
                commit=False,
            )
            session.flush()
            after_visuals = {
                "cover_resource_id": target_node.cover_resource_id,
                "cover_portrait_resource_id": target_node.cover_portrait_resource_id,
                "icon_resource_id": target_node.icon_resource_id,
            }
            session.add(
                AuditLog(
                    actor_type="user",
                    actor_id=reviewer,
                    action="resource.attach",
                    entity_type="node",
                    entity_id=prop.target_node_id,
                    before_snapshot_json={
                        **before_visuals,
                        "was_attached": was_attached,
                        "prior_role": prior_role,
                    },
                    after_snapshot_json={
                        "resource_id": applied_result["id"],
                        "root_id": payload["root_id"],
                        "rel_path": payload["rel_path"],
                        "role": payload.get("role", "primary"),
                        "bound_visual_slot": applied_result.get("bound_visual_slot"),
                        **after_visuals,
                    },
                    proposal_id=prop.id,
                )
            )

        elif prop.action_type == "attach_vault_resource":
            if not prop.target_node_id:
                raise ValidationError("Proposal missing target_node_id")
            if self.storage_service is None:
                raise ValidationError("Storage service is unavailable to apply attach_vault_resource")
            target_node = session.get(Node, prop.target_node_id)
            if target_node is None:
                raise NotFoundError(f"Node '{prop.target_node_id}' not found")
            res_obj = session.get(Resource, payload["resource_id"])
            if res_obj is None or res_obj.storage_mode != "managed":
                raise NotFoundError(f"Managed vault resource '{payload['resource_id']}' not found")
            before_visuals = {
                "cover_resource_id": target_node.cover_resource_id,
                "cover_portrait_resource_id": target_node.cover_portrait_resource_id,
                "icon_resource_id": target_node.icon_resource_id,
            }
            existing_nr = session.get(NodeResource, (prop.target_node_id, res_obj.id))
            was_attached = existing_nr is not None
            prior_role = existing_nr.role if existing_nr is not None else None
            role = payload.get("role", "attachment")
            self.storage_service._attach_resource_internal(
                session, prop.target_node_id, res_obj.id, role=role
            )
            bound_slot = self.storage_service._apply_auto_bind_visual(
                session,
                node_id=prop.target_node_id,
                resource=res_obj,
                role=role,
                auto_bind_visual=bool(payload.get("auto_bind_visual", True)),
                overwrite_visual=bool(payload.get("overwrite_visual", False)),
            )
            session.flush()
            applied_result = self.storage_service.serialize_resource(res_obj)
            applied_result["bound_visual_slot"] = bound_slot
            after_visuals = {
                "cover_resource_id": target_node.cover_resource_id,
                "cover_portrait_resource_id": target_node.cover_portrait_resource_id,
                "icon_resource_id": target_node.icon_resource_id,
            }
            session.add(
                AuditLog(
                    actor_type="user",
                    actor_id=reviewer,
                    action="resource.attach",
                    entity_type="node",
                    entity_id=prop.target_node_id,
                    before_snapshot_json={
                        **before_visuals,
                        "was_attached": was_attached,
                        "prior_role": prior_role,
                    },
                    after_snapshot_json={
                        "resource_id": res_obj.id,
                        "source_url": payload.get("source_url"),
                        "source_rel_path": payload.get("source_rel_path"),
                        "role": role,
                        "bound_visual_slot": bound_slot,
                        **after_visuals,
                    },
                    proposal_id=prop.id,
                )
            )

        elif prop.action_type == "install_plugin":
            if self.plugin_kernel is None:
                raise ValidationError("Plugin kernel is unavailable")
            # Consume ONLY immutable staged object & verify bound SHA-256 (never re-reading mutable LibraryRoot)
            applied_result = self.plugin_kernel.install_staged_package(
                staging_id=str(payload["staging_id"]),
                expected_package_sha256=str(payload["package_sha256"]),
                enable_after_install=bool(payload.get("enable_after_install", True)),
                actor_id=reviewer,
                proposal_id=prop.id,
            )

        elif prop.action_type == "toggle_plugin":
            if self.plugin_kernel is None:
                raise ValidationError("Plugin kernel is unavailable")
            plugin_id = str(payload["plugin_id"])
            want_enabled = bool(payload["enabled"])
            lp = self.plugin_kernel._plugins.get(plugin_id)
            if lp is None:
                raise NotFoundError(f"Plugin '{plugin_id}' not found")
            if want_enabled:
                # Re-verify exact installed version & live canonical content SHA-256 before enabling (D-R1-2)
                live_sha = compute_directory_content_sha256(lp.directory)
                if (
                    lp.manifest.version != payload.get("version")
                    or live_sha != payload.get("installed_content_sha256")
                ):
                    raise ConflictError(
                        "Installed plugin version or directory content changed since proposal creation; "
                        "please submit a new approval proposal",
                        code="PLUGIN_CONTENT_DRIFT",
                    )
            prior_enabled = lp.enabled
            applied_result = self.plugin_kernel.update_plugin_config(
                plugin_id, enabled=want_enabled
            )
            session.add(
                AuditLog(
                    actor_type="user",
                    actor_id=reviewer,
                    action="plugin.toggle",
                    entity_type="plugin",
                    entity_id=plugin_id,
                    before_snapshot_json={"enabled": prior_enabled, "version": lp.manifest.version},
                    after_snapshot_json={
                        "enabled": want_enabled,
                        "version": lp.manifest.version,
                        "installed_content_sha256": payload.get("installed_content_sha256"),
                    },
                    proposal_id=prop.id,
                )
            )

        return applied_result

    def batch_approve_proposals(
        self, session: Session, proposal_ids: list[str], *, reviewer: str = "owner"
    ) -> dict[str, Any]:
        approved: list[str] = []
        failed: list[dict[str, str]] = []
        for pid in proposal_ids:
            try:
                self.approve_proposal(session, pid, reviewer=reviewer)
                approved.append(pid)
            except Exception as exc:
                session.rollback()
                failed.append({"proposal_id": pid, "error": str(exc)})
        return {"approved": approved, "failed": failed}

    def reject_proposal(
        self, session: Session, proposal_id: str, *, reviewer: str = "owner"
    ) -> dict[str, Any]:
        prop = session.get(Proposal, proposal_id)
        if prop is None:
            raise NotFoundError(f"Proposal '{proposal_id}' not found")
        if prop.status != "pending":
            raise ConflictError(f"Proposal is already '{prop.status}'")
        prop.status = "rejected"
        prop.reviewed_at_utc = utc_now()
        session.add(
            AuditLog(
                actor_type="user",
                actor_id=reviewer,
                action="proposal.reject",
                entity_type="proposal",
                entity_id=prop.id,
                before_snapshot_json={"status": "pending"},
                after_snapshot_json={"status": "rejected"},
                proposal_id=prop.id,
            )
        )
        session.commit()
        session.refresh(prop)
        return self.serialize_proposal(prop)

    # --- AuditLog & Rollback ---

    def list_audit_logs(
        self, session: Session, *, entity_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        stmt = select(AuditLog).order_by(AuditLog.created_at_utc.desc()).limit(limit)
        if entity_id:
            stmt = stmt.where(AuditLog.entity_id == entity_id)
        rows = session.scalars(stmt).all()
        return [self.serialize_audit(r) for r in rows]

    @staticmethod
    def _tag_rating_map(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Build a normalized map keyed by lowercase tag name from a node snapshot."""
        raw_list = snapshot.get("tag_ratings")
        if raw_list is None:
            raw_list = [
                {"name": name, "rating": None, "category_id": None}
                for name in (snapshot.get("tag_names") or [])
            ]
        out: dict[str, dict[str, Any]] = {}
        for item in raw_list:
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            out[name.lower()] = {
                "name": name,
                "rating": item.get("rating"),
                "category_id": item.get("category_id"),
            }
        return out

    @staticmethod
    def _diff_node_snapshots(
        before: dict[str, Any], after: dict[str, Any]
    ) -> set[str]:
        """Return set of logical field identifiers changed between two node snapshots."""
        changed: set[str] = set()
        for field in (
            "type_key",
            "title",
            "summary",
            "markdown_body",
            "lifecycle_state",
            "cover_resource_id",
            "cover_portrait_resource_id",
            "icon_resource_id",
        ):
            if before.get(field) != after.get(field):
                changed.add(field)

        missing = object()
        b_props = dict(before.get("properties") or {})
        a_props = dict(after.get("properties") or {})
        for pk in set(b_props) | set(a_props):
            if b_props.get(pk, missing) != a_props.get(pk, missing):
                changed.add(f"properties.{pk}")

        b_tags = ProposalService._tag_rating_map(before)
        a_tags = ProposalService._tag_rating_map(after)
        for tk in set(b_tags) | set(a_tags):
            if b_tags.get(tk) != a_tags.get(tk):
                changed.add(f"tag_key:{tk}")
        return changed

    @staticmethod
    def _subsequent_node_update_logs(
        session: Session, entity_id: str, target_audit_id: str
    ) -> list[AuditLog]:
        """Return all node.update AuditLogs for entity_id recorded strictly after target_audit_id."""
        target_rowid = session.execute(
            text("SELECT rowid FROM audit_logs WHERE id = :aid"),
            {"aid": target_audit_id},
        ).scalar_one_or_none()
        if target_rowid is None:
            return []
        later_ids = [
            row[0]
            for row in session.execute(
                text(
                    "SELECT id FROM audit_logs "
                    "WHERE entity_type = 'node' AND entity_id = :eid "
                    "AND action = 'node.update' AND rowid > :rid "
                    "ORDER BY rowid ASC"
                ),
                {"eid": entity_id, "rid": target_rowid},
            ).fetchall()
        ]
        if not later_ids:
            return []
        rows = session.scalars(select(AuditLog).where(AuditLog.id.in_(later_ids))).all()
        by_id = {r.id: r for r in rows}
        return [by_id[i] for i in later_ids if i in by_id]

    def rollback_audit_log(
        self,
        session: Session,
        audit_id: str,
        *,
        actor_id: str = "owner",
        force: bool = False,
    ) -> dict[str, Any]:
        log = session.get(AuditLog, audit_id)
        if log is None:
            raise NotFoundError(f"AuditLog '{audit_id}' not found")

        if log.entity_type == "node" and log.action == "node.update":
            before = log.before_snapshot_json
            after = log.after_snapshot_json
            if not before or not after:
                raise ValidationError(
                    "Audit log requires both before_snapshot and after_snapshot for safe rollback"
                )
            node = session.get(Node, log.entity_id)
            if node is None:
                raise NotFoundError(f"Node '{log.entity_id}' no longer exists")

            current = self.node_service.node_snapshot(session, node)
            subsequent_touched: set[str] = set()
            if not force:
                for later in self._subsequent_node_update_logs(session, log.entity_id, audit_id):
                    if later.before_snapshot_json and later.after_snapshot_json:
                        subsequent_touched |= self._diff_node_snapshots(
                            later.before_snapshot_json, later.after_snapshot_json
                        )

            conflicts: list[dict[str, Any]] = []
            reverted_fields: list[str] = []

            update_kwargs: dict[str, Any] = {}
            scalar_fields = (
                "type_key",
                "title",
                "summary",
                "markdown_body",
                "lifecycle_state",
                "cover_resource_id",
                "cover_portrait_resource_id",
                "icon_resource_id",
            )
            visual_clear_flags = {
                "cover_resource_id": "clear_cover",
                "cover_portrait_resource_id": "clear_cover_portrait",
                "icon_resource_id": "clear_icon",
            }
            for field in scalar_fields:
                b_val = before.get(field)
                a_val = after.get(field)
                if b_val == a_val:
                    continue
                c_val = current.get(field)
                if (c_val != a_val or field in subsequent_touched) and not force:
                    conflicts.append(
                        {
                            "field": field,
                            "expected_after": a_val,
                            "current": c_val,
                            "before": b_val,
                            "reason": (
                                "Field was modified again by subsequent edit history"
                                if c_val == a_val
                                else "Current field value differs from target audit snapshot"
                            ),
                        }
                    )
                else:
                    if field in visual_clear_flags:
                        if b_val is None:
                            update_kwargs[visual_clear_flags[field]] = True
                        else:
                            if session.get(Resource, b_val) is None:
                                conflicts.append(
                                    {
                                        "field": field,
                                        "expected_after": a_val,
                                        "current": c_val,
                                        "before": b_val,
                                        "reason": f"Referenced visual resource for '{field}' no longer exists",
                                    }
                                )
                                continue
                            update_kwargs[field] = b_val
                    else:
                        update_kwargs[field] = b_val
                    reverted_fields.append(field)

            # Key-level selective rollback for dynamic properties
            before_props = dict(before.get("properties") or {})
            after_props = dict(after.get("properties") or {})
            current_props = dict(current.get("properties") or {})
            next_props = dict(current_props)
            props_changed = False
            missing = object()

            for prop_key in sorted(set(before_props) | set(after_props)):
                b_val = before_props.get(prop_key, missing)
                a_val = after_props.get(prop_key, missing)
                if b_val == a_val:
                    continue
                c_val = current_props.get(prop_key, missing)
                prop_field = f"properties.{prop_key}"
                if (c_val != a_val or prop_field in subsequent_touched) and not force:
                    conflicts.append(
                        {
                            "field": prop_field,
                            "expected_after": None if a_val is missing else a_val,
                            "expected_present": a_val is not missing,
                            "current": None if c_val is missing else c_val,
                            "current_present": c_val is not missing,
                            "before": None if b_val is missing else b_val,
                            "reason": (
                                "Property was modified again by subsequent edit history"
                                if c_val == a_val
                                else "Current property value differs from target audit snapshot"
                            ),
                        }
                    )
                else:
                    if b_val is missing:
                        next_props.pop(prop_key, None)
                    else:
                        next_props[prop_key] = b_val
                    props_changed = True
                    reverted_fields.append(prop_field)

            if props_changed:
                update_kwargs["properties"] = next_props
                update_kwargs["merge_properties"] = False

            # Per-tag selective rollback for tags and per-tag ratings
            before_tags = self._tag_rating_map(before)
            after_tags = self._tag_rating_map(after)
            current_tags = self._tag_rating_map(current)
            next_tags = dict(current_tags)
            tags_changed = False

            for tag_key in sorted(set(before_tags) | set(after_tags)):
                b_item = before_tags.get(tag_key)
                a_item = after_tags.get(tag_key)
                if b_item == a_item:
                    continue
                c_item = current_tags.get(tag_key)
                tag_marker = f"tag_key:{tag_key}"
                if (c_item != a_item or tag_marker in subsequent_touched) and not force:
                    display_name = (a_item or b_item or {}).get("name", tag_key)
                    conflicts.append(
                        {
                            "field": f"tag:{display_name}",
                            "expected_after": a_item,
                            "current": c_item,
                            "before": b_item,
                            "reason": (
                                "Tag was modified again by subsequent edit history"
                                if c_item == a_item
                                else "Current tag state differs from target audit snapshot"
                            ),
                        }
                    )
                else:
                    if b_item is None:
                        next_tags.pop(tag_key, None)
                    else:
                        next_tags[tag_key] = b_item
                    tags_changed = True
                    display_name = (a_item or b_item or {}).get("name", tag_key)
                    reverted_fields.append(f"tag:{display_name}")

            if tags_changed:
                update_kwargs["tag_ratings"] = list(next_tags.values())
                update_kwargs["replace_tag_ratings"] = True

            if conflicts:
                raise ConflictError(
                    "Rollback conflict: one or more fields were modified by subsequent edits",
                    code="ROLLBACK_CONFLICT",
                    details={
                        "audit_id": audit_id,
                        "entity_id": log.entity_id,
                        "conflicts": conflicts,
                    },
                )

            if not reverted_fields:
                raise ValidationError(
                    "Audit log contains no field differences to roll back",
                    code="NOTHING_TO_ROLLBACK",
                )

            restored = self.node_service.update_node(
                session,
                log.entity_id,
                **update_kwargs,
                actor_type="user",
                actor_id=f"rollback:{actor_id}",
            )
            return {
                "rolled_back_audit_id": audit_id,
                "action": "restored_node",
                "reverted_fields": reverted_fields,
                "node": restored,
            }

        if log.entity_type == "node" and log.action == "node.create":
            node = session.get(Node, log.entity_id)
            if node is None:
                raise NotFoundError(f"Node '{log.entity_id}' no longer exists")
            if not force:
                if not log.after_snapshot_json:
                    raise ConflictError(
                        "Rollback blocked: creation audit log is missing snapshot; pass force=true to delete node anyway",
                        code="ROLLBACK_CONFLICT",
                        details={
                            "audit_id": audit_id,
                            "entity_id": log.entity_id,
                            "destructive_delete": True,
                            "conflicts": [
                                {
                                    "field": "after_snapshot",
                                    "expected_after": None,
                                    "current": "node_exists",
                                    "reason": "Creation audit log lacks after_snapshot to verify unmodified state",
                                }
                            ],
                        },
                    )
                current = self.node_service.node_snapshot(session, node)
                created_snap = log.after_snapshot_json
                create_conflicts: list[dict[str, Any]] = []
                conflict_fields_seen: set[str] = set()

                for field in (
                    "type_key",
                    "title",
                    "summary",
                    "markdown_body",
                    "lifecycle_state",
                    "cover_resource_id",
                ):
                    if current.get(field) != created_snap.get(field):
                        conflict_fields_seen.add(field)
                        create_conflicts.append(
                            {
                                "field": field,
                                "expected_after": created_snap.get(field),
                                "current": current.get(field),
                            }
                        )

                missing = object()
                c_props = dict(current.get("properties") or {})
                a_props = dict(created_snap.get("properties") or {})
                for pk in sorted(set(c_props) | set(a_props)):
                    c_val = c_props.get(pk, missing)
                    a_val = a_props.get(pk, missing)
                    if c_val != a_val:
                        field_name = f"properties.{pk}"
                        conflict_fields_seen.add(field_name)
                        create_conflicts.append(
                            {
                                "field": field_name,
                                "expected_after": None if a_val is missing else a_val,
                                "expected_present": a_val is not missing,
                                "current": None if c_val is missing else c_val,
                                "current_present": c_val is not missing,
                            }
                        )

                c_tags = self._tag_rating_map(current)
                a_tags = self._tag_rating_map(created_snap)
                for tk in sorted(set(c_tags) | set(a_tags)):
                    if c_tags.get(tk) != a_tags.get(tk):
                        display = (c_tags.get(tk) or a_tags.get(tk) or {}).get("name", tk)
                        conflict_fields_seen.add(f"tag_key:{tk}")
                        create_conflicts.append(
                            {
                                "field": f"tag:{display}",
                                "expected_after": a_tags.get(tk),
                                "current": c_tags.get(tk),
                            }
                        )

                # Also detect ABA subsequent edits (edited then reverted back to initial values)
                for later in self._subsequent_node_update_logs(session, log.entity_id, audit_id):
                    if not (later.before_snapshot_json and later.after_snapshot_json):
                        continue
                    touched = self._diff_node_snapshots(
                        later.before_snapshot_json, later.after_snapshot_json
                    )
                    for item in sorted(touched):
                        if item in conflict_fields_seen:
                            continue
                        conflict_fields_seen.add(item)
                        field_label = (
                            f"tag:{item[len('tag_key:'):]}"
                            if item.startswith("tag_key:")
                            else item
                        )
                        create_conflicts.append(
                            {
                                "field": field_label,
                                "expected_after": "unmodified_since_creation",
                                "current": "modified_in_subsequent_edit",
                                "reason": "Node has subsequent edit history after creation",
                            }
                        )

                if create_conflicts:
                    raise ConflictError(
                        "Rollback conflict: node was modified after creation; pass force=true to delete entire node",
                        code="ROLLBACK_CONFLICT",
                        details={
                            "audit_id": audit_id,
                            "entity_id": log.entity_id,
                            "destructive_delete": True,
                            "conflicts": create_conflicts,
                        },
                    )
            self.node_service.delete_node(
                session,
                log.entity_id,
                actor_type="user",
                actor_id=f"rollback:{actor_id}",
            )
            return {
                "rolled_back_audit_id": audit_id,
                "action": "deleted_created_node",
                "entity_id": log.entity_id,
            }

        if log.entity_type == "node" and log.action == "resource.attach":
            node = session.get(Node, log.entity_id)
            if node is None:
                raise NotFoundError(f"Node '{log.entity_id}' no longer exists")
            before_snap = log.before_snapshot_json or {}
            after_snap = log.after_snapshot_json or {}
            res_id = after_snap.get("resource_id")
            reverted_visuals: list[str] = []
            for vfield in (
                "cover_resource_id",
                "cover_portrait_resource_id",
                "icon_resource_id",
            ):
                if vfield in before_snap and before_snap.get(vfield) != after_snap.get(vfield):
                    if getattr(node, vfield) == after_snap.get(vfield) or force:
                        setattr(node, vfield, before_snap.get(vfield))
                        reverted_visuals.append(vfield)
            detached = False
            restored_role: str | None = None
            if res_id:
                nr = session.get(NodeResource, (node.id, str(res_id)))
                if nr is not None:
                    if not before_snap.get("was_attached", False):
                        session.delete(nr)
                        detached = True
                    elif before_snap.get("prior_role"):
                        nr.role = str(before_snap["prior_role"])
                        restored_role = nr.role
            session.add(
                AuditLog(
                    actor_type="user",
                    actor_id=f"rollback:{actor_id}",
                    action="resource.rollback_detach",
                    entity_type="node",
                    entity_id=node.id,
                    before_snapshot_json=after_snap,
                    after_snapshot_json={
                        "detached_resource_id": res_id if detached else None,
                        "restored_role": restored_role,
                        "reverted_visuals": reverted_visuals,
                    },
                )
            )
            session.commit()
            return {
                "rolled_back_audit_id": audit_id,
                "action": "rolled_back_resource_attach",
                "detached": detached,
                "restored_role": restored_role,
                "reverted_visuals": reverted_visuals,
            }

        if log.entity_type == "node_link" and log.action == "link.create":
            link = session.get(NodeLink, log.entity_id)
            if link is None:
                raise NotFoundError("Link already deleted")
            session.delete(link)
            session.add(
                AuditLog(
                    actor_type="user",
                    actor_id=f"rollback:{actor_id}",
                    action="link.rollback_delete",
                    entity_type="node_link",
                    entity_id=log.entity_id,
                    before_snapshot_json=log.after_snapshot_json,
                    after_snapshot_json=None,
                )
            )
            session.commit()
            return {"rolled_back_audit_id": audit_id, "action": "deleted_created_link", "entity_id": log.entity_id}

        raise ValidationError(
            f"Rollback is not supported for action '{log.action}' on '{log.entity_type}'"
        )

    def serialize_proposal(self, row: Proposal) -> dict[str, Any]:
        return {
            "id": row.id,
            "action_type": row.action_type,
            "target_node_id": row.target_node_id,
            "payload": row.payload_json,
            "diff_preview": row.diff_preview_json,
            "status": row.status,
            "source_actor": row.source_actor,
            "rationale": row.rationale,
            "created_at_utc": _serialize_dt(row.created_at_utc),
            "reviewed_at_utc": _serialize_dt(row.reviewed_at_utc),
        }

    def serialize_audit(self, row: AuditLog) -> dict[str, Any]:
        return {
            "id": row.id,
            "actor_type": row.actor_type,
            "actor_id": row.actor_id,
            "action": row.action,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "before_snapshot": row.before_snapshot_json,
            "after_snapshot": row.after_snapshot_json,
            "proposal_id": row.proposal_id,
            "created_at_utc": _serialize_dt(row.created_at_utc),
        }
