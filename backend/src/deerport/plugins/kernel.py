"""PluginKernel: manifest discovery, validation, lifecycle, config schema, and capability dispatch."""

from __future__ import annotations

import importlib.util
import inspect
import json
import logging
import re
import shutil
import sys
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jsonschema

from deerport.domain.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    SecurityBoundaryError,
    ValidationError,
)
from deerport.infra.db import Database
from deerport.infra.models import AuditLog, PluginConfig, utc_now
from deerport.plugins.event_bus import EventBus
from deerport.plugins.manifest import PluginManifest, validate_uri_syntax
from deerport.plugins.packager import (
    compute_directory_content_sha256,
    export_directory_to_dpplugin,
    extract_staged_package_to_dir,
    resolve_safe_package_path,
    stage_dpplugin_bytes,
    validate_css_tokens,
)
from deerport.plugins.sdk import PluginContext
from deerport.services.node_service import NodeService
from deerport.services.proposal_service import ProposalService
from deerport.services.remote_media import validate_raster_image_bytes
from deerport.services.storage_service import StorageService

logger = logging.getLogger("deerport.plugins")

_SAFE_ASSET_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".bmp"})


@dataclass
class LoadedPlugin:
    manifest: PluginManifest
    directory: Path
    builtin: bool
    enabled: bool = True
    status: str = "loaded"  # loaded | disabled | error | reserved_runtime
    error: str | None = None
    installed_content_sha256: str | None = None
    capabilities: dict[str, dict[str, Any]] = field(
        default_factory=lambda: {"importer": {}, "adapter": {}, "scraper": {}}
    )


