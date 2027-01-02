"""Plugin discovery, JSON Schema config management, and capability invocation endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from deerport.api.deps import AppContainer, get_container, require_owner_session, require_scope
from deerport.services.auth_service import Principal

router = APIRouter(prefix="/plugins", tags=["plugins"])


class UpdatePluginConfigBody(BaseModel):
    enabled: bool | None = None
    config: dict[str, Any] | None = None


class InvokeImporterBody(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


@router.get("")
def list_plugins(
    _principal: Principal = Depends(require_scope("read:nodes")),
    container: AppContainer = Depends(get_container),
) -> dict:
    return {
        "items": container.plugin_kernel.list_plugins(),
        "dead_letters": container.event_bus.dead_letters,
    }


@router.patch("/{plugin_id}")
def update_plugin_config(
    plugin_id: str,
    body: UpdatePluginConfigBody,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
) -> dict:
    return container.plugin_kernel.update_plugin_config(
        plugin_id, enabled=body.enabled, config=body.config
    )


@router.post("/{plugin_id}/importers/{capability_id}/run")
async def run_importer(
    plugin_id: str,
    capability_id: str,
    body: InvokeImporterBody,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
) -> dict:
    return await container.plugin_kernel.invoke_importer(
        plugin_id, capability_id, body.params
    )


@router.post("/{plugin_id}/scrapers/{capability_id}/run")
async def run_scraper(
    plugin_id: str,
    capability_id: str,
    body: InvokeImporterBody,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
) -> dict:
    return await container.plugin_kernel.invoke_scraper(
        plugin_id, capability_id, body.params
    )
