"""Plugin discovery, lifecycle (.dpplugin inspect/install/uninstall/export/scaffold), appearance, and capability endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Response, UploadFile
from pydantic import BaseModel, Field

from deerport.api.deps import AppContainer, get_container, require_owner_session, require_scope
from deerport.domain.errors import ValidationError
from deerport.plugins.manifest import PluginCategory
from deerport.plugins.packager import MAX_ARCHIVE_COMPRESSED_BYTES, scaffold_plugin_package_bytes
from deerport.services.auth_service import Principal

router = APIRouter(prefix="/plugins", tags=["plugins"])


class UpdatePluginConfigBody(BaseModel):
    enabled: bool | None = None
    config: dict[str, Any] | None = None


class InvokeImporterBody(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


class InstallStagedPluginBody(BaseModel):
    staging_id: str = Field(min_length=32, max_length=32)
    package_sha256: str = Field(min_length=64, max_length=64)
    enable_after_install: bool = True


class ScaffoldPluginBody(BaseModel):
    plugin_id: str = Field(min_length=3, max_length=121)
    name: str = Field(min_length=1, max_length=160)
    category: PluginCategory
    description: str = Field(default="", max_length=500)
    version: str = Field(default="0.1.0", min_length=1, max_length=32)


@router.get("")
def list_plugins(
    category: str | None = None,
    _principal: Principal = Depends(require_scope("read:nodes")),
    container: AppContainer = Depends(get_container),
) -> dict:
    return {
        "items": container.plugin_kernel.list_plugins(category=category),
        "dead_letters": container.event_bus.dead_letters,
    }


@router.get("/platforms")
def list_platforms(
    _principal: Principal = Depends(require_scope("read:nodes")),
    container: AppContainer = Depends(get_container),
) -> dict:
    return {"items": container.plugin_kernel.list_platforms()}


@router.get("/appearance/active")
def get_active_appearance(
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
) -> dict:
    return container.plugin_kernel.get_active_appearance()


@router.post("/packages/inspect")
async def inspect_plugin_package(
    file: UploadFile = File(...),
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
) -> dict:
    raw = await file.read(MAX_ARCHIVE_COMPRESSED_BYTES + 1)
    if len(raw) > MAX_ARCHIVE_COMPRESSED_BYTES:
        raise ValidationError(
            f"Plugin archive exceeds maximum compressed size ({MAX_ARCHIVE_COMPRESSED_BYTES} bytes)",
            code="PLUGIN_PACKAGE_TOO_LARGE",
        )
    return container.plugin_kernel.preflight_package(raw)


@router.post("/packages/install", status_code=201)
def install_plugin_package(
    body: InstallStagedPluginBody,
    owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
) -> dict:
    return container.plugin_kernel.install_staged_package(
        staging_id=body.staging_id,
        expected_package_sha256=body.package_sha256,
        enable_after_install=body.enable_after_install,
        actor_id=owner.actor_id,
    )


@router.post("/packages/scaffold")
def scaffold_plugin_package(
    body: ScaffoldPluginBody,
    _owner: Principal = Depends(require_owner_session),
) -> Response:
    archive_bytes, summary = scaffold_plugin_package_bytes(
        plugin_id=body.plugin_id,
        name=body.name,
        category=body.category,
        description=body.description,
        version=body.version,
    )
    filename = f"{summary['plugin_id']}-{summary['version']}.dpplugin"
    return Response(
        content=archive_bytes,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-DeerPort-Package-Sha256": summary["package_sha256"],
        },
    )


@router.post("/{plugin_id}/export")
def export_plugin_package(
    plugin_id: str,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
) -> Response:
    archive_bytes, summary = container.plugin_kernel.export_plugin(plugin_id)
    filename = f"{summary['plugin_id']}-{summary['version']}.dpplugin"
    return Response(
        content=archive_bytes,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-DeerPort-Package-Sha256": summary["package_sha256"],
        },
    )


@router.get("/{plugin_id}/assets/{rel_path:path}")
def get_plugin_asset(
    plugin_id: str,
    rel_path: str,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
) -> Response:
    data, mime = container.plugin_kernel.read_plugin_static_asset(plugin_id, rel_path)
    return Response(content=data, media_type=mime)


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


@router.delete("/{plugin_id}")
def uninstall_plugin(
    plugin_id: str,
    owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
) -> dict:
    return container.plugin_kernel.uninstall_plugin(plugin_id, actor_id=owner.actor_id)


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
