"""Authentication and scoped API Token endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from deerport.api.deps import (
    AppContainer,
    get_container,
    get_current_principal,
    get_db_session,
    require_owner_session,
)
from deerport.services.auth_service import ALL_SCOPES, Principal
from deerport.services.storage_service import is_loopback_ip

router = APIRouter(prefix="/auth", tags=["auth"])


class PasscodeSetupBody(BaseModel):
    passcode: str = Field(min_length=4, max_length=128)


class LoginBody(BaseModel):
    passcode: str = Field(min_length=1, max_length=128)


class ChangePasscodeBody(BaseModel):
    current_passcode: str = Field(min_length=1, max_length=128)
    new_passcode: str = Field(min_length=4, max_length=128)


class CreateTokenBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str]
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


@router.get("/status")
def auth_status(
    request: Request,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    initialized = container.auth_service.is_initialized(session)
    authenticated = False
    actor = None
    cookie_val = request.cookies.get(container.settings.session_cookie_name)
    if cookie_val:
        try:
            principal = container.auth_service.verify_session_cookie(cookie_val)
            authenticated = True
            actor = {
                "actor_type": principal.actor_type,
                "actor_id": principal.actor_id,
                "scopes": sorted(principal.scopes),
            }
        except Exception:
            authenticated = False
    client_ip = request.client.host if request.client else None
    return {
        "initialized": initialized,
        "authenticated": authenticated,
        "actor": actor,
        "lan_mode": container.settings.allow_lan,
        "host_open_available": bool(
            container.settings.allow_host_open and is_loopback_ip(client_ip)
        ),
        "available_scopes": ALL_SCOPES,
    }


@router.post("/setup", status_code=201)
def setup_passcode(
    body: PasscodeSetupBody,
    response: Response,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    container.auth_service.setup_passcode(session, body.passcode)
    cookie_token = container.auth_service.issue_session_cookie()
    response.set_cookie(
        key=container.settings.session_cookie_name,
        value=cookie_token,
        httponly=True,
        samesite="lax",
        max_age=container.settings.session_ttl_hours * 3600,
    )
    return {"initialized": True, "authenticated": True}


@router.post("/login")
def login(
    body: LoginBody,
    request: Request,
    response: Response,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    client_ip = request.client.host if request.client else "unknown"
    cookie_token = container.auth_service.verify_login(session, body.passcode, client_ip)
    response.set_cookie(
        key=container.settings.session_cookie_name,
        value=cookie_token,
        httponly=True,
        samesite="lax",
        max_age=container.settings.session_ttl_hours * 3600,
    )
    return {"authenticated": True}


@router.post("/logout")
def logout(
    response: Response,
    container: AppContainer = Depends(get_container),
) -> dict:
    response.delete_cookie(key=container.settings.session_cookie_name, samesite="lax")
    return {"authenticated": False}


@router.post("/change-passcode")
def change_passcode(
    body: ChangePasscodeBody,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    container.auth_service.change_passcode(session, body.current_passcode, body.new_passcode)
    return {"updated": True}


@router.get("/me")
def whoami(principal: Principal = Depends(get_current_principal)) -> dict:
    return {
        "actor_type": principal.actor_type,
        "actor_id": principal.actor_id,
        "token_name": principal.token_name,
        "scopes": sorted(principal.scopes),
    }


@router.get("/tokens")
def list_tokens(
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    rows = container.auth_service.list_api_tokens(session)
    return {"items": [container.auth_service.serialize_token(r) for r in rows]}


@router.post("/tokens", status_code=201)
def create_token(
    body: CreateTokenBody,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    row, raw_token = container.auth_service.create_api_token(
        session,
        name=body.name,
        scopes=body.scopes,
        expires_in_days=body.expires_in_days,
    )
    data = container.auth_service.serialize_token(row)
    data["raw_token"] = raw_token
    return data


@router.delete("/tokens/{token_id}")
def revoke_token(
    token_id: str,
    _owner: Principal = Depends(require_owner_session),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_db_session),
) -> dict:
    row = container.auth_service.revoke_api_token(session, token_id)
    return container.auth_service.serialize_token(row)
