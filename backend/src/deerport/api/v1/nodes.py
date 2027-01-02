"""Nodes, NodeTypeSchemas, Bidirectional Links, and Tags endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from deerport.api.deps import (
    AppContainer,
    get_container,
    get_db_session,
    require_owner_session,
    require_scope,
)
from deerport.services.auth_service import Principal

router = APIRouter(tags=["nodes"])


class UpsertSchemaBody(BaseModel):
    type_key: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=1, max_length=120)
    icon: str = Field(default="box", max_length=64)
    fields_schema: dict[str, Any] = Field(default_factory=dict)


class TagRatingInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    rating: int | None = Field(default=None, ge=1, le=10)
    category_id: str | None = None


class CreateNodeBody(BaseModel):
    type_key: str = "item"
    title: str = Field(min_length=1, max_length=300)
    summary: str = ""
    markdown_body: str = ""
    properties: dict[str, Any] = Field(default_factory=dict)
    lifecycle_state: str = "active"
    cover_resource_id: str | None = None
    cover_portrait_resource_id: str | None = None
    icon_resource_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    tag_ratings: list[TagRatingInput] | None = None


class UpdateNodeBody(BaseModel):
    type_key: str | None = None
    title: str | None = None
    summary: str | None = None
    markdown_body: str | None = None
    properties: dict[str, Any] | None = None
    merge_properties: bool = False
    lifecycle_state: str | None = None
    cover_resource_id: str | None = None
    clear_cover: bool = False
    cover_portrait_resource_id: str | None = None
    clear_cover_portrait: bool = False
    icon_resource_id: str | None = None
    clear_icon: bool = False
    default_launch_target_id: str | None = None
    clear_default_launch_target: bool = False
    tags: list[str] | None = None
    add_tags: list[str] | None = None
    tag_ratings: list[TagRatingInput] | None = None
    replace_tag_ratings: bool = False


class SetNodeVisualsBody(BaseModel):
    cover_resource_id: str | None = None
    clear_cover: bool = False
    cover_portrait_resource_id: str | None = None
    clear_cover_portrait: bool = False
    icon_resource_id: str | None = None
    clear_icon: bool = False


class CreateLaunchTargetBody(BaseModel):
    target_type: str
    label: str = Field(min_length=1, max_length=120)
    resource_id: str | None = None
    uri: str | None = Field(default=None, max_length=1024)
    platform_key: str | None = Field(default=None, max_length=64)
    provider_plugin_id: str | None = Field(default=None, max_length=128)
    sort_order: int = 0
    set_as_default: bool = False


class UpdateLaunchTargetBody(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=120)
    uri: str | None = Field(default=None, max_length=1024)
    sort_order: int | None = None


class CreateLinkBody(BaseModel):
    source_node_id: str
    target_node_id: str
    relation_type: str = "related"
    metadata: dict[str, Any] = Field(default_factory=dict)


class CreateTagCategoryBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    color: str = "#6366f1"
    sort_order: int = 0


class CreateTagBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    category_id: str | None = None


# --- Schemas ---


@router.get("/schemas")
def list_schemas(
    _principal: Principal = Depends(require_scope("read:nodes")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return {"items": container.node_service.list_schemas(session)}


@router.put("/schemas", status_code=200)
def upsert_schema(
    body: UpsertSchemaBody,
    _principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.node_service.upsert_schema(
        session,
        type_key=body.type_key,
        display_name=body.display_name,
        icon=body.icon,
        fields_schema=body.fields_schema,
    )


@router.delete("/schemas/{type_key}", status_code=204)
def delete_schema(
    type_key: str,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> None:
    container.node_service.delete_schema(session, type_key)


# --- Tags ---


@router.get("/tags/categories")
def list_tag_categories(
    _principal: Principal = Depends(require_scope("read:nodes")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return {"items": container.node_service.list_tag_categories(session)}


@router.post("/tags/categories", status_code=201)
def create_tag_category(
    body: CreateTagCategoryBody,
    _principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.node_service.create_tag_category(
        session, name=body.name, color=body.color, sort_order=body.sort_order
    )


@router.delete("/tags/categories/{category_id}", status_code=204)
def delete_tag_category(
    category_id: str,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> None:
    container.node_service.delete_tag_category(session, category_id)


@router.get("/tags")
def list_tags(
    category_id: str | None = None,
    _principal: Principal = Depends(require_scope("read:nodes")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return {"items": container.node_service.list_tags(session, category_id=category_id)}


@router.post("/tags", status_code=201)
def create_tag(
    body: CreateTagBody,
    _principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    tag = container.node_service.create_or_get_tag(
        session, name=body.name, category_id=body.category_id
    )
    session.commit()
    return container.node_service.serialize_tag(tag)


# --- Nodes ---


@router.get("/nodes")
def list_nodes(
    q: str | None = None,
    type_key: str | None = None,
    lifecycle_state: str = "active",
    tag: str | None = None,
    rating_min: int | None = Query(default=None, ge=1, le=10),
    rating_max: int | None = Query(default=None, ge=1, le=10),
    sort: str = "updated_desc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    _principal: Principal = Depends(require_scope("read:nodes")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.node_service.list_nodes(
        session,
        q=q,
        type_key=type_key,
        lifecycle_state=lifecycle_state,
        tag=tag,
        rating_min=rating_min,
        rating_max=rating_max,
        sort=sort,
        page=page,
        page_size=page_size,
    )


@router.post("/nodes", status_code=201)
async def create_node(
    body: CreateNodeBody,
    principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    created = container.node_service.create_node(
        session,
        type_key=body.type_key,
        title=body.title,
        summary=body.summary,
        markdown_body=body.markdown_body,
        properties=body.properties,
        lifecycle_state=body.lifecycle_state,
        cover_resource_id=body.cover_resource_id,
        cover_portrait_resource_id=body.cover_portrait_resource_id,
        icon_resource_id=body.icon_resource_id,
        tags=body.tags,
        tag_ratings=(
            [tr.model_dump() for tr in body.tag_ratings] if body.tag_ratings is not None else None
        ),
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )
    await container.event_bus.publish_and_wait("node.created", {"node_id": created["id"]})
    return created


@router.get("/nodes/{node_id}")
def get_node(
    node_id: str,
    _principal: Principal = Depends(require_scope("read:nodes")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.node_service.get_node_detail(session, node_id)


@router.patch("/nodes/{node_id}")
async def update_node(
    node_id: str,
    body: UpdateNodeBody,
    principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    updated = container.node_service.update_node(
        session,
        node_id,
        type_key=body.type_key,
        title=body.title,
        summary=body.summary,
        markdown_body=body.markdown_body,
        properties=body.properties,
        merge_properties=body.merge_properties,
        lifecycle_state=body.lifecycle_state,
        cover_resource_id=body.cover_resource_id,
        clear_cover=body.clear_cover,
        cover_portrait_resource_id=body.cover_portrait_resource_id,
        clear_cover_portrait=body.clear_cover_portrait,
        icon_resource_id=body.icon_resource_id,
        clear_icon=body.clear_icon,
        default_launch_target_id=body.default_launch_target_id,
        clear_default_launch_target=body.clear_default_launch_target,
        tags=body.tags,
        add_tags=body.add_tags,
        tag_ratings=(
            [tr.model_dump() for tr in body.tag_ratings] if body.tag_ratings is not None else None
        ),
        replace_tag_ratings=body.replace_tag_ratings,
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )
    await container.event_bus.publish_and_wait("node.updated", {"node_id": updated["id"]})
    return updated


@router.put("/nodes/{node_id}/visuals")
async def set_node_visuals(
    node_id: str,
    body: SetNodeVisualsBody,
    principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    updated = container.node_service.set_node_visuals(
        session,
        node_id,
        cover_resource_id=body.cover_resource_id,
        clear_cover=body.clear_cover,
        cover_portrait_resource_id=body.cover_portrait_resource_id,
        clear_cover_portrait=body.clear_cover_portrait,
        icon_resource_id=body.icon_resource_id,
        clear_icon=body.clear_icon,
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )
    await container.event_bus.publish_and_wait("node.updated", {"node_id": updated["id"]})
    return updated


@router.get("/nodes/{node_id}/launch-targets")
def list_launch_targets(
    node_id: str,
    _principal: Principal = Depends(require_scope("read:nodes")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.node_service.list_launch_targets(session, node_id)


@router.post("/nodes/{node_id}/launch-targets", status_code=201)
def create_launch_target(
    node_id: str,
    body: CreateLaunchTargetBody,
    principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.node_service.create_launch_target(
        session,
        node_id,
        target_type=body.target_type,
        label=body.label,
        resource_id=body.resource_id,
        uri=body.uri,
        platform_key=body.platform_key,
        provider_plugin_id=body.provider_plugin_id,
        sort_order=body.sort_order,
        set_as_default=body.set_as_default,
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )


@router.patch("/nodes/{node_id}/launch-targets/{target_id}")
def update_launch_target(
    node_id: str,
    target_id: str,
    body: UpdateLaunchTargetBody,
    principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.node_service.update_launch_target(
        session,
        node_id,
        target_id,
        label=body.label,
        uri=body.uri,
        sort_order=body.sort_order,
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )


@router.delete("/nodes/{node_id}/launch-targets/{target_id}", status_code=204)
def delete_launch_target(
    node_id: str,
    target_id: str,
    principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> None:
    container.node_service.delete_launch_target(
        session,
        node_id,
        target_id,
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )


@router.put("/nodes/{node_id}/tags")
def upsert_node_tag_rating(
    node_id: str,
    body: TagRatingInput,
    principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.node_service.upsert_node_tag_rating(
        session,
        node_id,
        name=body.name,
        rating=body.rating,
        category_id=body.category_id,
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )


@router.delete("/nodes/{node_id}/tags/{tag_id}")
def remove_node_tag(
    node_id: str,
    tag_id: str,
    principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.node_service.remove_node_tag(
        session,
        node_id,
        tag_id,
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )


@router.delete("/nodes/{node_id}", status_code=204)
def delete_node(
    node_id: str,
    principal: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> None:
    container.node_service.delete_node(
        session,
        node_id,
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )


# --- Links ---


@router.post("/links", status_code=201)
def create_link(
    body: CreateLinkBody,
    principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.node_service.create_link(
        session,
        source_node_id=body.source_node_id,
        target_node_id=body.target_node_id,
        relation_type=body.relation_type,
        metadata=body.metadata,
        origin="manual",
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )


@router.delete("/links/{link_id}", status_code=204)
def delete_link(
    link_id: str,
    _principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> None:
    container.node_service.delete_link(session, link_id)
