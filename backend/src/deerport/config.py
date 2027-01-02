"""Application configuration for DeerPort v2 (Local-First & Trusted LAN)."""

from __future__ import annotations

import ipaddress
import secrets
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_repo_root() -> Path:
    # backend/src/deerport/config.py -> repo root is 4 levels up
    return Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables (DEERPORT_*)."""

    model_config = SettingsConfigDict(
        env_prefix="DEERPORT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Field(default_factory=lambda: _default_repo_root() / "data")
    db_path: Path | None = None
    vault_dir: Path | None = None
    trash_dir: Path | None = None
    thumbs_dir: Path | None = None
    host_open_cache_dir: Path | None = None
    plugins_dir: Path | None = None
    builtin_plugins_dir: Path = Field(
        default_factory=lambda: _default_repo_root() / "backend" / "builtin_plugins"
    )
    frontend_dist_dir: Path = Field(
        default_factory=lambda: _default_repo_root() / "frontend" / "dist"
    )

    host: str = "127.0.0.1"
    port: int = 8000
    allow_lan: bool = False
    allowed_cidrs: str = (
        "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7,fe80::/10"
    )
    allow_host_open: bool = True

    session_secret: str | None = None
    session_cookie_name: str = "deerport_session"
    session_ttl_hours: int = 168
    initial_passcode: str | None = None
    login_rate_limit_attempts: int = 10
    login_rate_limit_window_seconds: int = 300
    max_upload_bytes: int = 512 * 1024 * 1024

    def resolved_data_dir(self) -> Path:
        return self.data_dir.expanduser().resolve()

    def resolved_db_path(self) -> Path:
        if self.db_path is not None:
            return self.db_path.expanduser().resolve()
        return self.resolved_data_dir() / "deerport.db"

    def resolved_vault_dir(self) -> Path:
        if self.vault_dir is not None:
            return self.vault_dir.expanduser().resolve()
        return self.resolved_data_dir() / "vault"

    def resolved_trash_dir(self) -> Path:
        if self.trash_dir is not None:
            return self.trash_dir.expanduser().resolve()
        return self.resolved_data_dir() / "trash"

    def resolved_thumbs_dir(self) -> Path:
        if self.thumbs_dir is not None:
            return self.thumbs_dir.expanduser().resolve()
        return self.resolved_data_dir() / "thumbs"

    def resolved_host_open_cache_dir(self) -> Path:
        if self.host_open_cache_dir is not None:
            return self.host_open_cache_dir.expanduser().resolve()
        return self.resolved_data_dir() / "host_open_cache"

    def resolved_plugins_dir(self) -> Path:
        if self.plugins_dir is not None:
            return self.plugins_dir.expanduser().resolve()
        return self.resolved_data_dir() / "plugins"

    def resolved_staging_plugins_dir(self) -> Path:
        return self.resolved_data_dir() / "staging" / "plugins"

    def sqlalchemy_database_url(self) -> str:
        return f"sqlite:///{self.resolved_db_path().as_posix()}"

    def ensure_directories(self) -> None:
        for path in (
            self.resolved_data_dir(),
            self.resolved_vault_dir(),
            self.resolved_trash_dir(),
            self.resolved_thumbs_dir(),
            self.resolved_host_open_cache_dir(),
            self.resolved_plugins_dir(),
            self.resolved_staging_plugins_dir(),
        ):
            path.mkdir(parents=True, exist_ok=True)

    def get_or_create_session_secret(self) -> str:
        if self.session_secret:
            return self.session_secret
        secret_file = self.resolved_data_dir() / ".session_secret"
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        if secret_file.exists():
            stored = secret_file.read_text(encoding="utf-8").strip()
            if stored:
                return stored
        generated = secrets.token_urlsafe(48)
        secret_file.write_text(generated, encoding="utf-8")
        return generated

    def parsed_allowed_networks(
        self,
    ) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for raw in self.allowed_cidrs.split(","):
            cidr = raw.strip()
            if not cidr:
                continue
            net = ipaddress.ip_network(cidr, strict=False)
            # Enforce local/private-only guard: never accept global/public CIDRs
            if not (net.is_private or net.is_loopback or net.is_link_local):
                continue
            networks.append(net)
        if not networks:
            networks = [
                ipaddress.ip_network("127.0.0.0/8"),
                ipaddress.ip_network("::1/128"),
            ]
        return networks
