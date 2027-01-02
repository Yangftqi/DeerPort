"""Core Node, NodeTypeSchema, NodeLink (with [[wiki-link]] sync), and Tag/Per-Tag Rating services."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import and_, delete, func, or_, select, text
from sqlalchemy.orm import Session

from deerport.domain.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from deerport.domain.schema_validator import (
    validate_fields_schema_definition,
    validate_properties_against_schema,
)
from deerport.domain.wikilink import extract_wikilinks
from deerport.infra.db import delete_node_fts, sync_node_fts
from deerport.infra.filesystem import resolve_safe_path_under_root
from deerport.infra.models import (
    AuditLog,
    LibraryRoot,
    Node,
    NodeLaunchTarget,
    NodeLink,
    NodeResource,
    NodeTag,
    NodeTypeSchema,
    Resource,
    Tag,
    TagCategory,
    utc_now,
)
from deerport.plugins.manifest import validate_uri_syntax

VALID_LIFECYCLE_STATES = {"inbox", "active", "archived"}
VALID_LAUNCH_TARGET_TYPES = {"linked_executable", "external_uri"}
VALID_SORT_KEYS = {"updated_desc", "created_desc", "title_asc", "rating_desc"}
_EXECUTABLE_SUFFIXES = frozenset(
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


def _slugify(name: str) -> str:
    slug = re.sub(r"\s+", "-", name.strip().lower())
    return slug or name.strip().lower()


def _serialize_dt(value: Any) -> str | None:
    if value is None:
        return None
    iso = value.isoformat()
    if iso.endswith("+00:00"):
        return iso[:-6] + "Z"
    return iso


def validate_tag_rating(rating: int | None) -> int | None:
    if rating is None:
        return None
    if isinstance(rating, bool) or not isinstance(rating, int) or rating < 1 or rating > 10:
        raise ValidationError(
            "Tag rating must be an integer between 1 and 10 (or null)",
            code="INVALID_TAG_RATING",
        )
    return rating


def normalize_tag_entries(
    tags: list[str] | None = None,
    tag_ratings: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Normalize plain tag names and structured {name, rating, category_id} entries."""
    by_key: dict[str, dict[str, Any]] = {}
    if tags:
        for raw in tags:
            if isinstance(raw, str):
                cleaned = raw.strip()
                if cleaned:
                    by_key.setdefault(
                        cleaned.lower(),
                        {"name": cleaned, "rating": None, "category_id": None},
                    )
            elif isinstance(raw, dict):
                cleaned = str(raw.get("name", "")).strip()
                if cleaned:
                    by_key[cleaned.lower()] = {
                        "name": cleaned,
                        "rating": validate_tag_rating(raw.get("rating")),
                        "category_id": raw.get("category_id"),
                    }
    if tag_ratings:
        for item in tag_ratings:
            cleaned = str(item.get("name", "")).strip()
            if not cleaned:
                continue
            by_key[cleaned.lower()] = {
                "name": cleaned,
                "rating": validate_tag_rating(item.get("rating")),
                "category_id": item.get("category_id"),
            }
    return list(by_key.values())


