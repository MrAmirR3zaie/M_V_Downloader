"""Event system for MediaVault: listeners, async handlers and safe dispatch."""

from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Optional, Union

logger = logging.getLogger("mediavault")


class EventType(str, Enum):
    """Names of the events emitted by MediaVault."""

    DOWNLOAD_STARTED = "download_started"
    DOWNLOAD_PROGRESS = "download_progress"
    DOWNLOAD_COMPLETED = "download_completed"
    DOWNLOAD_FAILED = "download_failed"
    DOWNLOAD_PAUSED = "download_paused"
    DOWNLOAD_RESUMED = "download_resumed"
    DOWNLOAD_CANCELLED = "download_cancelled"
    CONVERSION_STARTED = "conversion_started"
    CONVERSION_COMPLETED = "conversion_completed"
    CONVERSION_FAILED = "conversion_failed"
    SYNC_STARTED = "sync_started"
    SYNC_COMPLETED = "sync_completed"


Handler = Callable[..., Any]


@dataclass
class Event:
    """One event with a type, data and creation time."""

    type: EventType
    data: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    def as_dict(self) -> Dict[str, Any]:
        return {"type": self.type.value, "data": dict(self.data), "timestamp": self.timestamp}


def _normalize(event: Union[EventType, str]) -> EventType:
    if isinstance(event, EventType):
        return event
    try:
        return EventType(str(event))
    except ValueError as exc:
        raise ValueError(f"Unknown event type: {event!r}") from exc


class EventBus:
    """Register handlers and emit events.

    Sync handlers run immediately. Coroutine handlers are scheduled: on a
    running event loop with ``create_task``, otherwise with ``asyncio.run`` in
    a small daemon thread. Handler errors are logged and never break a download.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._handlers: Dict[EventType, List[tuple[Handler, bool]]] = {}
        self._errors: List[Dict[str, str]] = []

    def on(
        self,
        event: Union[EventType, str],
        handler: Handler,
        *,
        once: bool = False,
    ) -> Callable[[], None]:
        """Add *handler* for *event*. Return a function that removes it."""
        key = _normalize(event)
        if not callable(handler):
            raise TypeError("handler must be callable")
        with self._lock:
            self._handlers.setdefault(key, []).append((handler, bool(once)))

        def unsubscribe() -> None:
            self.off(key, handler)

        return unsubscribe

    def off(self, event: Union[EventType, str], handler: Optional[Handler] = None) -> int:
        """Remove one handler or all handlers of *event*. Return the count."""
        key = _normalize(event)
        with self._lock:
            current = self._handlers.get(key, [])
            if handler is None:
                removed = len(current)
                self._handlers.pop(key, None)
                return removed
            kept = [pair for pair in current if pair[0] is not handler]
            removed = len(current) - len(kept)
            if kept:
                self._handlers[key] = kept
            else:
                self._handlers.pop(key, None)
            return removed

    def listeners(self, event: Optional[Union[EventType, str]] = None) -> List[Handler]:
        """Return registered handlers (for one event or all events)."""
        with self._lock:
            if event is None:
                return [fn for pairs in self._handlers.values() for fn, _ in pairs]
            return [fn for fn, _ in self._handlers.get(_normalize(event), [])]

    def clear(self) -> None:
        with self._lock:
            self._handlers.clear()
            self._errors.clear()

    @property
    def errors(self) -> List[Dict[str, str]]:
        """Errors raised by handlers so far (newest last)."""
        with self._lock:
            return list(self._errors)

    def _record_error(self, event: Union[EventType, str], exc: BaseException) -> None:
        name = event.value if isinstance(event, EventType) else str(event)
        logger.warning("Event handler for %s failed: %s", name, exc)
        with self._lock:
            self._errors.append({"event": name, "error": str(exc)})
            del self._errors[:-50]

    @staticmethod
    def _call_sync(handler: Handler, payload: Event) -> None:
        result = handler(payload)
        if inspect.isawaitable(result):
            _schedule_awaitable(result)

    def emit(self, event: Union[EventType, str], data: Optional[Dict[str, Any]] = None) -> int:
        """Emit an event and return the number of handlers that were called."""
        key = _normalize(event)
        payload = Event(key, dict(data or {}))
        with self._lock:
            pairs = list(self._handlers.get(key, []))
            self._handlers[key] = [pair for pair in pairs if not pair[1]]
        called = 0
        for handler, _once in pairs:
            called += 1
            try:
                self._call_sync(handler, payload)
            except Exception as exc:
                self._record_error(key, exc)
        return called

    async def emit_async(
        self, event: Union[EventType, str], data: Optional[Dict[str, Any]] = None
    ) -> int:
        """Emit an event and await async handlers before returning."""
        key = _normalize(event)
        payload = Event(key, dict(data or {}))
        with self._lock:
            pairs = list(self._handlers.get(key, []))
            self._handlers[key] = [pair for pair in pairs if not pair[1]]
        called = 0
        for handler, _once in pairs:
            called += 1
            try:
                result = handler(payload)
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                self._record_error(key, exc)
        return called


def _schedule_awaitable(awaitable: Any) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        loop.create_task(_await_safe(awaitable))
        return

    def runner() -> None:
        try:
            asyncio.run(_await_safe(awaitable))
        except Exception:  # pragma: no cover - handled in _await_safe
            logger.debug("Async event handler failed", exc_info=True)

    threading.Thread(target=runner, daemon=True, name="mediavault-event").start()


async def _await_safe(awaitable: Any) -> None:
    try:
        await awaitable
    except Exception as exc:
        logger.warning("Async event handler failed: %s", exc)


def emit_all(bus: Optional[EventBus], event: Union[EventType, str], data: Dict[str, Any]) -> None:
    """Safely emit on *bus* when it exists."""
    if bus is None:
        return
    try:
        bus.emit(event, data)
    except Exception:  # pragma: no cover - emit already isolates handlers
        logger.debug("Event emit failed", exc_info=True)


def iter_events() -> Iterable[str]:
    """Return the names of all event types."""
    return [item.value for item in EventType]


__all__ = ["Event", "EventBus", "EventType", "emit_all", "iter_events"]
