"""PluginKernel: manifest discovery, validation, lifecycle, config schema, and capability dispatch."""

from __future__ import annotations

import importlib.util
import inspect
import json
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jsonschema

from deerport.domain.errors import NotFoundError, ValidationError
from deerport.infra.db import Database
from deerport.infra.models import PluginConfig, utc_now
from deerport.plugins.event_bus import EventBus
from deerport.plugins.manifest import PluginManifest
from deerport.plugins.sdk import PluginContext
from deerport.services.node_service import NodeService
from deerport.services.proposal_service import ProposalService
from deerport.services.storage_service import StorageService

logger = logging.getLogger("deerport.plugins")


@dataclass
class LoadedPlugin:
    manifest: PluginManifest
    directory: Path
    builtin: bool
    enabled: bool = True
    status: str = "loaded"  # loaded | disabled | error | reserved_runtime
    error: str | None = None
    capabilities: dict[str, dict[str, Any]] = field(
        default_factory=lambda: {"importer": {}, "adapter": {}, "scraper": {}}
    )


class PluginKernel:
    """Discovers, validates, configures, and dispatches hybrid plugins."""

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
                if not child.is_dir():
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

        loaded = LoadedPlugin(manifest=manifest, directory=plugin_dir, builtin=builtin)

        # Ensure config row exists in SQLite
        with self.db.session() as session:
            cfg_row = session.get(PluginConfig, manifest.plugin_id)
            if cfg_row is None:
                cfg_row = PluginConfig(
                    plugin_id=manifest.plugin_id,
                    enabled=True,
                    config_json=self._default_config_from_schema(manifest.config_schema),
                )
                session.add(cfg_row)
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

    def _bind_python_plugin(self, loaded: LoadedPlugin) -> None:
        manifest = loaded.manifest
        module_part, _, func_name = manifest.entrypoint.partition(":")
        if not func_name:
            func_name = "register"
        file_path = (loaded.directory / f"{module_part}.py").resolve()
        if not file_path.exists() or not file_path.is_relative_to(loaded.directory.resolve()):
            raise FileNotFoundError(f"Plugin entrypoint file not found: {manifest.entrypoint}")

        mod_name = f"deerport_plugin_{manifest.plugin_id.replace('.', '_').replace('-', '_')}"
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

    def list_plugins(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        with self.db.session() as session:
            for pid, lp in sorted(self._plugins.items()):
                cfg_row = session.get(PluginConfig, pid)
                out.append(
                    {
                        "plugin_id": pid,
                        "name": lp.manifest.name,
                        "version": lp.manifest.version,
                        "description": lp.manifest.description,
                        "runtime": lp.manifest.runtime,
                        "builtin": lp.builtin,
                        "enabled": lp.enabled,
                        "status": lp.status,
                        "error": lp.error,
                        "permissions": lp.manifest.permissions,
                        "capabilities": [c.model_dump() for c in lp.manifest.capabilities],
                        "config_schema": lp.manifest.config_schema,
                        "config": dict(cfg_row.config_json) if cfg_row else {},
                        "ui_slots": [s.model_dump() for s in lp.manifest.ui_slots],
                    }
                )
        return out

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
            lp.capabilities = {"importer": {}, "adapter": {}, "scraper": {}}
            if enabled and lp.manifest.runtime == "python_inproc":
                self._bind_python_plugin(lp)
                lp.status = "loaded"
            elif not enabled:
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
