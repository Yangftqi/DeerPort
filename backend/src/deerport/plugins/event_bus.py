"""In-process async Event Bus with exception isolation and dead-letter logging."""

from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("deerport.event_bus")


@dataclass
class EventSubscription:
    event_name: str
    plugin_id: str
    handler: Callable[[dict[str, Any]], Any]
    priority: int = 50


@dataclass
class DeadLetterRecord:
    event_name: str
    plugin_id: str
    error: str
    payload: dict[str, Any]
    timestamp_utc: str = field(
        default_factory=lambda: dt.datetime.now(dt.UTC).isoformat().replace("+00:00", "Z")
    )


class EventBus:
    """Async pub/sub bus isolating plugin failures from the main application flow."""

    def __init__(self) -> None:
        self._subs: dict[str, list[EventSubscription]] = defaultdict(list)
        self._dead_letters: list[DeadLetterRecord] = []
        self._pending_tasks: set[asyncio.Task[Any]] = set()

    def subscribe(
        self,
        event_name: str,
        handler: Callable[[dict[str, Any]], Any],
        *,
        plugin_id: str,
        priority: int = 50,
    ) -> None:
        self._subs[event_name].append(
            EventSubscription(
                event_name=event_name,
                plugin_id=plugin_id,
                handler=handler,
                priority=priority,
            )
        )
        self._subs[event_name].sort(key=lambda s: s.priority)

    def unsubscribe_plugin(self, plugin_id: str) -> None:
        for event_name in list(self._subs.keys()):
            self._subs[event_name] = [
                sub for sub in self._subs[event_name] if sub.plugin_id != plugin_id
            ]

    async def publish_and_wait(
        self, event_name: str, payload: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Dispatch an event to all subscribers sequentially by priority with full isolation."""
        results: list[dict[str, Any]] = []
        for sub in list(self._subs.get(event_name, [])):
            try:
                outcome = sub.handler(dict(payload))
                if inspect.isawaitable(outcome):
                    outcome = await outcome
                results.append(
                    {"plugin_id": sub.plugin_id, "status": "ok", "result": outcome}
                )
            except Exception as exc:
                logger.warning(
                    "Plugin hook failed event=%s plugin=%s error=%s",
                    event_name,
                    sub.plugin_id,
                    exc,
                )
                self._dead_letters.append(
                    DeadLetterRecord(
                        event_name=event_name,
                        plugin_id=sub.plugin_id,
                        error=str(exc),
                        payload=dict(payload),
                    )
                )
                # Keep dead-letter buffer bounded
                if len(self._dead_letters) > 200:
                    self._dead_letters = self._dead_letters[-200:]
                results.append(
                    {"plugin_id": sub.plugin_id, "status": "error", "error": str(exc)}
                )
        return results

    def emit_background(self, event_name: str, payload: dict[str, Any]) -> None:
        """Schedule asynchronous delivery when an event loop is running."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.publish_and_wait(event_name, payload))
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)

    async def drain(self) -> None:
        if self._pending_tasks:
            await asyncio.gather(*list(self._pending_tasks), return_exceptions=True)

    @property
    def dead_letters(self) -> list[dict[str, Any]]:
        return [
            {
                "event_name": r.event_name,
                "plugin_id": r.plugin_id,
                "error": r.error,
                "timestamp_utc": r.timestamp_utc,
            }
            for r in self._dead_letters
        ]
