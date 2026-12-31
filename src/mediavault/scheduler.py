"""Time-window download scheduler.

Users can define one or more windows such as ``02:00-06:00`` on chosen week
days and a time zone.  :class:`DownloadScheduler` runs due queue jobs only
inside those windows and pauses when a window closes.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_WINDOWS: List[Dict[str, Any]] = []


def _parse_hhmm(value: str) -> Tuple[int, int]:
    text = str(value or "").strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"Time must use HH:MM: {value!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Time is out of range: {value!r}")
    return hour, minute


def parse_days(days: Any) -> List[int]:
    """Return weekday numbers (Monday=0) from names, numbers or ``*``."""
    if days is None or days == "" or days == "*":
        return list(range(7))
    if isinstance(days, str):
        items: Iterable[Any] = [part.strip() for part in days.split(",") if part.strip()]
    elif isinstance(days, (list, tuple, set)):
        items = days
    else:
        items = [days]
    result: List[int] = []
    for item in items:
        if isinstance(item, int) and 0 <= item <= 6:
            numbers = [item]
        else:
            raw_text = str(item).strip().lower()
            if "-" in raw_text:
                left, right = (part.strip()[:3] for part in raw_text.split("-", 1))
                if left not in DAY_NAMES or right not in DAY_NAMES:
                    raise ValueError(f"Unknown weekday range: {item!r}")
                start_day, end_day = DAY_NAMES.index(left), DAY_NAMES.index(right)
                numbers = [start_day]
                while numbers[-1] != end_day:
                    numbers.append((numbers[-1] + 1) % 7)
            else:
                text = raw_text[:3]
                if text not in DAY_NAMES:
                    raise ValueError(f"Unknown weekday: {item!r}")
                numbers = [DAY_NAMES.index(text)]
        for number in numbers:
            if number not in result:
                result.append(number)
    if not result:
        raise ValueError("At least one weekday is required.")
    return sorted(result)


def parse_window(raw: Any) -> Dict[str, Any]:
    """Normalize one window from a dict or ``"HH:MM-HH:MM"`` text."""
    if isinstance(raw, str):
        text = raw.strip()
        match = re.match(
            r"^(?:([A-Za-z0-9,\-]+)\s+)?(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})(?:\s+([A-Za-z_/+\-]+))?$",
            text,
        )
        if not match:
            raise ValueError("Window text must look like 'mon-fri 02:00-06:00' or '02:00-06:00'")
        days, start, end, tz = match.group(1), match.group(2), match.group(3), match.group(4)
    elif isinstance(raw, dict):
        start = str(raw.get("start") or "").strip()
        end = str(raw.get("end") or "23:59").strip()
        days = raw.get("days")
        tz = raw.get("tz")
    else:
        raise ValueError("Window must be a dict or text.")
    sh, sm = _parse_hhmm(start)
    eh, em = _parse_hhmm(end)
    if (sh, sm) == (eh, em):
        raise ValueError("Window start and end must be different.")
    return {
        "start": f"{sh:02d}:{sm:02d}",
        "end": f"{eh:02d}:{em:02d}",
        "days": parse_days(days),
        "tz": tz or None,
    }


def parse_windows(raw: Any) -> List[Dict[str, Any]]:
    """Parse a list of windows or a semicolon/comma separated chain."""
    if not raw:
        return []
    if isinstance(raw, str):
        parts = [p.strip() for p in re.split(r"[;\n]+", raw) if p.strip()]
        return [parse_window(p) for p in parts]
    if isinstance(raw, dict):
        return [parse_window(raw)]
    return [parse_window(item) for item in raw]


def resolve_tz(tz_name: Optional[str], windows: Optional[List[Dict[str, Any]]] = None) -> Any:
    """Return a tzinfo for *tz_name* or the default window time zone."""
    name = tz_name or None
    if not name and windows:
        name = windows[0].get("tz")
    if name:
        key = str(name).strip()
        if key.lower() in {"utc", "z", "gmt", "etc/utc", "etc/gmt"}:
            return timezone.utc
        if ZoneInfo is not None:
            try:
                return ZoneInfo(key)
            except Exception as exc:
                raise ValueError(f"Unknown time zone: {name}") from exc
    return datetime.now().astimezone().tzinfo


def _local_time(now: Optional[datetime], tz_name: Optional[str], windows: Optional[List[Dict[str, Any]]]) -> datetime:
    tz = resolve_tz(tz_name, windows)
    current = now or datetime.now(tz)
    if current.tzinfo is None:
        return current.replace(tzinfo=tz)
    return current.astimezone(tz)


def _window_active(window: Dict[str, Any], local: datetime) -> bool:
    sh, sm = _parse_hhmm(window["start"])
    eh, em = _parse_hhmm(window["end"])
    start_minutes = sh * 60 + sm
    end_minutes = eh * 60 + em
    minutes = local.hour * 60 + local.minute
    weekday = local.weekday()
    if start_minutes < end_minutes:
        return weekday in window["days"] and start_minutes <= minutes < end_minutes
    # Overnight window: it starts on one day and ends on the next one.
    if minutes >= start_minutes:
        return weekday in window["days"]
    if minutes < end_minutes:
        return ((weekday - 1) % 7) in window["days"]
    return False


def is_within(
    windows: Iterable[Dict[str, Any]],
    now: Optional[datetime] = None,
    tz_name: Optional[str] = None,
) -> bool:
    """Return True when *now* is inside at least one window."""
    parsed = [parse_window(w) for w in windows]
    if not parsed:
        return True
    local = _local_time(now, tz_name, parsed)
    return any(_window_active(window, local) for window in parsed)


def next_start(
    windows: Iterable[Dict[str, Any]],
    now: Optional[datetime] = None,
    tz_name: Optional[str] = None,
) -> Optional[datetime]:
    """Return the next moment a window opens, or None when there are no windows."""
    parsed = [parse_window(w) for w in windows]
    if not parsed:
        return None
    local = _local_time(now, tz_name, parsed)
    if any(_window_active(window, local) for window in parsed):
        return local
    best: Optional[datetime] = None
    for offset in range(0, 8):
        day = local.date() + timedelta(days=offset)
        for window in parsed:
            if day.weekday() not in window["days"]:
                continue
            sh, sm = _parse_hhmm(window["start"])
            candidate = datetime(day.year, day.month, day.day, sh, sm, tzinfo=local.tzinfo)
            if candidate > local and (best is None or candidate < best):
                best = candidate
    return best


def describe_windows(windows: Iterable[Dict[str, Any]]) -> str:
    """Return a short human-readable summary of the schedule."""
    parsed = [parse_window(w) for w in windows]
    if not parsed:
        return "always"
    lines = []
    for window in parsed:
        days = _compact_days(window["days"])
        lines.append(f"{days} {window['start']}-{window['end']}")
    return "; ".join(lines)


def _compact_days(days: Iterable[int]) -> str:
    values = sorted(set(int(day) for day in days))
    if values == list(range(7)):
        return "daily"
    parts: List[str] = []
    start = previous = values[0]
    for day in values[1:] + [None]:  # type: ignore[list-item]
        if day is not None and day == previous + 1:
            previous = day
            continue
        if previous - start >= 2:
            parts.append(f"{DAY_NAMES[start]}-{DAY_NAMES[previous]}")
        elif previous > start:
            parts.append(DAY_NAMES[start])
            parts.append(DAY_NAMES[previous])
        else:
            parts.append(DAY_NAMES[start])
        if day is not None:
            start = previous = day
    return ",".join(parts)


class DownloadScheduler:
    """Background loop that runs due queue jobs only inside allowed windows."""

    def __init__(
        self,
        queue: Any,
        downloader_factory: Callable[[], Any],
        windows: Optional[Iterable[Dict[str, Any]]] = None,
        *,
        tz_name: Optional[str] = None,
        concurrency: int = 1,
        poll_seconds: float = 5.0,
        enabled: bool = True,
        db: Optional[Any] = None,
        on_event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ):
        self.queue = queue
        self.downloader_factory = downloader_factory
        self.windows = parse_windows(list(windows or []))
        self.tz_name = tz_name
        self.concurrency = max(1, int(concurrency or 1))
        self.poll_seconds = max(0.2, float(poll_seconds or 5.0))
        self.enabled = bool(enabled)
        self.db = db
        self.on_event = on_event
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._running_lock = threading.Lock()
        self._cycle_running = False
        self.last_cycle: Optional[Dict[str, Any]] = None
        self.cycles = 0

    # ------------------------------------------------------------- controls
    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="mediavault-scheduler")
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)
            self._thread = None

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def status(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        active = not self.windows or is_within(self.windows, now, self.tz_name)
        upcoming = next_start(self.windows, now, self.tz_name) if self.windows else None
        return {
            "enabled": self.enabled,
            "running": self.running,
            "paused": self._paused.is_set(),
            "active": active,
            "within_window": active,
            "windows": self.windows,
            "timezone": self.tz_name or str(resolve_tz(None, self.windows)),
            "next_start": upcoming.strftime("%Y-%m-%d %H:%M:%S") if upcoming else None,
            "description": describe_windows(self.windows),
            "cycles": self.cycles,
        }

    def allow_now(self, now: Optional[datetime] = None) -> bool:
        if not self.enabled or self._paused.is_set():
            return False
        return is_within(self.windows, now, self.tz_name)

    # --------------------------------------------------------------- cycles
    def run_once(self, force: bool = False) -> Dict[str, Any]:
        """Run one scheduler cycle.  Return a small report."""
        with self._running_lock:
            if self._cycle_running:
                return {"ok": False, "skipped": True, "reason": "cycle already running"}
            self._cycle_running = True
        try:
            now = datetime.now()
            if not force and not self.allow_now(now):
                report = {"ok": True, "ran": 0, "waiting": True, "status": self.status(now)}
                self.last_cycle = report
                return report
            pending = self.queue.ordered_pending()
            if not pending:
                report = {"ok": True, "ran": 0, "waiting": False}
                self.last_cycle = report
                return report
            results: List[Any] = []
            if self.concurrency > 1 and hasattr(self.queue, "run_parallel"):
                results = self.queue.run_parallel(
                    self.downloader_factory,
                    limit=len(pending),
                    concurrency=self.concurrency,
                )
            else:
                downloader = self.downloader_factory()
                results = self.queue.run(downloader, limit=len(pending))
            self.cycles += 1
            report = {
                "ok": True,
                "ran": len(results),
                "succeeded": sum(1 for r in results if getattr(r, "ok", False)),
                "failed": sum(1 for r in results if not getattr(r, "ok", False)),
                "waiting": False,
            }
            self.last_cycle = report
            if self.db is not None:
                try:
                    self.db.add_event("schedule.cycle", "Queue cycle finished", report)
                except Exception:
                    pass
            if self.on_event:
                try:
                    self.on_event("cycle", report)
                except Exception:
                    pass
            return report
        finally:
            self._cycle_running = False

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception:
                pass
            self._stop.wait(self.poll_seconds)


__all__ = [
    "DAY_NAMES",
    "DownloadScheduler",
    "describe_windows",
    "is_within",
    "next_start",
    "parse_days",
    "parse_window",
    "parse_windows",
    "resolve_tz",
]