class NodeService:
    """Manages Nodes, dynamic Schemas, Launch Targets, Bidirectional Links, Tags & Ratings, and FTS5 search."""

    def __init__(self, plugin_kernel: Any = None) -> None:
        self.plugin_kernel = plugin_kernel

    # --- NodeTypeSchema ---

    def list_schemas(self, session: Session) -> list[dict[str, Any]]:
        rows = session.scalars(
            select(NodeTypeSchema).order_by(
                NodeTypeSchema.is_builtin.desc(), NodeTypeSchema.type_key.asc()
            )
        ).all()
        return [self.serialize_schema(r) for r in rows]

    def get_schema(self, session: Session, type_key: str) -> NodeTypeSchema:
        row = session.get(NodeTypeSchema, type_key)
        if row is None:
            raise NotFoundError(f"NodeTypeSchema '{type_key}' not found")
        return row

    def upsert_schema(
        self,
        session: Session,
        *,
        type_key: str,
        display_name: str,
        fields_schema: dict[str, Any],
        icon: str = "box",
        owner_plugin: str | None = None,
        is_builtin: bool = False,
    ) -> dict[str, Any]:
        key = type_key.strip().lower()
        if not re.match(r"^[a-z][a-z0-9_-]{1,62}$", key):
            raise ValidationError(
                "type_key must start with a letter and contain only lowercase alphanumeric, '_' or '-'"
            )
        if not display_name.strip():
            raise ValidationError("display_name must not be empty")
        normalized_fields = validate_fields_schema_definition(fields_schema)

        existing = session.get(NodeTypeSchema, key)
        if existing is None:
            row = NodeTypeSchema(
                type_key=key,
                display_name=display_name.strip(),
                icon=icon.strip() or "box",
                owner_plugin=owner_plugin,
                fields_schema_json=normalized_fields,
                is_builtin=is_builtin,
            )
            session.add(row)
        else:
            existing.display_name = display_name.strip()
            existing.icon = icon.strip() or existing.icon
            existing.fields_schema_json = normalized_fields
            existing.updated_at_utc = utc_now()
            row = existing

        session.commit()
        session.refresh(row)
        return self.serialize_schema(row)

    def delete_schema(self, session: Session, type_key: str) -> None:
        row = self.get_schema(session, type_key)
        if row.is_builtin:
            raise ValidationError("Cannot delete a built-in NodeTypeSchema")
        in_use = session.scalar(
            select(func.count()).select_from(Node).where(Node.type_key == type_key)
        )
        if in_use and in_use > 0:
            raise ConflictError(
                f"Cannot delete schema '{type_key}' while {in_use} node(s) reference it"
            )
        session.delete(row)
        session.commit()

    def serialize_schema(self, row: NodeTypeSchema) -> dict[str, Any]:
        return {
            "type_key": row.type_key,
            "display_name": row.display_name,
            "icon": row.icon,
            "owner_plugin": row.owner_plugin,
            "fields_schema": row.fields_schema_json,
            "is_builtin": row.is_builtin,
            "updated_at_utc": _serialize_dt(row.updated_at_utc),
        }

    # --- Tags & Categories ---

    def list_tag_categories(self, session: Session) -> list[dict[str, Any]]:
        cats = session.scalars(
            select(TagCategory).order_by(TagCategory.sort_order.asc(), TagCategory.name.asc())
        ).all()
        counts = dict(
            session.execute(
                select(Tag.category_id, func.count(Tag.id)).group_by(Tag.category_id)
            ).all()
        )
        return [
            {
                "id": c.id,
                "name": c.name,
                "color": c.color,
                "sort_order": c.sort_order,
                "tag_count": int(counts.get(c.id, 0)),
            }
            for c in cats
        ]

    def create_tag_category(
        self, session: Session, *, name: str, color: str = "#6366f1", sort_order: int = 0
    ) -> dict[str, Any]:
        cleaned = name.strip()
        if not cleaned:
            raise ValidationError("Category name must not be empty")
        exists = session.scalars(
            select(TagCategory).where(TagCategory.name == cleaned)
        ).first()
        if exists:
            raise ConflictError(f"Tag category '{cleaned}' already exists")
        cat = TagCategory(name=cleaned, color=color, sort_order=sort_order)
        session.add(cat)
        session.commit()
        session.refresh(cat)
        return {
            "id": cat.id,
            "name": cat.name,
            "color": cat.color,
            "sort_order": cat.sort_order,
            "tag_count": 0,
        }

    def delete_tag_category(self, session: Session, category_id: str) -> None:
        cat = session.get(TagCategory, category_id)
        if cat is None:
            raise NotFoundError(f"TagCategory '{category_id}' not found")
        session.delete(cat)
        session.commit()

    def list_tags(self, session: Session, category_id: str | None = None) -> list[dict[str, Any]]:
        stmt = (
            select(Tag, TagCategory)
            .outerjoin(TagCategory, TagCategory.id == Tag.category_id)
            .order_by(Tag.name.asc())
        )
        if category_id:
            stmt = stmt.where(Tag.category_id == category_id)
        rows = session.execute(stmt).all()
        return [self.serialize_tag(tag, category=cat) for tag, cat in rows]

    def create_or_get_tag(
        self, session: Session, *, name: str, category_id: str | None = None
    ) -> Tag:
        cleaned = name.strip()
        if not cleaned:
            raise ValidationError("Tag name must not be empty")
        slug = _slugify(cleaned)
        existing = session.scalars(
            select(Tag).where(or_(Tag.name == cleaned, Tag.slug == slug))
        ).first()
        if existing is not None:
            if category_id is not None and existing.category_id is None:
                if session.get(TagCategory, category_id) is None:
                    raise NotFoundError(f"TagCategory '{category_id}' not found")
                existing.category_id = category_id
                session.flush()
            return existing
        if category_id is not None and session.get(TagCategory, category_id) is None:
            raise NotFoundError(f"TagCategory '{category_id}' not found")
        tag = Tag(name=cleaned, slug=slug, category_id=category_id)
        session.add(tag)
        session.flush()
        return tag

    def serialize_tag(
        self,
        tag: Tag,
        *,
        category: TagCategory | None = None,
        rating: int | None = None,
    ) -> dict[str, Any]:
        return {
            "id": tag.id,
            "name": tag.name,
            "slug": tag.slug,
            "category_id": tag.category_id,
            "category_name": category.name if category else None,
            "category_color": category.color if category else None,
            "rating": rating,
        }

    # --- Node-Tag Rating Operations ---

    def upsert_node_tag_rating(
        self,
        session: Session,
        node_id: str,
        *,
        name: str,
        rating: int | None = None,
        category_id: str | None = None,
        actor_type: str = "user",
        actor_id: str = "owner",
    ) -> dict[str, Any]:
        node = session.get(Node, node_id)
        if node is None:
            raise NotFoundError(f"Node '{node_id}' not found")
        validated_rating = validate_tag_rating(rating)
        before = self.node_snapshot(session, node)

        tag = self.create_or_get_tag(session, name=name, category_id=category_id)
        nt = session.get(NodeTag, (node.id, tag.id))
        if nt is None:
            session.add(NodeTag(node_id=node.id, tag_id=tag.id, rating=validated_rating))
        else:
            nt.rating = validated_rating

        node.updated_at_utc = utc_now()
        session.flush()
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action="node.update",
                entity_type="node",
                entity_id=node.id,
                before_snapshot_json=before,
                after_snapshot_json=self.node_snapshot(session, node),
            )
        )
        session.commit()
        return self.get_node_detail(session, node.id)

    def remove_node_tag(
        self,
        session: Session,
        node_id: str,
        tag_id: str,
        *,
        actor_type: str = "user",
        actor_id: str = "owner",
    ) -> dict[str, Any]:
        node = session.get(Node, node_id)
        if node is None:
            raise NotFoundError(f"Node '{node_id}' not found")
        before = self.node_snapshot(session, node)
        session.execute(
            delete(NodeTag).where(NodeTag.node_id == node.id, NodeTag.tag_id == tag_id)
        )
        node.updated_at_utc = utc_now()
        session.flush()
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action="node.update",
                entity_type="node",
                entity_id=node.id,
                before_snapshot_json=before,
                after_snapshot_json=self.node_snapshot(session, node),
            )
        )
        session.commit()
        return self.get_node_detail(session, node.id)

    # --- Nodes CRUD ---

    def _fetch_node_tag_rows(
        self, session: Session, node_id: str
    ) -> list[tuple[NodeTag, Tag, TagCategory | None]]:
        return list(
            session.execute(
                select(NodeTag, Tag, TagCategory)
                .join(Tag, Tag.id == NodeTag.tag_id)
                .outerjoin(TagCategory, TagCategory.id == Tag.category_id)
                .where(NodeTag.node_id == node_id)
                .order_by(Tag.name.asc())
            ).all()
        )

    def _validate_image_resource(
        self, session: Session, resource_id: str, *, label: str
    ) -> Resource:
        res = session.get(Resource, resource_id)
        if res is None:
            raise NotFoundError(f"{label} resource '{resource_id}' not found")
        if not (res.mime_type or "").lower().startswith("image/"):
            raise ValidationError(
                f"{label} resource must be an image (got '{res.mime_type}')",
                code="INVALID_VISUAL_RESOURCE",
            )
        return res

    def _ensure_visual_resource_attached(
        self, session: Session, node_id: str, resource_id: str, *, role: str
    ) -> None:
        """Attach visual resource to node if not already linked, preserving any existing role."""
        existing = session.get(NodeResource, (node_id, resource_id))
        if existing is not None:
            return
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

    def node_snapshot(self, session: Session, node: Node) -> dict[str, Any]:
        rows = self._fetch_node_tag_rows(session, node.id)
        return {
            "id": node.id,
            "type_key": node.type_key,
            "title": node.title,
            "summary": node.summary,
            "markdown_body": node.markdown_body,
            "properties": dict(node.properties_json or {}),
            "lifecycle_state": node.lifecycle_state,
            "cover_resource_id": node.cover_resource_id,
            "cover_portrait_resource_id": node.cover_portrait_resource_id,
            "icon_resource_id": node.icon_resource_id,
            "default_launch_target_id": node.default_launch_target_id,
            "tag_names": sorted(t.name for _nt, t, _cat in rows),
            "tag_ratings": [
                {"name": t.name, "rating": nt.rating, "category_id": t.category_id}
                for nt, t, _cat in rows
            ],
        }

    def create_node(
        self,
        session: Session,
        *,
        type_key: str,
        title: str,
        summary: str = "",
        markdown_body: str = "",
        properties: dict[str, Any] | None = None,
        lifecycle_state: str = "active",
        cover_resource_id: str | None = None,
        cover_portrait_resource_id: str | None = None,
        icon_resource_id: str | None = None,
        tags: list[str] | None = None,
        tag_ratings: list[dict[str, Any]] | None = None,
        actor_type: str = "user",
        actor_id: str = "owner",
        proposal_id: str | None = None,
        record_audit: bool = True,
        commit: bool = True,
    ) -> dict[str, Any]:
        cleaned_title = title.strip()
        if not cleaned_title:
            raise ValidationError("Node title must not be empty")
        if lifecycle_state not in VALID_LIFECYCLE_STATES:
            raise ValidationError(
                f"Invalid lifecycle_state '{lifecycle_state}'",
                details={"allowed": sorted(VALID_LIFECYCLE_STATES)},
            )
        schema = self.get_schema(session, type_key)
        validated_props = validate_properties_against_schema(
            properties or {}, schema.fields_schema_json or {}
        )
        if cover_resource_id:
            self._validate_image_resource(session, cover_resource_id, label="Cover")
        if cover_portrait_resource_id:
            self._validate_image_resource(
                session, cover_portrait_resource_id, label="Portrait cover"
            )
        if icon_resource_id:
            self._validate_image_resource(session, icon_resource_id, label="Icon")

        normalized_tags = normalize_tag_entries(tags=tags, tag_ratings=tag_ratings)

        node = Node(
            type_key=schema.type_key,
            title=cleaned_title,
            summary=summary or "",
            markdown_body=markdown_body or "",
            properties_json=validated_props,
            lifecycle_state=lifecycle_state,
            cover_resource_id=cover_resource_id,
            cover_portrait_resource_id=cover_portrait_resource_id,
            icon_resource_id=icon_resource_id,
        )
        session.add(node)
        session.flush()

        if cover_resource_id:
            self._ensure_visual_resource_attached(
                session, node.id, cover_resource_id, role="cover_landscape"
            )
        if cover_portrait_resource_id:
            self._ensure_visual_resource_attached(
                session, node.id, cover_portrait_resource_id, role="cover_portrait"
            )
        if icon_resource_id:
            self._ensure_visual_resource_attached(
                session, node.id, icon_resource_id, role="icon"
            )

        if normalized_tags:
            self._replace_node_tags(session, node.id, normalized_tags)

        self._sync_wikilinks(session, node)
        sync_node_fts(session, node)

        if record_audit:
            session.add(
                AuditLog(
                    actor_type=actor_type,
                    actor_id=actor_id,
                    action="node.create",
                    entity_type="node",
                    entity_id=node.id,
                    before_snapshot_json=None,
                    after_snapshot_json=self.node_snapshot(session, node),
                    proposal_id=proposal_id,
                )
            )

        if commit:
            session.commit()
            session.refresh(node)
        else:
            session.flush()
        return self.get_node_detail(session, node.id)

    def update_node(
        self,
        session: Session,
        node_id: str,
        *,
        type_key: str | None = None,
        title: str | None = None,
        summary: str | None = None,
        markdown_body: str | None = None,
        properties: dict[str, Any] | None = None,
        merge_properties: bool = False,
        lifecycle_state: str | None = None,
        cover_resource_id: str | None = None,
        clear_cover: bool = False,
        cover_portrait_resource_id: str | None = None,
        clear_cover_portrait: bool = False,
        icon_resource_id: str | None = None,
        clear_icon: bool = False,
        default_launch_target_id: str | None = None,
        clear_default_launch_target: bool = False,
        tags: list[str] | None = None,
        add_tags: list[str] | None = None,
        tag_ratings: list[dict[str, Any]] | None = None,
        replace_tag_ratings: bool = False,
        actor_type: str = "user",
        actor_id: str = "owner",
        proposal_id: str | None = None,
        record_audit: bool = True,
        commit: bool = True,
    ) -> dict[str, Any]:
        node = session.get(Node, node_id)
        if node is None:
            raise NotFoundError(f"Node '{node_id}' not found")

        before = self.node_snapshot(session, node)

        target_type_key = type_key or node.type_key
        schema = self.get_schema(session, target_type_key)
        node.type_key = schema.type_key

        if title is not None:
            cleaned = title.strip()
            if not cleaned:
                raise ValidationError("Node title must not be empty")
            node.title = cleaned
        if summary is not None:
            node.summary = summary
        if markdown_body is not None:
            node.markdown_body = markdown_body
        if lifecycle_state is not None:
            if lifecycle_state not in VALID_LIFECYCLE_STATES:
                raise ValidationError(f"Invalid lifecycle_state '{lifecycle_state}'")
            node.lifecycle_state = lifecycle_state
        if clear_cover:
            node.cover_resource_id = None
        elif cover_resource_id is not None:
            self._validate_image_resource(session, cover_resource_id, label="Cover")
            node.cover_resource_id = cover_resource_id
            self._ensure_visual_resource_attached(
                session, node.id, cover_resource_id, role="cover_landscape"
            )
        if clear_cover_portrait:
            node.cover_portrait_resource_id = None
        elif cover_portrait_resource_id is not None:
            self._validate_image_resource(
                session, cover_portrait_resource_id, label="Portrait cover"
            )
            node.cover_portrait_resource_id = cover_portrait_resource_id
            self._ensure_visual_resource_attached(
                session, node.id, cover_portrait_resource_id, role="cover_portrait"
            )
        if clear_icon:
            node.icon_resource_id = None
        elif icon_resource_id is not None:
            self._validate_image_resource(session, icon_resource_id, label="Icon")
            node.icon_resource_id = icon_resource_id
            self._ensure_visual_resource_attached(
                session, node.id, icon_resource_id, role="icon"
            )
        if clear_default_launch_target:
            node.default_launch_target_id = None
        elif default_launch_target_id is not None:
            lt = session.get(NodeLaunchTarget, default_launch_target_id)
            if lt is None or lt.node_id != node.id:
                raise NotFoundError(
                    f"Launch target '{default_launch_target_id}' not found on node '{node.id}'"
                )
            node.default_launch_target_id = lt.id

        if properties is not None:
            if merge_properties:
                merged = dict(node.properties_json or {})
                merged.update(properties)
                candidate_props = merged
            else:
                candidate_props = properties
            node.properties_json = validate_properties_against_schema(
                candidate_props, schema.fields_schema_json or {}
            )
        elif type_key is not None and type_key != before["type_key"]:
            node.properties_json = validate_properties_against_schema(
                dict(node.properties_json or {}), schema.fields_schema_json or {}
            )

        # Tag / tag_ratings handling (preserving existing ratings when only updating names)
        existing_rating_map = {
            item["name"].lower(): item["rating"] for item in before.get("tag_ratings", [])
        }
        if replace_tag_ratings and tag_ratings is not None:
            normalized = normalize_tag_entries(tag_ratings=tag_ratings)
            self._replace_node_tags(session, node.id, normalized)
        elif tags is not None:
            entries = []
            for raw in tags:
                cleaned = raw.strip()
                if cleaned:
                    entries.append(
                        {
                            "name": cleaned,
                            "rating": existing_rating_map.get(cleaned.lower()),
                            "category_id": None,
                        }
                    )
            if tag_ratings:
                for item in normalize_tag_entries(tag_ratings=tag_ratings):
                    matched = False
                    for existing_entry in entries:
                        if existing_entry["name"].lower() == item["name"].lower():
                            existing_entry["rating"] = item["rating"]
                            existing_entry["category_id"] = item["category_id"]
                            matched = True
                            break
                    if not matched:
                        entries.append(item)
            self._replace_node_tags(session, node.id, entries)
        elif add_tags or tag_ratings:
            merged_map: dict[str, dict[str, Any]] = {
                item["name"].lower(): dict(item) for item in before.get("tag_ratings", [])
            }
            for raw in add_tags or []:
                cleaned = raw.strip()
                if cleaned:
                    merged_map.setdefault(
                        cleaned.lower(),
                        {"name": cleaned, "rating": None, "category_id": None},
                    )
            for item in normalize_tag_entries(tag_ratings=tag_ratings):
                merged_map[item["name"].lower()] = item
            self._replace_node_tags(session, node.id, list(merged_map.values()))

        node.updated_at_utc = utc_now()
        session.flush()
        self._sync_wikilinks(session, node)
        sync_node_fts(session, node)

        if record_audit:
            session.add(
                AuditLog(
                    actor_type=actor_type,
                    actor_id=actor_id,
                    action="node.update",
                    entity_type="node",
                    entity_id=node.id,
                    before_snapshot_json=before,
                    after_snapshot_json=self.node_snapshot(session, node),
                    proposal_id=proposal_id,
                )
            )

        if commit:
            session.commit()
            session.refresh(node)
        else:
            session.flush()
        return self.get_node_detail(session, node.id)

    def set_node_visuals(
        self,
        session: Session,
        node_id: str,
        *,
        cover_resource_id: str | None = None,
        clear_cover: bool = False,
        cover_portrait_resource_id: str | None = None,
        clear_cover_portrait: bool = False,
        icon_resource_id: str | None = None,
        clear_icon: bool = False,
        actor_type: str = "user",
        actor_id: str = "owner",
        proposal_id: str | None = None,
        record_audit: bool = True,
        commit: bool = True,
    ) -> dict[str, Any]:
        """Unified visual slot setter (nodes scalar FKs are the SSOT)."""
        return self.update_node(
            session,
            node_id,
            cover_resource_id=cover_resource_id,
            clear_cover=clear_cover,
            cover_portrait_resource_id=cover_portrait_resource_id,
            clear_cover_portrait=clear_cover_portrait,
            icon_resource_id=icon_resource_id,
            clear_icon=clear_icon,
            actor_type=actor_type,
            actor_id=actor_id,
            proposal_id=proposal_id,
            record_audit=record_audit,
            commit=commit,
        )

    def delete_node(
        self,
        session: Session,
        node_id: str,
        *,
        actor_type: str = "user",
        actor_id: str = "owner",
    ) -> None:
        node = session.get(Node, node_id)
        if node is None:
            raise NotFoundError(f"Node '{node_id}' not found")
        before = self.node_snapshot(session, node)
        delete_node_fts(session, node.id)
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action="node.delete",
                entity_type="node",
                entity_id=node.id,
                before_snapshot_json=before,
                after_snapshot_json=None,
            )
        )
        session.delete(node)
        session.commit()

    def _replace_node_tags(
        self, session: Session, node_id: str, entries: list[dict[str, Any]]
    ) -> None:
        session.execute(delete(NodeTag).where(NodeTag.node_id == node_id))
        seen_ids: set[str] = set()
        for item in entries:
            cleaned = str(item["name"]).strip()
            if not cleaned:
                continue
            rating = validate_tag_rating(item.get("rating"))
            tag = self.create_or_get_tag(
                session, name=cleaned, category_id=item.get("category_id")
            )
            if tag.id not in seen_ids:
                seen_ids.add(tag.id)
                session.add(NodeTag(node_id=node_id, tag_id=tag.id, rating=rating))

    # --- WikiLink Sync & Explicit Links ---

    def _sync_wikilinks(self, session: Session, node: Node) -> None:
        """Incrementally sync origin='wiki_link' edges from Markdown without touching manual/AI links."""
        parsed = extract_wikilinks(node.markdown_body or "")
        desired: dict[tuple[str, str], dict[str, Any]] = {}

        for wl in parsed:
            target: Node | None = None
            if wl.is_explicit_id:
                target = session.get(Node, wl.target)
            else:
                target = session.scalars(
                    select(Node).where(func.lower(Node.title) == wl.target.lower())
                ).first()
                if target is None:
                    target = session.get(Node, wl.target)
            if target is None or target.id == node.id:
                continue
            desired[(target.id, wl.relation_type)] = {"raw_target": wl.target}

        existing_rows = session.scalars(
            select(NodeLink).where(
                NodeLink.source_node_id == node.id,
                NodeLink.origin == "wiki_link",
            )
        ).all()

        existing_map = {(r.target_node_id, r.relation_type): r for r in existing_rows}

        for key, row in existing_map.items():
            if key not in desired:
                session.delete(row)

        for (target_id, relation_type), meta in desired.items():
            if (target_id, relation_type) not in existing_map:
                session.add(
                    NodeLink(
                        source_node_id=node.id,
                        target_node_id=target_id,
                        relation_type=relation_type,
                        metadata_json=meta,
                        origin="wiki_link",
                    )
                )

    def create_link(
        self,
        session: Session,
        *,
        source_node_id: str,
        target_node_id: str,
        relation_type: str = "related",
        metadata: dict[str, Any] | None = None,
        origin: str = "manual",
        actor_type: str = "user",
        actor_id: str = "owner",
        proposal_id: str | None = None,
    ) -> dict[str, Any]:
        if source_node_id == target_node_id:
            raise ValidationError("Cannot link a node to itself")
        if session.get(Node, source_node_id) is None:
            raise NotFoundError(f"Source node '{source_node_id}' not found")
        if session.get(Node, target_node_id) is None:
            raise NotFoundError(f"Target node '{target_node_id}' not found")
        rel = relation_type.strip() or "related"

        existing = session.scalars(
            select(NodeLink).where(
                and_(
                    NodeLink.source_node_id == source_node_id,
                    NodeLink.target_node_id == target_node_id,
                    NodeLink.relation_type == rel,
                    NodeLink.origin == origin,
                )
            )
        ).first()
        if existing is not None:
            return self.serialize_link(session, existing)

        link = NodeLink(
            source_node_id=source_node_id,
            target_node_id=target_node_id,
            relation_type=rel,
            metadata_json=metadata or {},
            origin=origin,
        )
        session.add(link)
        session.flush()
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action="link.create",
                entity_type="node_link",
                entity_id=link.id,
                before_snapshot_json=None,
                after_snapshot_json={
                    "id": link.id,
                    "source_node_id": source_node_id,
                    "target_node_id": target_node_id,
                    "relation_type": rel,
                    "origin": origin,
                },
                proposal_id=proposal_id,
            )
        )
        session.commit()
        session.refresh(link)
        return self.serialize_link(session, link)

    def delete_link(self, session: Session, link_id: str) -> None:
        link = session.get(NodeLink, link_id)
        if link is None:
            raise NotFoundError(f"NodeLink '{link_id}' not found")
        session.delete(link)
        session.commit()

    def serialize_link(self, session: Session, link: NodeLink) -> dict[str, Any]:
        src = session.get(Node, link.source_node_id)
        dst = session.get(Node, link.target_node_id)
        return {
            "id": link.id,
            "source_node_id": link.source_node_id,
            "source_title": src.title if src else "",
            "target_node_id": link.target_node_id,
            "target_title": dst.title if dst else "",
            "relation_type": link.relation_type,
            "metadata": link.metadata_json,
            "origin": link.origin,
            "created_at_utc": _serialize_dt(link.created_at_utc),
        }

    # --- Querying & Detail Serialization ---

    def list_nodes(
        self,
        session: Session,
        *,
        q: str | None = None,
        type_key: str | None = None,
        lifecycle_state: str | None = "active",
        tag: str | None = None,
        rating_min: int | None = None,
        rating_max: int | None = None,
        sort: str = "updated_desc",
        page: int = 1,
        page_size: int = 30,
    ) -> dict[str, Any]:
        if sort not in VALID_SORT_KEYS:
            raise ValidationError(
                f"Invalid sort '{sort}'", details={"allowed": sorted(VALID_SORT_KEYS)}
            )
        validate_tag_rating(rating_min)
        validate_tag_rating(rating_max)
        if rating_min is not None and rating_max is not None and rating_min > rating_max:
            raise ValidationError(
                "rating_min cannot be greater than rating_max",
                code="RATING_RANGE_INVALID",
            )

        stmt = select(Node)
        count_stmt = select(func.count()).select_from(Node)

        filters = []
        if lifecycle_state and lifecycle_state != "all":
            filters.append(Node.lifecycle_state == lifecycle_state)
        if type_key:
            filters.append(Node.type_key == type_key)

        if tag or rating_min is not None or rating_max is not None:
            nt_filters = []
            if tag:
                nt_filters.append(
                    or_(Tag.id == tag, Tag.name == tag, Tag.slug == tag.lower())
                )
            if rating_min is not None:
                nt_filters.append(NodeTag.rating.is_not(None))
                nt_filters.append(NodeTag.rating >= rating_min)
            if rating_max is not None:
                nt_filters.append(NodeTag.rating.is_not(None))
                nt_filters.append(NodeTag.rating <= rating_max)

            tag_sub = (
                select(NodeTag.node_id)
                .join(Tag, Tag.id == NodeTag.tag_id)
                .where(*nt_filters)
            )
            filters.append(Node.id.in_(tag_sub))

        if q and q.strip():
            matched_ids = self._search_fts_ids(session, q.strip())
            if not matched_ids:
                return {
                    "items": [],
                    "total": 0,
                    "page": page,
                    "page_size": page_size,
                    "has_more": False,
                }
            filters.append(Node.id.in_(matched_ids))

        if filters:
            stmt = stmt.where(*filters)
            count_stmt = count_stmt.where(*filters)

        total = int(session.scalar(count_stmt) or 0)
        offset = (page - 1) * page_size

        if sort == "rating_desc":
            avg_sub = (
                select(
                    NodeTag.node_id.label("nid"),
                    func.avg(NodeTag.rating).label("avg_rating"),
                )
                .where(NodeTag.rating.is_not(None))
                .group_by(NodeTag.node_id)
                .subquery()
            )
            stmt = stmt.outerjoin(avg_sub, avg_sub.c.nid == Node.id).order_by(
                avg_sub.c.avg_rating.is_(None).asc(),
                avg_sub.c.avg_rating.desc(),
                Node.updated_at_utc.desc(),
            )
        elif sort == "created_desc":
            stmt = stmt.order_by(Node.created_at_utc.desc())
        elif sort == "title_asc":
            stmt = stmt.order_by(func.lower(Node.title).asc())
        else:
            stmt = stmt.order_by(Node.updated_at_utc.desc())

        nodes = session.scalars(stmt.offset(offset).limit(page_size)).all()
        items = [self._serialize_node_summary(session, n) for n in nodes]
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "has_more": offset + len(items) < total,
        }

    def _search_fts_ids(self, session: Session, query_text: str) -> list[str]:
        tokens = [t for t in re.split(r"\s+", query_text) if t]
        fts_ids: set[str] = set()
        if tokens:
            fts_query = " AND ".join(f'"{tok.replace(chr(34), "")}"*' for tok in tokens)
            try:
                rows = session.execute(
                    text("SELECT node_id FROM nodes_fts WHERE nodes_fts MATCH :q LIMIT 500"),
                    {"q": fts_query},
                ).fetchall()
                fts_ids.update(r[0] for r in rows)
            except Exception:
                pass

        like_pat = f"%{query_text}%"
        like_rows = session.scalars(
            select(Node.id)
            .where(
                or_(
                    Node.title.ilike(like_pat),
                    Node.summary.ilike(like_pat),
                    Node.markdown_body.ilike(like_pat),
                )
            )
            .limit(500)
        ).all()
        fts_ids.update(like_rows)
        return list(fts_ids)

    def _serialize_node_summary(self, session: Session, node: Node) -> dict[str, Any]:
        tag_rows = self._fetch_node_tag_rows(session, node.id)
        serialized_tags = [
            self.serialize_tag(t, category=cat, rating=nt.rating)
            for nt, t, cat in tag_rows
        ]
        rated_values = [nt.rating for nt, _t, _cat in tag_rows if nt.rating is not None]
        avg_rating = (
            round(sum(rated_values) / len(rated_values), 2) if rated_values else None
        )

        res_count = int(
            session.scalar(
                select(func.count())
                .select_from(NodeResource)
                .where(NodeResource.node_id == node.id)
            )
            or 0
        )
        link_count = int(
            session.scalar(
                select(func.count())
                .select_from(NodeLink)
                .where(
                    or_(
                        NodeLink.source_node_id == node.id,
                        NodeLink.target_node_id == node.id,
                    )
                )
            )
            or 0
        )
        return {
            "id": node.id,
            "type_key": node.type_key,
            "title": node.title,
            "summary": node.summary,
            "properties": node.properties_json or {},
            "lifecycle_state": node.lifecycle_state,
            "cover_resource_id": node.cover_resource_id,
            "cover_portrait_resource_id": node.cover_portrait_resource_id,
            "icon_resource_id": node.icon_resource_id,
            "default_launch_target_id": node.default_launch_target_id,
            "default_launch_target": self._resolve_effective_default_launch_target(session, node),
            "tags": serialized_tags,
            "average_tag_rating": avg_rating,
            "rated_tag_count": len(rated_values),
            "resource_count": res_count,
            "link_count": link_count,
            "created_at_utc": _serialize_dt(node.created_at_utc),
            "updated_at_utc": _serialize_dt(node.updated_at_utc),
        }

    def _is_resource_executable(self, res: Resource) -> bool:
        return (
            Path(res.display_name).suffix.lower() in _EXECUTABLE_SUFFIXES
            or Path(res.normalized_rel_path).suffix.lower() in _EXECUTABLE_SUFFIXES
        )

    def _validate_external_uri_for_target(
        self,
        uri: str,
        *,
        platform_key: str | None = None,
        provider_plugin_id: str | None = None,
    ) -> tuple[str, str | None, str | None]:
        """Validate URI and resolve traceable (cleaned_uri, platform_key, provider_plugin_id)."""
        cleaned = uri.strip()
        ok_syntax, syntax_err, scheme = validate_uri_syntax(cleaned)
        if not ok_syntax:
            raise ValidationError(syntax_err or "Invalid URI syntax", code="INVALID_URI")

        if scheme in ("http", "https"):
            if provider_plugin_id is not None:
                if self.plugin_kernel is None:
                    raise ValidationError(
                        "Provider-bound URI requires an active plugin registry",
                        code="PROTOCOL_NOT_AUTHORIZED",
                    )
                ok, err = self.plugin_kernel.validate_protocol_uri(
                    cleaned,
                    platform_key=platform_key,
                    provider_plugin_id=provider_plugin_id,
                )
                if not ok:
                    raise ValidationError(
                        err or "Provider plugin is unavailable", code="PROTOCOL_NOT_AUTHORIZED"
                    )
                return cleaned, platform_key, provider_plugin_id
            # Independent web URL: normalize provider fields to None
            return cleaned, None, None

        if self.plugin_kernel is None:
            raise ValidationError(
                f"Protocol scheme '{scheme}' requires an active platform plugin",
                code="PROTOCOL_NOT_AUTHORIZED",
            )
        ok, err = self.plugin_kernel.validate_protocol_uri(
            cleaned,
            platform_key=platform_key,
            provider_plugin_id=provider_plugin_id,
        )
        if not ok:
            raise ValidationError(err or "Unauthorized URI scheme", code="PROTOCOL_NOT_AUTHORIZED")

        # Resolve concrete provider_plugin_id and platform_key for live availability tracking
        resolved_platform = platform_key
        resolved_provider = provider_plugin_id
        for item in self.plugin_kernel.list_platforms():
            if provider_plugin_id and item["provider_plugin_id"] != provider_plugin_id:
                continue
            if platform_key and item["platform_key"].lower() != platform_key.strip().lower():
                continue
            if scheme in [s.lower() for s in item.get("allowed_schemes", [])]:
                resolved_platform = item["platform_key"]
                resolved_provider = item["provider_plugin_id"]
                break
        return cleaned, resolved_platform, resolved_provider

    def _serialize_launch_target(
        self, session: Session, target: NodeLaunchTarget, *, is_default: bool
    ) -> dict[str, Any]:
        available = True
        unavailable_reason: str | None = None
        display_name: str | None = None
        normalized_rel_path: str | None = None
        root_name: str | None = None

        if target.target_type == "linked_executable":
            res = session.get(Resource, target.resource_id) if target.resource_id else None
            nr = (
                session.get(NodeResource, (target.node_id, target.resource_id))
                if target.resource_id
                else None
            )
            if res is None or nr is None:
                available = False
                unavailable_reason = "关联的可执行文件已解绑或不存在"
            elif res.storage_mode != "linked":
                available = False
                unavailable_reason = "托管目录中的可执行文件禁止直接运行"
            elif not self._is_resource_executable(res):
                available = False
                unavailable_reason = "关联资源不再是可执行文件"
            else:
                display_name = res.display_name
                normalized_rel_path = res.normalized_rel_path
                root = session.get(LibraryRoot, res.root_id) if res.root_id else None
                root_name = root.name if root else None
                if root is None or not root.enabled or not Path(root.abs_path).exists():
                    available = False
                    unavailable_reason = "所属本地媒体库根目录离线或已禁用"
                elif res.availability != "available":
                    available = False
                    unavailable_reason = "本地可执行文件当前不可用"
                else:
                    try:
                        abs_file, _ = resolve_safe_path_under_root(
                            Path(root.abs_path), res.normalized_rel_path
                        )
                        if not abs_file.is_file():
                            available = False
                            unavailable_reason = "本地可执行文件在磁盘上不存在或已被移动"
                    except Exception:
                        available = False
                        unavailable_reason = "本地可执行文件路径校验失败"
        elif target.target_type == "external_uri":
            uri = (target.uri or "").strip()
            if self.plugin_kernel is not None:
                ok, reason = self.plugin_kernel.validate_protocol_uri(
                    uri,
                    platform_key=target.platform_key,
                    provider_plugin_id=target.provider_plugin_id,
                )
                if not ok:
                    available = False
                    unavailable_reason = (
                        f"提供方平台插件已停用或链接不可用（{reason or 'protocol revoked'}）"
                    )
            else:
                ok_syntax, reason, scheme = validate_uri_syntax(uri)
                if not ok_syntax or scheme not in ("http", "https") or target.provider_plugin_id:
                    available = False
                    unavailable_reason = reason or "平台插件注册表不可用或链接格式无效"
        else:
            available = False
            unavailable_reason = f"未知启动目标类型 '{target.target_type}'"

        return {
            "id": target.id,
            "node_id": target.node_id,
            "target_type": target.target_type,
            "label": target.label,
            "resource_id": target.resource_id,
            "display_name": display_name,
            "normalized_rel_path": normalized_rel_path,
            "root_name": root_name,
            "uri": target.uri,
            "platform_key": target.platform_key,
            "provider_plugin_id": target.provider_plugin_id,
            "sort_order": target.sort_order,
            "is_default": is_default,
            "is_fallback": False,
            "available": available,
            "unavailable_reason": unavailable_reason,
            "created_at_utc": _serialize_dt(target.created_at_utc),
            "updated_at_utc": _serialize_dt(target.updated_at_utc),
        }

    def _resolve_effective_default_launch_target(
        self, session: Session, node: Node
    ) -> dict[str, Any] | None:
        # 1. Explicit default launch target always wins (never silently fallback if disabled)
        if node.default_launch_target_id:
            target = session.get(NodeLaunchTarget, node.default_launch_target_id)
            if target is not None and target.node_id == node.id:
                return self._serialize_launch_target(session, target, is_default=True)

        # 2. Deterministic fallback from active platform plugin when no explicit default is set
        if self.plugin_kernel is not None:
            ext = (node.properties_json or {}).get("external_ref")
            if isinstance(ext, dict):
                platform = str(ext.get("platform", "")).strip()
                ext_id = str(ext.get("id", "")).strip()
                if platform and ext_id:
                    resolved = self.plugin_kernel.resolve_platform_launch(platform, ext_id)
                    if resolved and resolved.get("launch_uri"):
                        return {
                            "id": None,
                            "node_id": node.id,
                            "target_type": "external_uri",
                            "label": resolved["launch_label"],
                            "resource_id": None,
                            "display_name": resolved["display_name"],
                            "normalized_rel_path": None,
                            "root_name": None,
                            "uri": resolved["launch_uri"],
                            "platform_key": resolved["platform_key"],
                            "provider_plugin_id": resolved["provider_plugin_id"],
                            "sort_order": 0,
                            "is_default": True,
                            "is_fallback": True,
                            "available": True,
                            "unavailable_reason": None,
                            "created_at_utc": None,
                            "updated_at_utc": None,
                        }
        return None

    def list_launch_targets(self, session: Session, node_id: str) -> dict[str, Any]:
        node = session.get(Node, node_id)
        if node is None:
            raise NotFoundError(f"Node '{node_id}' not found")
        rows = session.scalars(
            select(NodeLaunchTarget)
            .where(NodeLaunchTarget.node_id == node.id)
            .order_by(NodeLaunchTarget.sort_order.asc(), NodeLaunchTarget.created_at_utc.asc())
        ).all()
        items = [
            self._serialize_launch_target(
                session, r, is_default=(r.id == node.default_launch_target_id)
            )
            for r in rows
        ]
        return {
            "items": items,
            "default_launch_target_id": node.default_launch_target_id,
            "effective_default": self._resolve_effective_default_launch_target(session, node),
        }

    def create_launch_target(
        self,
        session: Session,
        node_id: str,
        *,
        target_type: str,
        label: str,
        resource_id: str | None = None,
        uri: str | None = None,
        platform_key: str | None = None,
        provider_plugin_id: str | None = None,
        sort_order: int = 0,
        set_as_default: bool = False,
        actor_type: str = "user",
        actor_id: str = "owner",
    ) -> dict[str, Any]:
        node = session.get(Node, node_id)
        if node is None:
            raise NotFoundError(f"Node '{node_id}' not found")
        if target_type not in VALID_LAUNCH_TARGET_TYPES:
            raise ValidationError(
                f"Invalid target_type '{target_type}'",
                details={"allowed": sorted(VALID_LAUNCH_TARGET_TYPES)},
            )
        cleaned_label = label.strip()
        if not cleaned_label:
            raise ValidationError("Launch target label must not be empty")

        cleaned_uri: str | None = None
        resolved_platform: str | None = platform_key
        resolved_provider: str | None = provider_plugin_id
        resolved_resource_id: str | None = None

        if target_type == "linked_executable":
            if not resource_id or uri:
                raise ValidationError(
                    "linked_executable requires resource_id and must not specify uri"
                )
            res = session.get(Resource, resource_id)
            if res is None:
                raise NotFoundError(f"Resource '{resource_id}' not found")
            if session.get(NodeResource, (node.id, res.id)) is None:
                raise ValidationError(
                    "Resource must be attached to this node before adding as launch target",
                    code="RESOURCE_NOT_ATTACHED",
                )
            if res.storage_mode != "linked":
                raise ForbiddenError(
                    "Managed vault executables cannot be configured as launch targets",
                    code="EXECUTABLE_MANAGED_OPEN_FORBIDDEN",
                )
            if not self._is_resource_executable(res):
                raise ValidationError(
                    f"Resource '{res.display_name}' is not a supported executable",
                    code="NOT_EXECUTABLE_RESOURCE",
                )
            resolved_resource_id = res.id
            resolved_platform = None
            resolved_provider = None
        else:
            if not uri or resource_id:
                raise ValidationError("external_uri requires uri and must not specify resource_id")
            cleaned_uri, resolved_platform, resolved_provider = (
                self._validate_external_uri_for_target(
                    uri,
                    platform_key=platform_key,
                    provider_plugin_id=provider_plugin_id,
                )
            )

        before = self.node_snapshot(session, node)
        target = NodeLaunchTarget(
            node_id=node.id,
            target_type=target_type,
            label=cleaned_label,
            resource_id=resolved_resource_id,
            uri=cleaned_uri,
            platform_key=resolved_platform,
            provider_plugin_id=resolved_provider,
            sort_order=sort_order,
        )
        session.add(target)
        session.flush()
        if set_as_default:
            node.default_launch_target_id = target.id
            node.updated_at_utc = utc_now()
            session.flush()

        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action="node.launch_target.create",
                entity_type="node",
                entity_id=node.id,
                before_snapshot_json=before,
                after_snapshot_json=self.node_snapshot(session, node),
            )
        )
        session.commit()
        session.refresh(target)
        return self._serialize_launch_target(
            session, target, is_default=(node.default_launch_target_id == target.id)
        )

    def update_launch_target(
        self,
        session: Session,
        node_id: str,
        target_id: str,
        *,
        label: str | None = None,
        uri: str | None = None,
        sort_order: int | None = None,
        actor_type: str = "user",
        actor_id: str = "owner",
    ) -> dict[str, Any]:
        node = session.get(Node, node_id)
        if node is None:
            raise NotFoundError(f"Node '{node_id}' not found")
        target = session.get(NodeLaunchTarget, target_id)
        if target is None or target.node_id != node.id:
            raise NotFoundError(f"Launch target '{target_id}' not found on node '{node.id}'")
        before = self.node_snapshot(session, node)
        if label is not None:
            cleaned = label.strip()
            if not cleaned:
                raise ValidationError("Launch target label must not be empty")
            target.label = cleaned
        if uri is not None:
            if target.target_type != "external_uri":
                raise ValidationError("Cannot set uri on a linked_executable target")
            cleaned_new = uri.strip()
            try:
                old_scheme = (urlsplit((target.uri or "").strip()).scheme or "").lower()
            except ValueError:
                old_scheme = ""
            try:
                new_scheme = (urlsplit(cleaned_new).scheme or "").lower()
            except ValueError:
                new_scheme = ""
            # Only drop old protocol provider binding when transitioning from a non-http(s) scheme to http(s);
            # preserve & revalidate existing provider binding when updating a provider-bound http(s) target.
            if old_scheme not in ("http", "https") and new_scheme in ("http", "https"):
                next_platform = None
                next_provider = None
            else:
                next_platform = target.platform_key
                next_provider = target.provider_plugin_id
            cleaned_uri, resolved_platform, resolved_provider = (
                self._validate_external_uri_for_target(
                    cleaned_new,
                    platform_key=next_platform,
                    provider_plugin_id=next_provider,
                )
            )
            target.uri = cleaned_uri
            target.platform_key = resolved_platform
            target.provider_plugin_id = resolved_provider
        if sort_order is not None:
            target.sort_order = sort_order
        target.updated_at_utc = utc_now()
        session.flush()
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action="node.launch_target.update",
                entity_type="node",
                entity_id=node.id,
                before_snapshot_json=before,
                after_snapshot_json=self.node_snapshot(session, node),
            )
        )
        session.commit()
        session.refresh(target)
        return self._serialize_launch_target(
            session, target, is_default=(node.default_launch_target_id == target.id)
        )

    def delete_launch_target(
        self,
        session: Session,
        node_id: str,
        target_id: str,
        *,
        actor_type: str = "user",
        actor_id: str = "owner",
    ) -> None:
        node = session.get(Node, node_id)
        if node is None:
            raise NotFoundError(f"Node '{node_id}' not found")
        target = session.get(NodeLaunchTarget, target_id)
        if target is None or target.node_id != node.id:
            raise NotFoundError(f"Launch target '{target_id}' not found on node '{node.id}'")
        before = self.node_snapshot(session, node)
        if node.default_launch_target_id == target.id:
            node.default_launch_target_id = None
            node.updated_at_utc = utc_now()
        session.delete(target)
        session.flush()
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action="node.launch_target.delete",
                entity_type="node",
                entity_id=node.id,
                before_snapshot_json=before,
                after_snapshot_json=self.node_snapshot(session, node),
            )
        )
        session.commit()

    def get_node_detail(self, session: Session, node_id: str) -> dict[str, Any]:
        node = session.get(Node, node_id)
        if node is None:
            raise NotFoundError(f"Node '{node_id}' not found")
        summary = self._serialize_node_summary(session, node)

        outgoing = session.scalars(
            select(NodeLink).where(NodeLink.source_node_id == node.id)
        ).all()
        incoming = session.scalars(
            select(NodeLink).where(NodeLink.target_node_id == node.id)
        ).all()

        nr_rows = session.execute(
            select(NodeResource, Resource)
            .join(Resource, Resource.id == NodeResource.resource_id)
            .where(NodeResource.node_id == node.id)
            .order_by(NodeResource.sort_order.asc())
        ).all()

        resources = [
            {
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
                "is_executable": (
                    Path(res.display_name).suffix.lower() in _EXECUTABLE_SUFFIXES
                    or Path(res.normalized_rel_path).suffix.lower() in _EXECUTABLE_SUFFIXES
                ),
                "role": nr.role,
                "sort_order": nr.sort_order,
                "created_at_utc": _serialize_dt(res.created_at_utc),
            }
            for nr, res in nr_rows
        ]

        summary["markdown_body"] = node.markdown_body
        summary["outgoing_links"] = [self.serialize_link(session, link) for link in outgoing]
        summary["incoming_links"] = [self.serialize_link(session, link) for link in incoming]
        summary["resources"] = resources
        summary["launch_targets"] = self.list_launch_targets(session, node.id)["items"]
        return summary
