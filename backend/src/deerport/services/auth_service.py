"""Single-user authentication: Argon2id passcode, HttpOnly session cookie, scoped API tokens."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import secrets
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.orm import Session

from deerport.config import Settings
from deerport.domain.errors import (
    NotFoundError,
    RateLimitError,
    UnauthorizedError,
    ValidationError,
)
from deerport.infra.models import ApiToken, SystemAuth, utc_now

VALID_SCOPES = {
    "read:nodes",
    "read:resources",
    "write:proposals",
    "write:direct",
    "admin:plugins",
    "admin:system",
}

ALL_SCOPES = sorted(VALID_SCOPES)


@dataclass(frozen=True)
class Principal:
    """Authenticated caller identity (Web user session or API Token)."""

    actor_type: str  # "user" | "token"
    actor_id: str
    scopes: frozenset[str]
    token_name: str | None = None

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes or "admin:system" in self.scopes


class AuthService:
    """Manages local passcode login, signed session cookies, rate limiting, and API tokens."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._hasher = PasswordHasher()
        self._secret = settings.get_or_create_session_secret().encode("utf-8")
        self._login_attempts: dict[str, list[float]] = defaultdict(list)

    # --- Passcode management ---

    def is_initialized(self, session: Session) -> bool:
        return session.get(SystemAuth, 1) is not None

    def setup_passcode(self, session: Session, passcode: str) -> None:
        if len(passcode) < 4:
            raise ValidationError("Passcode must be at least 4 characters")
        if self.is_initialized(session):
            raise ValidationError("Passcode is already configured", code="AUTH_ALREADY_INITIALIZED")
        hashed = self._hasher.hash(passcode)
        session.add(SystemAuth(id=1, passcode_hash=hashed))
        session.commit()

    def ensure_initial_passcode_from_env(self, session: Session) -> None:
        if self.settings.initial_passcode and not self.is_initialized(session):
            self.setup_passcode(session, self.settings.initial_passcode)

    def change_passcode(self, session: Session, current_passcode: str, new_passcode: str) -> None:
        if len(new_passcode) < 4:
            raise ValidationError("New passcode must be at least 4 characters")
        auth = session.get(SystemAuth, 1)
        if auth is None:
            raise UnauthorizedError("Passcode is not initialized yet")
        self._verify_passcode_hash(auth.passcode_hash, current_passcode)
        auth.passcode_hash = self._hasher.hash(new_passcode)
        auth.updated_at_utc = utc_now()
        session.commit()

    def verify_login(self, session: Session, passcode: str, client_ip: str) -> str:
        """Verify passcode with sliding-window rate limiting and return signed session token."""
        self._check_rate_limit(client_ip)
        auth = session.get(SystemAuth, 1)
        if auth is None:
            raise UnauthorizedError("Passcode not initialized; complete setup first")
        try:
            self._verify_passcode_hash(auth.passcode_hash, passcode)
        except UnauthorizedError:
            self._record_failed_attempt(client_ip)
            raise
        self._login_attempts.pop(client_ip, None)
        return self.issue_session_cookie()

    def _verify_passcode_hash(self, stored_hash: str, passcode: str) -> None:
        try:
            self._hasher.verify(stored_hash, passcode)
        except VerifyMismatchError as exc:
            raise UnauthorizedError("Invalid passcode", code="INVALID_PASSCODE") from exc
        except Exception as exc:
            raise UnauthorizedError("Invalid passcode", code="INVALID_PASSCODE") from exc

    def _check_rate_limit(self, client_ip: str) -> None:
        now = time.monotonic()
        window = self.settings.login_rate_limit_window_seconds
        recent = [ts for ts in self._login_attempts.get(client_ip, []) if now - ts < window]
        self._login_attempts[client_ip] = recent
        if len(recent) >= self.settings.login_rate_limit_attempts:
            raise RateLimitError("Too many failed login attempts; please wait and retry")

    def _record_failed_attempt(self, client_ip: str) -> None:
        self._login_attempts[client_ip].append(time.monotonic())

    # --- Signed Session Cookie ---

    def issue_session_cookie(self) -> str:
        exp = int(time.time()) + self.settings.session_ttl_hours * 3600
        payload = {"sub": "owner", "exp": exp, "nonce": secrets.token_hex(8)}
        encoded = base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")
        sig = hmac.new(self._secret, encoded.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{encoded}.{sig}"

    def verify_session_cookie(self, token: str) -> Principal:
        if not token or "." not in token:
            raise UnauthorizedError("Invalid session cookie")
        encoded, provided_sig = token.rsplit(".", 1)
        expected_sig = hmac.new(
            self._secret, encoded.encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected_sig, provided_sig):
            raise UnauthorizedError("Invalid session signature")
        try:
            payload = json.loads(base64.urlsafe_b64decode(encoded.encode("ascii")))
        except Exception as exc:
            raise UnauthorizedError("Malformed session payload") from exc
        if int(payload.get("exp", 0)) < int(time.time()):
            raise UnauthorizedError("Session expired", code="SESSION_EXPIRED")
        return Principal(
            actor_type="user",
            actor_id="owner",
            scopes=frozenset(ALL_SCOPES),
        )

    # --- Scoped API Tokens ---

    @staticmethod
    def _hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    def create_api_token(
        self,
        session: Session,
        *,
        name: str,
        scopes: list[str],
        expires_in_days: int | None = None,
    ) -> tuple[ApiToken, str]:
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValidationError("Token name must not be empty")
        if not scopes:
            raise ValidationError("At least one scope must be specified")
        invalid = [s for s in scopes if s not in VALID_SCOPES]
        if invalid:
            raise ValidationError(
                f"Unsupported scopes: {invalid}",
                details={"valid_scopes": ALL_SCOPES},
            )
        dedup_scopes = sorted(set(scopes))
        raw_token = f"dp_{secrets.token_urlsafe(32)}"
        expires_at = (
            utc_now() + dt.timedelta(days=expires_in_days)
            if expires_in_days is not None
            else None
        )
        token_row = ApiToken(
            name=cleaned_name,
            token_prefix=raw_token[:10],
            token_hash=self._hash_token(raw_token),
            scopes_json=dedup_scopes,
            expires_at_utc=expires_at,
        )
        session.add(token_row)
        session.commit()
        session.refresh(token_row)
        return token_row, raw_token

    def list_api_tokens(self, session: Session) -> list[ApiToken]:
        stmt = select(ApiToken).order_by(ApiToken.created_at_utc.desc())
        return list(session.scalars(stmt).all())

    def revoke_api_token(self, session: Session, token_id: str) -> ApiToken:
        row = session.get(ApiToken, token_id)
        if row is None:
            raise NotFoundError(f"API token '{token_id}' not found")
        if row.revoked_at_utc is None:
            row.revoked_at_utc = utc_now()
            session.commit()
            session.refresh(row)
        return row

    def verify_api_token(self, session: Session, raw_token: str) -> Principal:
        token_hash = self._hash_token(raw_token.strip())
        stmt = select(ApiToken).where(ApiToken.token_hash == token_hash)
        row = session.scalars(stmt).first()
        if row is None:
            raise UnauthorizedError("Invalid API token", code="INVALID_API_TOKEN")
        if row.revoked_at_utc is not None:
            raise UnauthorizedError("API token has been revoked", code="TOKEN_REVOKED")
        if row.expires_at_utc is not None:
            exp = row.expires_at_utc
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=dt.UTC)
            if exp < utc_now():
                raise UnauthorizedError("API token has expired", code="TOKEN_EXPIRED")

        row.last_used_at_utc = utc_now()
        session.commit()
        return Principal(
            actor_type="token",
            actor_id=row.id,
            scopes=frozenset(row.scopes_json or []),
            token_name=row.name,
        )

    def serialize_token(self, row: ApiToken) -> dict[str, Any]:
        return {
            "id": row.id,
            "name": row.name,
            "token_prefix": row.token_prefix,
            "scopes": row.scopes_json,
            "expires_at_utc": row.expires_at_utc.isoformat() if row.expires_at_utc else None,
            "revoked_at_utc": row.revoked_at_utc.isoformat() if row.revoked_at_utc else None,
            "last_used_at_utc": (
                row.last_used_at_utc.isoformat() if row.last_used_at_utc else None
            ),
            "created_at_utc": row.created_at_utc.isoformat(),
        }
