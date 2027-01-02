"""Library Roots, Dual-mode Resources, RFC 7233 HTTP Range streaming, safe deletion, and host open."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from deerport.api.deps import (
    AppContainer,
    get_container,
    get_current_principal,
    get_db_session,
    require_owner_session,
    require_scope,
)
from deerport.services.auth_service import Principal

router = APIRouter(tags=["resources"])

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_STREAM_CHUNK = 64 * 1024


class AddRootBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    abs_path: str = Field(min_length=1, max_length=1024)


class LinkLocalFileBody(BaseModel):
    root_id: str
    rel_path: str
    node_id: str | None = None
    role: str = "primary"
    auto_bind_visual: bool = True
    overwrite_visual: bool = False


class AttachResourceBody(BaseModel):
    node_id: str
    role: str = "primary"


class DeleteResourceBody(BaseModel):
    delete_physical_file: bool = False
    confirmed: bool = False
    acknowledge_shared: bool = False


class HostOpenBody(BaseModel):
    reveal_in_folder: bool = False


class ExtractIconBody(BaseModel):
    node_id: str | None = None
    auto_bind_visual: bool = True
    overwrite_visual: bool = False


# --- Library Roots ---


@router.get("/roots")
def list_roots(
    _principal: Principal = Depends(require_scope("read:resources")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return {"items": container.storage_service.list_roots(session)}


@router.post("/roots", status_code=201)
def add_root(
    body: AddRootBody,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.storage_service.add_root(
        session, name=body.name, abs_path=body.abs_path
    )


@router.delete("/roots/{root_id}", status_code=204)
def delete_root(
    root_id: str,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> None:
    container.storage_service.delete_root(session, root_id)


@router.get("/roots/{root_id}/browse")
def browse_root(
    root_id: str,
    rel_path: str = "",
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _principal: Principal = Depends(require_scope("read:resources")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.storage_service.browse_root(
        session, root_id, rel_path=rel_path, limit=limit, offset=offset
    )


# --- Resources ---


@router.get("/resources")
def list_resources(
    limit: int = Query(default=100, ge=1, le=500),
    _principal: Principal = Depends(require_scope("read:resources")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return {"items": container.storage_service.list_resources(session, limit=limit)}


@router.post("/resources/link", status_code=201)
async def link_local_file(
    body: LinkLocalFileBody,
    _principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    res = container.storage_service.link_local_file(
        session,
        root_id=body.root_id,
        rel_path=body.rel_path,
        node_id=body.node_id,
        role=body.role,
        auto_bind_visual=body.auto_bind_visual,
        overwrite_visual=body.overwrite_visual,
    )
    bound_slot = res.get("bound_visual_slot")
    await container.event_bus.publish_and_wait(
        "resource.created", {"resource_id": res["id"], "node_id": body.node_id}
    )
    # Reload metadata enriched by adapter hook
    refreshed = container.storage_service.get_resource(session, res["id"])
    out = container.storage_service.serialize_resource(refreshed)
    out["bound_visual_slot"] = bound_slot
    return out


@router.post("/resources/upload", status_code=201)
async def upload_managed_file(
    file: UploadFile = File(...),
    node_id: str | None = Form(default=None),
    role: str = Form(default="primary"),
    auto_bind_visual: bool = Form(default=True),
    overwrite_visual: bool = Form(default=False),
    principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    res = container.storage_service.upload_managed_file(
        session,
        file_stream=file.file,
        filename=file.filename or "upload.bin",
        content_type=file.content_type,
        node_id=node_id,
        role=role,
        auto_bind_visual=auto_bind_visual,
        overwrite_visual=overwrite_visual,
        auto_stage_inbox=True,
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )
    deduplicated = res.get("deduplicated", False)
    inbox_node_id = res.get("inbox_node_id")
    bound_slot = res.get("bound_visual_slot")
    await container.event_bus.publish_and_wait(
        "resource.created",
        {
            "resource_id": res["id"],
            "node_id": node_id or inbox_node_id,
            "source": "upload",
            "storage_mode": "managed",
        },
    )
    refreshed = container.storage_service.get_resource(session, res["id"])
    out = container.storage_service.serialize_resource(refreshed)
    out["deduplicated"] = deduplicated
    out["bound_visual_slot"] = bound_slot
    if inbox_node_id is not None:
        out["inbox_node_id"] = inbox_node_id
    return out


@router.post("/resources/{resource_id}/extract-icon", status_code=201)
def extract_resource_icon(
    resource_id: str,
    body: ExtractIconBody,
    owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    res = container.storage_service.get_resource(session, resource_id)
    if res.storage_mode != "linked" or not res.root_id:
        from deerport.domain.errors import ValidationError

        raise ValidationError(
            "Static icon extraction requires a linked local .exe or .ico resource",
            code="ICON_EXTRACTION_UNAVAILABLE",
        )
    return container.tool_registry.extract_local_executable_icon(
        owner,
        root_id=res.root_id,
        rel_path=res.normalized_rel_path,
        node_id=body.node_id,
        auto_bind_visual=body.auto_bind_visual,
        overwrite_visual=body.overwrite_visual,
        direct_write=True,
    )


@router.post("/resources/{resource_id}/attach")
def attach_resource(
    resource_id: str,
    body: AttachResourceBody,
    _principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.storage_service.attach_resource(
        session, node_id=body.node_id, resource_id=resource_id, role=body.role
    )


@router.delete("/resources/{resource_id}/nodes/{node_id}", status_code=204)
def detach_resource(
    resource_id: str,
    node_id: str,
    _principal: Principal = Depends(require_scope("write:direct")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> None:
    container.storage_service.detach_resource(
        session, node_id=node_id, resource_id=resource_id
    )


# --- RFC 7233 HTTP Range Streaming & Thumbnail ---


def _iter_file_range(path: Path, start: int, end: int):
    remaining = end - start + 1
    with path.open("rb") as fh:
        fh.seek(start)
        while remaining > 0:
            chunk = fh.read(min(_STREAM_CHUNK, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


@router.get("/resources/{resource_id}/stream")
def stream_resource(
    resource_id: str,
    request: Request,
    download: bool = False,
    _principal: Principal = Depends(require_scope("read:resources")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> Response:
    res, abs_path = container.storage_service.resolve_resource_file(session, resource_id)
    file_size = abs_path.stat().st_size
    encoded_name = quote(res.display_name)
    disposition = "attachment" if download else "inline"
    base_headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{encoded_name}",
    }

    range_header = request.headers.get("range")
    if not range_header:
        base_headers["Content-Length"] = str(file_size)
        return StreamingResponse(
            _iter_file_range(abs_path, 0, max(file_size - 1, 0)) if file_size > 0 else iter(()),
            status_code=200,
            media_type=res.mime_type,
            headers=base_headers,
        )

    match = _RANGE_RE.match(range_header.strip())
    if not match or file_size == 0:
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    start_str, end_str = match.group(1), match.group(2)
    if not start_str and not end_str:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})

    if not start_str:
        suffix_len = int(end_str)
        if suffix_len <= 0:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
        start = max(file_size - suffix_len, 0)
        end = file_size - 1
    else:
        start = int(start_str)
        end = int(end_str) if end_str else file_size - 1

    if start >= file_size or start > end:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})

    end = min(end, file_size - 1)
    content_length = end - start + 1
    base_headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
    base_headers["Content-Length"] = str(content_length)

    return StreamingResponse(
        _iter_file_range(abs_path, start, end),
        status_code=206,
        media_type=res.mime_type,
        headers=base_headers,
    )


@router.get("/resources/{resource_id}/thumbnail")
def get_resource_thumbnail(
    resource_id: str,
    _principal: Principal = Depends(require_scope("read:resources")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> FileResponse:
    thumb_path = container.storage_service.resolve_thumbnail_path(session, resource_id)
    return FileResponse(thumb_path, media_type="image/jpeg")


# --- Safe Deletion & Host Open ---


@router.post("/resources/{resource_id}/delete/preview")
def preview_delete_resource(
    resource_id: str,
    _principal: Principal = Depends(require_scope("read:resources")),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.storage_service.preview_delete_resource(session, resource_id)


@router.post("/resources/{resource_id}/delete")
def delete_resource(
    resource_id: str,
    body: DeleteResourceBody,
    principal: Principal = Depends(get_current_principal),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.storage_service.delete_resource(
        session,
        resource_id,
        delete_physical_file=body.delete_physical_file,
        confirmed=body.confirmed,
        acknowledge_shared=body.acknowledge_shared,
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )


@router.post("/resources/{resource_id}/host-open")
def host_open_resource(
    resource_id: str,
    body: HostOpenBody,
    request: Request,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    client_ip = request.client.host if request.client else None
    return container.storage_service.host_open_resource(
        session,
        resource_id,
        client_ip=client_ip,
        reveal_in_folder=body.reveal_in_folder,
    )