class PluginKernel:
    """Discovers, validates, configures, installs, upgrades, and dispatches hybrid plugins."""

    def __init__(
        self,
        *,
        db: Database,
        node_service: NodeService,
        storage_service: StorageService,
        proposal_service: ProposalService,
        event_bus: EventBus,
    ) -> None:
        self.db = db
        self.node_service = node_service
        self.storage_service = storage_service
        self.proposal_service = proposal_service
        self.event_bus = event_bus
        self._plugins: dict[str, LoadedPlugin] = {}
        self._locks_guard = threading.Lock()
        self._plugin_locks: dict[str, threading.RLock] = {}

    def _get_plugin_lock(self, plugin_id: str) -> threading.RLock:
        with self._locks_guard:
            lock = self._plugin_locks.get(plugin_id)
            if lock is None:
                lock = threading.RLock()
                self._plugin_locks[plugin_id] = lock
            return lock

    def builtin_plugin_ids(self) -> set[str]:
        return {pid for pid, lp in self._plugins.items() if lp.builtin}

    def discover_and_load_all(self) -> None:
        """Scan builtin_plugins and user plugins directories and load valid manifests."""
        self._plugins.clear()
        roots: list[tuple[Path, bool]] = [
            (self.db.settings.builtin_plugins_dir, True),
            (self.db.settings.resolved_plugins_dir(), False),
        ]
        for base_dir, is_builtin in roots:
            if not base_dir.exists() or not base_dir.is_dir():
                continue
            for child in sorted(base_dir.iterdir()):
                if not child.is_dir() or child.name.startswith("."):
                    continue
                manifest_path = child / "manifest.json"
                if not manifest_path.exists():
                    continue
                self._load_single_plugin(child, manifest_path, builtin=is_builtin)

    def _default_config_from_schema(self, schema: dict[str, Any]) -> dict[str, Any]:
        defaults: dict[str, Any] = {}
        for key, prop in (schema.get("properties") or {}).items():
            if isinstance(prop, dict) and "default" in prop:
                defaults[key] = prop["default"]
        return defaults

    def _load_single_plugin(self, plugin_dir: Path, manifest_path: Path, *, builtin: bool) -> None:
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest = PluginManifest.model_validate(raw)
        except Exception as exc:
            logger.warning("Skipping invalid plugin manifest at %s: %s", manifest_path, exc)
            return

        try:
            content_sha = compute_directory_content_sha256(plugin_dir)
        except Exception as exc:
            logger.warning("Skipping plugin with unsafe directory at %s: %s", plugin_dir, exc)
            return

        loaded = LoadedPlugin(
            manifest=manifest,
            directory=plugin_dir,
            builtin=builtin,
            installed_content_sha256=content_sha,
        )
        source_type = "builtin" if builtin else "user_installed"

        # Ensure config row exists & sync registry metadata in SQLite
        with self.db.session() as session:
            cfg_row = session.get(PluginConfig, manifest.plugin_id)
            if cfg_row is None:
                cfg_row = PluginConfig(
                    plugin_id=manifest.plugin_id,
                    enabled=True,
                    config_json=self._default_config_from_schema(manifest.config_schema),
                    source_type=source_type,
                    installed_version=manifest.version,
                    installed_content_sha256=content_sha,
                    installed_at_utc=utc_now(),
                )
                session.add(cfg_row)
            else:
                cfg_row.source_type = source_type
                cfg_row.installed_version = manifest.version
                cfg_row.installed_content_sha256 = content_sha
            session.commit()
            loaded.enabled = cfg_row.enabled

            # Register plugin-owned NodeTypeSchemas if enabled
            if loaded.enabled:
                for nt in manifest.node_type_schemas:
                    self.node_service.upsert_schema(
                        session,
                        type_key=nt.type_key,
                        display_name=nt.display_name,
                        icon=nt.icon,
                        fields_schema=nt.fields_schema,
                        owner_plugin=manifest.plugin_id,
                        is_builtin=False,
                    )

        self._plugins[manifest.plugin_id] = loaded

        if not loaded.enabled:
            loaded.status = "disabled"
            return

        if manifest.runtime == "declarative":
            loaded.status = "loaded"
            return

        if manifest.runtime != "python_inproc":
            loaded.status = "reserved_runtime"
            return

        try:
            self._bind_python_plugin(loaded)
            loaded.status = "loaded"
        except Exception as exc:
            loaded.status = "error"
            loaded.error = str(exc)
            logger.exception("Failed loading plugin %s", manifest.plugin_id)

    def _module_name_for(self, plugin_id: str) -> str:
        return f"deerport_plugin_{plugin_id.replace('.', '_').replace('-', '_')}"

    def _unload_plugin_runtime(self, plugin_id: str) -> None:
        self.event_bus.unsubscribe_plugin(plugin_id)
        mod_name = self._module_name_for(plugin_id)
        for key in list(sys.modules):
            if key == mod_name or key.startswith(f"{mod_name}."):
                sys.modules.pop(key, None)

    def _bind_python_plugin(self, loaded: LoadedPlugin) -> None:
        manifest = loaded.manifest
        if not manifest.entrypoint:
            raise ValueError(f"Plugin '{manifest.plugin_id}' missing entrypoint")
        module_part, _, func_name = manifest.entrypoint.partition(":")
        module_part = module_part.strip()
        func_name = func_name.strip() or "register"
        segments = module_part.split(".")
        if not module_part or any(not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", s) for s in segments):
            raise ValueError(f"Invalid plugin entrypoint '{manifest.entrypoint}'")

        rel_py = "/".join(segments) + ".py"
        rel_pkg = "/".join(segments) + "/__init__.py"
        file_path = resolve_safe_package_path(loaded.directory, rel_py)
        if not file_path.exists() or not file_path.is_file():
            file_path = resolve_safe_package_path(loaded.directory, rel_pkg)
        if not file_path.exists() or not file_path.is_file():
            raise FileNotFoundError(f"Plugin entrypoint file not found inside package: {manifest.entrypoint}")

        mod_name = self._module_name_for(manifest.plugin_id)
        spec = importlib.util.spec_from_file_location(mod_name, file_path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Could not import plugin module {file_path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        spec.loader.exec_module(module)

        register_fn = getattr(module, func_name, None)
        if not callable(register_fn):
            raise AttributeError(f"Entrypoint callable '{func_name}' not found in {file_path}")

        def _reg_cap(cap_type: str, cap_id: str, fn: Any) -> None:
            loaded.capabilities.setdefault(cap_type, {})[cap_id] = fn

        def _reg_hook(event_name: str, handler: Any, priority: int) -> None:
            self.event_bus.subscribe(
                event_name, handler, plugin_id=manifest.plugin_id, priority=priority
            )

        ctx = PluginContext(
            plugin_id=manifest.plugin_id,
            permissions=set(manifest.permissions),
            db=self.db,
            node_service=self.node_service,
            storage_service=self.storage_service,
            proposal_service=self.proposal_service,
            register_capability=_reg_cap,
            register_hook=_reg_hook,
            emit_event=self.event_bus.publish_and_wait,
        )
        register_fn(ctx)

        # Also wire any declarative hooks listed in manifest if present on module
        for hook in manifest.hooks:
            handler_fn = getattr(module, hook.handler, None)
            if callable(handler_fn):
                def _make_wrapper(fn: Any, context: PluginContext):
                    async def _wrapped(payload: dict[str, Any]) -> Any:
                        res = fn(context, payload)
                        if inspect.isawaitable(res):
                            return await res
                        return res
                    return _wrapped

                self.event_bus.subscribe(
                    hook.event,
                    _make_wrapper(handler_fn, ctx),
                    plugin_id=manifest.plugin_id,
                    priority=hook.priority,
                )

    def list_plugins(self, *, category: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        want_cat = category.strip().lower() if category and category.strip() else None
        with self.db.session() as session:
            for pid, lp in sorted(self._plugins.items()):
                if want_cat and want_cat not in lp.manifest.categories:
                    continue
                cfg_row = session.get(PluginConfig, pid)
                out.append(
                    {
                        "plugin_id": pid,
                        "name": lp.manifest.name,
                        "version": lp.manifest.version,
                        "min_deerport_version": lp.manifest.min_deerport_version,
                        "description": lp.manifest.description,
                        "categories": list(lp.manifest.categories),
                        "runtime": lp.manifest.runtime,
                        "builtin": lp.builtin,
                        "source_type": "builtin" if lp.builtin else "user_installed",
                        "installed_version": (cfg_row.installed_version if cfg_row else lp.manifest.version),
                        "package_sha256": cfg_row.package_sha256 if cfg_row else None,
                        "installed_content_sha256": lp.installed_content_sha256,
                        "installed_at_utc": (
                            cfg_row.installed_at_utc.isoformat() if cfg_row and cfg_row.installed_at_utc else None
                        ),
                        "enabled": lp.enabled,
                        "status": lp.status,
                        "error": lp.error,
                        "permissions": lp.manifest.permissions,
                        "capabilities": [c.model_dump() for c in lp.manifest.capabilities],
                        "platform_specs": [p.model_dump() for p in lp.manifest.platform_specs],
                        "appearance_spec": (
                            lp.manifest.appearance_spec.model_dump()
                            if lp.manifest.appearance_spec
                            else None
                        ),
                        "config_schema": lp.manifest.config_schema,
                        "config": dict(cfg_row.config_json) if cfg_row else {},
                        "ui_slots": [s.model_dump() for s in lp.manifest.ui_slots],
                    }
                )
        return out

    def list_platforms(self) -> list[dict[str, Any]]:
        """Return platform specs registered by currently enabled & loaded plugins."""
        items: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for pid, lp in sorted(self._plugins.items()):
            if not lp.enabled or lp.status != "loaded":
                continue
            for spec in lp.manifest.platform_specs:
                key = spec.platform_key.lower()
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                data = spec.model_dump()
                data["provider_plugin_id"] = pid
                items.append(data)
        return items

    def resolve_platform_launch(
        self, platform_key: str, external_id: str
    ) -> dict[str, Any] | None:
        """Resolve a platform launch URI & store URL from active platform adapters."""
        want = platform_key.strip().lower()
        cleaned_id = external_id.strip()
        if not want or not cleaned_id:
            return None
        for item in self.list_platforms():
            if item["platform_key"].lower() != want:
                continue
            if not re.fullmatch(item["id_pattern"], cleaned_id):
                return None
            launch_tpl = item.get("launch_uri_template")
            store_tpl = item.get("store_url_template")
            uri = launch_tpl.replace("{id}", cleaned_id) if launch_tpl else None
            store_url = store_tpl.replace("{id}", cleaned_id) if store_tpl else None
            return {
                "platform_key": item["platform_key"],
                "display_name": item["display_name"],
                "provider_plugin_id": item["provider_plugin_id"],
                "launch_uri": uri,
                "store_url": store_url,
                "launch_label": item.get("launch_label") or f"通过 {item['display_name']} 启动",
            }
        return None

    def validate_protocol_uri(
        self,
        uri: str,
        *,
        platform_key: str | None = None,
        provider_plugin_id: str | None = None,
    ) -> tuple[bool, str | None]:
        """Validate a URI against http(s) or currently enabled platform plugin allowed_schemes."""
        ok_syntax, syntax_err, scheme = validate_uri_syntax(uri)
        if not ok_syntax:
            return False, syntax_err

        if scheme in ("http", "https"):
            if provider_plugin_id is not None:
                lp = self._plugins.get(provider_plugin_id)
                if lp is None or not lp.enabled or lp.status != "loaded":
                    return False, f"Provider plugin '{provider_plugin_id}' is disabled or unavailable"
                if platform_key:
                    matched = any(
                        p["provider_plugin_id"] == provider_plugin_id
                        and p["platform_key"].lower() == platform_key.strip().lower()
                        for p in self.list_platforms()
                    )
                    if not matched:
                        return (
                            False,
                            f"Platform '{platform_key}' is not active on provider '{provider_plugin_id}'",
                        )
            return True, None

        active_platforms = self.list_platforms()
        for item in active_platforms:
            if provider_plugin_id and item["provider_plugin_id"] != provider_plugin_id:
                continue
            if platform_key and item["platform_key"].lower() != platform_key.strip().lower():
                continue
            if scheme in [s.lower() for s in item.get("allowed_schemes", [])]:
                return True, None
        return (
            False,
            f"Protocol scheme '{scheme}' is not authorized by any currently enabled platform plugin",
        )

    def update_plugin_config(
        self,
        plugin_id: str,
        *,
        enabled: bool | None = None,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        lp = self._plugins.get(plugin_id)
        if lp is None:
            raise NotFoundError(f"Plugin '{plugin_id}' not found")

        if config is not None and lp.manifest.config_schema:
            try:
                jsonschema.validate(instance=config, schema=lp.manifest.config_schema)
            except jsonschema.ValidationError as exc:
                raise ValidationError(
                    f"Plugin config failed schema validation: {exc.message}",
                    code="PLUGIN_CONFIG_INVALID",
                ) from exc

        with self.db.session() as session:
            row = session.get(PluginConfig, plugin_id)
            if row is None:
                row = PluginConfig(plugin_id=plugin_id, enabled=True, config_json={})
                session.add(row)
            if enabled is not None:
                row.enabled = enabled
            if config is not None:
                row.config_json = config
            row.updated_at_utc = utc_now()
            session.commit()

        # Reload hooks if enabled flag changed
        if enabled is not None and enabled != lp.enabled:
            self.event_bus.unsubscribe_plugin(plugin_id)
            lp.enabled = enabled
            lp.error = None
            lp.capabilities = {"importer": {}, "adapter": {}, "scraper": {}}
            if enabled and lp.manifest.runtime == "python_inproc":
                try:
                    self._bind_python_plugin(lp)
                    lp.status = "loaded"
                except Exception as exc:
                    lp.status = "error"
                    lp.error = str(exc)
            elif enabled and lp.manifest.runtime == "declarative":
                lp.status = "loaded"
            elif enabled:
                lp.status = "reserved_runtime"
            else:
                lp.status = "disabled"

        for item in self.list_plugins():
            if item["plugin_id"] == plugin_id:
                return item
        raise NotFoundError(f"Plugin '{plugin_id}' not found")

    async def invoke_importer(
        self, plugin_id: str, capability_id: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        lp = self._plugins.get(plugin_id)
        if lp is None or not lp.enabled:
            raise NotFoundError(f"Enabled plugin '{plugin_id}' not found")
        fn = lp.capabilities.get("importer", {}).get(capability_id)
        if not callable(fn):
            raise NotFoundError(
                f"Importer capability '{capability_id}' not registered on '{plugin_id}'"
            )
        result = fn(params)
        if inspect.isawaitable(result):
            result = await result
        return result

    async def invoke_scraper(
        self, plugin_id: str, capability_id: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        """Explicitly invoke a registered scraper capability (never triggered silently)."""
        lp = self._plugins.get(plugin_id)
        if lp is None or not lp.enabled:
            raise NotFoundError(f"Enabled plugin '{plugin_id}' not found")
        fn = lp.capabilities.get("scraper", {}).get(capability_id)
        if not callable(fn):
            raise NotFoundError(
                f"Scraper capability '{capability_id}' not registered on '{plugin_id}'"
            )
        result = fn(params)
        if inspect.isawaitable(result):
            result = await result
        return result

    # --- Package Lifecycle: Preflight, 6-Step Safe Install/Upgrade, Uninstall, Export, Appearance ---

    def preflight_package(self, archive_bytes: bytes) -> dict[str, Any]:
        """Inspect and persist an immutable staged copy of a .dpplugin archive (zero Python import)."""
        staged = stage_dpplugin_bytes(
            self.db.settings.resolved_staging_plugins_dir(),
            archive_bytes,
            builtin_ids=self.builtin_plugin_ids(),
        )
        existing = self._plugins.get(staged["plugin_id"])
        staged["operation"] = "upgrade" if (existing and not existing.builtin) else "install"
        staged["existing_version"] = existing.manifest.version if existing else None
        return staged

    def install_staged_package(
        self,
        *,
        staging_id: str,
        expected_package_sha256: str,
        enable_after_install: bool = True,
        actor_id: str = "owner",
        proposal_id: str | None = None,
        _fail_hook: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Install or overwrite-upgrade a verified staged .dpplugin using a serialized 6-step rollback protocol."""
        plugins_root = self.db.settings.resolved_plugins_dir()
        plugins_root.mkdir(parents=True, exist_ok=True)
        op_id = uuid.uuid4().hex
        work_staging = plugins_root / ".staging" / op_id
        backup_root = plugins_root / ".backup"
        backup_root.mkdir(parents=True, exist_ok=True)

        # Step 1: Re-verify immutable staged archive & extract to same-filesystem .staging/<op_id>
        try:
            extracted_info = extract_staged_package_to_dir(
                self.db.settings.resolved_staging_plugins_dir(),
                staging_id,
                expected_package_sha256,
                work_staging,
                builtin_ids=self.builtin_plugin_ids(),
            )
        except Exception:
            shutil.rmtree(work_staging, ignore_errors=True)
            raise

        plugin_id = extracted_info["plugin_id"]
        manifest = PluginManifest.model_validate(extracted_info["manifest"])
        backup_dir = backup_root / f"{plugin_id}-{op_id}"
        quarantine_dir = plugins_root / ".staging" / f"failed-{op_id}"

        lock = self._get_plugin_lock(plugin_id)
        with lock:
            # Step 2: Check builtin conflict, resolve actual target directory safely & snapshot old state
            old_lp = self._plugins.get(plugin_id)
            if old_lp is not None and old_lp.builtin:
                shutil.rmtree(work_staging, ignore_errors=True)
                raise ForbiddenError(
                    f"Built-in plugin '{plugin_id}' cannot be overwritten",
                    code="BUILTIN_PLUGIN_PROTECTED",
                )

            if old_lp is not None:
                # Upgrade the actual discovered plugin directory (verified inside user plugins_root)
                resolved_old = old_lp.directory.resolve()
                if not resolved_old.is_relative_to(plugins_root.resolve()):
                    shutil.rmtree(work_staging, ignore_errors=True)
                    raise SecurityBoundaryError(
                        f"Existing plugin directory for '{plugin_id}' is outside user plugins root",
                        code="PLUGIN_PATH_ESCAPE",
                    )
                target_dir = resolved_old
            else:
                target_dir = resolve_safe_package_path(plugins_root, plugin_id)
                # Guard against clobbering an unrelated plugin occupying the target directory name
                if target_dir.exists():
                    existing_manifest_path = target_dir / "manifest.json"
                    existing_pid: str | None = None
                    if existing_manifest_path.exists() and existing_manifest_path.is_file():
                        try:
                            existing_pid = str(
                                json.loads(existing_manifest_path.read_text(encoding="utf-8")).get("plugin_id", "")
                            )
                        except Exception:
                            existing_pid = None
                    if existing_pid != plugin_id:
                        shutil.rmtree(work_staging, ignore_errors=True)
                        raise ConflictError(
                            f"Target plugin directory '{target_dir.name}' is occupied by another plugin or unrecognized content",
                            code="PLUGIN_DIRECTORY_CONFLICT",
                        )

            with self.db.session() as session:
                old_row = session.get(PluginConfig, plugin_id)
                old_db_snapshot = (
                    {
                        "enabled": old_row.enabled,
                        "config_json": dict(old_row.config_json or {}),
                        "source_type": old_row.source_type,
                        "installed_version": old_row.installed_version,
                        "package_sha256": old_row.package_sha256,
                        "installed_content_sha256": old_row.installed_content_sha256,
                        "installed_at_utc": old_row.installed_at_utc,
                    }
                    if old_row is not None
                    else None
                )

            was_upgrade = target_dir.exists()
            moved_to_backup = False
            moved_new_in = False
            committed = False

            try:
                # Step 3: Unload old runtime cleanly
                if old_lp is not None:
                    self._unload_plugin_runtime(plugin_id)
                    old_lp.capabilities = {"importer": {}, "adapter": {}, "scraper": {}}

                # Step 4: Atomic same-FS rename of existing target_dir -> .backup (never copy+partial-delete)
                if was_upgrade:
                    if _fail_hook is not None:
                        _fail_hook("backup_move")
                    target_dir.rename(backup_dir)
                    moved_to_backup = True

                # Step 5: Atomic same-FS rename of .staging/<op_id> -> target_dir, bind runtime, commit DB
                work_staging.rename(target_dir)
                moved_new_in = True

                new_content_sha = compute_directory_content_sha256(target_dir)
                new_lp = LoadedPlugin(
                    manifest=manifest,
                    directory=target_dir,
                    builtin=False,
                    enabled=bool(enable_after_install),
                    installed_content_sha256=new_content_sha,
                )

                if new_lp.enabled:
                    if _fail_hook is not None:
                        _fail_hook("load_new")
                    if manifest.runtime == "python_inproc":
                        self._bind_python_plugin(new_lp)
                        new_lp.status = "loaded"
                    elif manifest.runtime == "declarative":
                        new_lp.status = "loaded"
                    else:
                        new_lp.status = "reserved_runtime"
                else:
                    new_lp.status = "disabled"

                with self.db.session() as session:
                    cfg_row = session.get(PluginConfig, plugin_id)
                    defaults = self._default_config_from_schema(manifest.config_schema)
                    now = utc_now()
                    if cfg_row is None:
                        cfg_row = PluginConfig(
                            plugin_id=plugin_id,
                            enabled=new_lp.enabled,
                            config_json=defaults,
                            source_type="user_installed",
                            installed_version=manifest.version,
                            package_sha256=expected_package_sha256,
                            installed_content_sha256=new_content_sha,
                            installed_at_utc=now,
                        )
                        session.add(cfg_row)
                    else:
                        cfg_row.enabled = new_lp.enabled
                        cfg_row.source_type = "user_installed"
                        cfg_row.installed_version = manifest.version
                        cfg_row.package_sha256 = expected_package_sha256
                        cfg_row.installed_content_sha256 = new_content_sha
                        cfg_row.installed_at_utc = now
                        cfg_row.updated_at_utc = now

                    if new_lp.enabled:
                        for nt in manifest.node_type_schemas:
                            self.node_service.upsert_schema(
                                session,
                                type_key=nt.type_key,
                                display_name=nt.display_name,
                                icon=nt.icon,
                                fields_schema=nt.fields_schema,
                                owner_plugin=plugin_id,
                                is_builtin=False,
                            )

                    session.add(
                        AuditLog(
                            actor_type="user",
                            actor_id=actor_id,
                            action="plugin.upgrade" if was_upgrade else "plugin.install",
                            entity_type="plugin",
                            entity_id=plugin_id,
                            before_snapshot_json={
                                "version": old_db_snapshot["installed_version"],
                                "package_sha256": old_db_snapshot["package_sha256"],
                            }
                            if old_db_snapshot
                            else None,
                            after_snapshot_json={
                                "version": manifest.version,
                                "package_sha256": expected_package_sha256,
                                "installed_content_sha256": new_content_sha,
                                "enabled": new_lp.enabled,
                            },
                            proposal_id=proposal_id,
                        )
                    )
                    if _fail_hook is not None:
                        _fail_hook("db_commit")
                    session.commit()

                # COMMIT POINT: DB committed & new runtime verified
                self._plugins[plugin_id] = new_lp
                committed = True

            except Exception as exc:
                # Full rollback BEFORE commit point using atomic rename quarantine (never nest backup inside target)
                rollback_error: str | None = None
                if not committed:
                    self._unload_plugin_runtime(plugin_id)
                    if moved_new_in and target_dir.exists():
                        try:
                            target_dir.rename(quarantine_dir)
                        except OSError as q_exc:
                            rollback_error = f"Failed to vacate partial new directory: {q_exc}"
                        else:
                            shutil.rmtree(quarantine_dir, ignore_errors=True)
                    if moved_to_backup and backup_dir.exists():
                        if target_dir.exists():
                            rollback_error = (
                                rollback_error
                                or "Target directory still occupied; backup preserved intact"
                            )
                        else:
                            try:
                                backup_dir.rename(target_dir)
                            except OSError as b_exc:
                                rollback_error = f"Failed to restore backup directory: {b_exc}"
                    if work_staging.exists():
                        shutil.rmtree(work_staging, ignore_errors=True)

                    if rollback_error is None:
                        # Restore old in-memory runtime only when old directory is cleanly back in place
                        if old_lp is not None:
                            self._plugins[plugin_id] = old_lp
                            if old_lp.enabled and old_lp.manifest.runtime == "python_inproc":
                                try:
                                    self._bind_python_plugin(old_lp)
                                    old_lp.status = "loaded"
                                except Exception as re_exc:
                                    old_lp.status = "error"
                                    old_lp.error = str(re_exc)
                        else:
                            self._plugins.pop(plugin_id, None)
                    else:
                        logger.error(
                            "Incomplete rollback for plugin %s (backup preserved at %s): %s",
                            plugin_id,
                            backup_dir,
                            rollback_error,
                        )
                        raise ValidationError(
                            f"Plugin install/upgrade failed and rollback could not restore automatically "
                            f"(backup preserved): {rollback_error}",
                            code="PLUGIN_ROLLBACK_INCOMPLETE",
                            details={"backup_preserved": backup_dir.exists()},
                        ) from exc
                if isinstance(
                    exc,
                    (ValidationError, SecurityBoundaryError, ForbiddenError, NotFoundError, ConflictError),
                ):
                    raise
                raise ValidationError(
                    f"Plugin install/upgrade failed and was cleanly rolled back: {exc}",
                    code="PLUGIN_INSTALL_FAILED",
                ) from exc

            # Step 6: Post-commit best-effort cleanup (NEVER roll back a committed upgrade on cleanup lock!)
            cleanup_pending = False
            if backup_dir.exists():
                try:
                    if _fail_hook is not None:
                        _fail_hook("cleanup_backup")
                    shutil.rmtree(backup_dir)
                except Exception as cleanup_exc:
                    cleanup_pending = True
                    logger.warning(
                        "Post-commit backup cleanup deferred for plugin %s (%s): %s",
                        plugin_id,
                        backup_dir,
                        cleanup_exc,
                    )
            if work_staging.exists():
                shutil.rmtree(work_staging, ignore_errors=True)

            plugin_item = next(p for p in self.list_plugins() if p["plugin_id"] == plugin_id)
            return {
                "operation": "upgrade" if was_upgrade else "install",
                "plugin": plugin_item,
                "cleanup_pending": cleanup_pending,
            }

    def uninstall_plugin(self, plugin_id: str, *, actor_id: str = "owner") -> dict[str, Any]:
        """Safely disable, unload, and move a user-installed plugin into data/trash/plugins/ with failure rollback."""
        lock = self._get_plugin_lock(plugin_id)
        with lock:
            lp = self._plugins.get(plugin_id)
            if lp is None:
                raise NotFoundError(f"Plugin '{plugin_id}' not found")
            if lp.builtin:
                raise ForbiddenError(
                    f"Built-in plugin '{plugin_id}' cannot be deleted (you may disable it instead)",
                    code="BUILTIN_PLUGIN_PROTECTED",
                )

            trash_root = self.db.settings.resolved_trash_dir() / "plugins"
            trash_root.mkdir(parents=True, exist_ok=True)
            ts = utc_now().strftime("%Y%m%d%H%M%S")
            trash_dest = trash_root / f"{plugin_id}_{ts}_{uuid.uuid4().hex[:6]}"
            moved_to_trash = False

            try:
                self._unload_plugin_runtime(plugin_id)
                lp.capabilities = {"importer": {}, "adapter": {}, "scraper": {}}
                if lp.directory.exists():
                    lp.directory.rename(trash_dest)
                    moved_to_trash = True

                with self.db.session() as session:
                    row = session.get(PluginConfig, plugin_id)
                    before_snap = (
                        {"version": row.installed_version, "package_sha256": row.package_sha256}
                        if row
                        else None
                    )
                    if row is not None:
                        session.delete(row)
                    session.add(
                        AuditLog(
                            actor_type="user",
                            actor_id=actor_id,
                            action="plugin.uninstall",
                            entity_type="plugin",
                            entity_id=plugin_id,
                            before_snapshot_json=before_snap,
                            after_snapshot_json={"trash_dir": trash_dest.name},
                        )
                    )
                    session.commit()
                self._plugins.pop(plugin_id, None)
            except Exception as exc:
                if moved_to_trash and trash_dest.exists() and not lp.directory.exists():
                    try:
                        trash_dest.rename(lp.directory)
                    except OSError:
                        logger.error("Failed restoring trashed plugin dir during uninstall rollback: %s", plugin_id)
                if lp.directory.exists() and lp.enabled and lp.manifest.runtime == "python_inproc":
                    try:
                        self._bind_python_plugin(lp)
                        lp.status = "loaded"
                    except Exception as re_exc:
                        lp.status = "error"
                        lp.error = str(re_exc)
                raise ValidationError(
                    f"Failed to uninstall plugin '{plugin_id}': {exc}",
                    code="PLUGIN_UNINSTALL_FAILED",
                ) from exc

            return {
                "uninstalled_plugin_id": plugin_id,
                "trash_entry": trash_dest.name,
            }

    def export_plugin(self, plugin_id: str) -> tuple[bytes, dict[str, Any]]:
        """Export an installed plugin directory into a verified standard .dpplugin archive."""
        lp = self._plugins.get(plugin_id)
        if lp is None:
            raise NotFoundError(f"Plugin '{plugin_id}' not found")
        return export_directory_to_dpplugin(lp.directory, allow_builtin_namespace=lp.builtin)

    def get_active_appearance(self) -> dict[str, Any]:
        """Collect and sanitize declarative --dp-* CSS Custom Properties from active appearance plugins."""
        active_themes: list[dict[str, Any]] = []
        merged_tokens: dict[str, str] = {}
        for pid, lp in sorted(self._plugins.items()):
            if not lp.enabled or lp.status != "loaded" or lp.manifest.appearance_spec is None:
                continue
            spec = lp.manifest.appearance_spec
            tokens: dict[str, str] = {}
            try:
                if spec.tokens:
                    tokens.update(validate_css_tokens(spec.tokens))
                if spec.theme_file:
                    theme_path = resolve_safe_package_path(lp.directory, spec.theme_file)
                    if theme_path.exists() and theme_path.is_file():
                        raw = json.loads(theme_path.read_text(encoding="utf-8"))
                        token_obj = raw.get("tokens", raw) if isinstance(raw, dict) else {}
                        if isinstance(token_obj, dict):
                            tokens.update(validate_css_tokens(token_obj))
            except Exception as exc:
                logger.warning("Skipping invalid appearance theme on plugin %s: %s", pid, exc)
                continue
            merged_tokens.update(tokens)
            active_themes.append(
                {
                    "plugin_id": pid,
                    "theme_id": spec.theme_id,
                    "display_name": spec.display_name,
                    "token_count": len(tokens),
                }
            )
        return {"active_themes": active_themes, "tokens": merged_tokens}

    def read_plugin_static_asset(self, plugin_id: str, rel_path: str) -> tuple[bytes, str]:
        """Read a strictly contained, Pillow-verified static raster image asset from a plugin directory."""
        lp = self._plugins.get(plugin_id)
        if lp is None:
            raise NotFoundError(f"Plugin '{plugin_id}' not found")
        asset_path = resolve_safe_package_path(lp.directory, rel_path)
        if not asset_path.exists() or not asset_path.is_file():
            raise NotFoundError("Plugin asset not found")
        if asset_path.suffix.lower() not in _SAFE_ASSET_EXTS:
            raise SecurityBoundaryError(
                "Only raster image static assets may be served from plugin directories",
                code="PLUGIN_ASSET_FORBIDDEN",
            )
        raw = asset_path.read_bytes()
        try:
            _ext, canonical_mime, _w, _h = validate_raster_image_bytes(raw)
        except ValidationError as exc:
            raise SecurityBoundaryError(
                "Plugin static asset failed raster image content verification",
                code="PLUGIN_ASSET_FORBIDDEN",
            ) from exc
        return raw, canonical_mime
