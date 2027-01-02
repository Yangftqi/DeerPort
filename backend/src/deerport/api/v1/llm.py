"""BYOK LLM provider and task routing management endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from deerport.api.deps import AppContainer, get_container, get_db_session, require_owner_session
from deerport.services.auth_service import Principal

router = APIRouter(prefix="/llm", tags=["llm"])


class CreateProviderBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    provider_type: str = Field(description="openai_compatible | gemini | ollama")
    base_url: str | None = None
    api_key: str | None = None
    default_model: str = Field(min_length=1, max_length=160)
    timeout_seconds: int = Field(default=60, ge=5, le=300)
    enabled: bool = True


class UpdateProviderBody(BaseModel):
    name: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False
    default_model: str | None = None
    timeout_seconds: int | None = Field(default=None, ge=5, le=300)
    enabled: bool | None = None


class UpsertRouteBody(BaseModel):
    provider_id: str | None = None
    model_name: str = ""
    max_tokens: int = Field(default=2048, ge=64, le=32768)
    temperature: float = Field(default=0.4, ge=0.0, le=2.0)


@router.get("/providers")
def list_providers(
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return {"items": container.llm_router.list_providers(session)}


@router.post("/providers", status_code=201)
def create_provider(
    body: CreateProviderBody,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.llm_router.create_provider(
        session,
        name=body.name,
        provider_type=body.provider_type,
        base_url=body.base_url,
        api_key=body.api_key,
        default_model=body.default_model,
        timeout_seconds=body.timeout_seconds,
        enabled=body.enabled,
    )


@router.patch("/providers/{provider_id}")
def update_provider(
    provider_id: str,
    body: UpdateProviderBody,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.llm_router.update_provider(
        session,
        provider_id,
        name=body.name,
        base_url=body.base_url,
        api_key=body.api_key,
        clear_api_key=body.clear_api_key,
        default_model=body.default_model,
        timeout_seconds=body.timeout_seconds,
        enabled=body.enabled,
    )


@router.delete("/providers/{provider_id}", status_code=204)
def delete_provider(
    provider_id: str,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> None:
    container.llm_router.delete_provider(session, provider_id)


@router.post("/providers/{provider_id}/test")
async def test_provider(
    provider_id: str,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return await container.llm_router.test_provider(session, provider_id)


@router.get("/routes")
def list_routes(
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return {"items": container.llm_router.list_routes(session)}


@router.put("/routes/{task_type}")
def upsert_route(
    task_type: str,
    body: UpsertRouteBody,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    return container.llm_router.upsert_route(
        session,
        task_type=task_type,
        provider_id=body.provider_id,
        model_name=body.model_name,
        max_tokens=body.max_tokens,
        temperature=body.temperature,
    )
