"""Persistent download queue with resume support."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Union

from .config import Config, default_config_path
from .exceptions import MVDError
from .models import DownloadResult, MediaType

SCHEDULE_FORMAT = "%Y-%m-%d %H:%M:%S"

PENDING = "pending"
RUNNING = "running"
DONE = "ok"
FAILED = "failed"


def default_queue_path() -> Path:
    """Return the default queue file next to the config file."""
    return default_config_path().parent / "queue.json"


def shutdown_command(platform: Optional[str] = None) -> List[str]:
    """Return the platform command that turns the computer off."""
    system = str(platform or sys.platform).lower()
    if system.startswith("win") or system == "nt":
        return ["shutdown", "/s", "/t", "0"]
    if system == "darwin":
        return ["osascript", "-e", 'tell application "System Events" to shut down']
    if shutil.which("systemctl"):
        return ["systemctl", "poweroff"]
    return ["shutdown", "-h", "now"]


def shutdown_computer(platform: Optional[str] = None, runner: Any = None) -> Dict[str, Any]:
    """Turn the computer off. *runner* can be replaced in tests."""
    command = shutdown_command(platform)
    run = runner or subprocess.run
    try:
        completed = run(command, check=False)
    except OSError as exc:
        return {"ok": False, "command": command, "error": str(exc)}
    code = int(getattr(completed, "returncode", 0) or 0)
    return {"ok": code == 0, "command": command, "returncode": code}


def queue_window_open(window: Optional[str], now: Optional[Any] = None) -> bool:
    """Return True when *window* (``HH:MM-HH:MM``) is empty or contains *now*."""
    if not window:
        return True
    from .scheduler import is_within, parse_window

    try:
        parsed = parse_window(str(window).strip())
    except ValueError as exc:
        raise ValueError(f"Invalid queue window {window!r}: {exc}") from exc
    return bool(is_within([parsed], now))


def _download_kwargs(job: Dict[str, Any]) -> Dict[str, Any]:
    """Job kwargs with ``rate_limit`` mapped to the yt-dlp ``ratelimit`` key."""
    kwargs = dict(job.get("kwargs") or {})
    rate = kwargs.pop("rate_limit", None)
    if rate:
        kwargs.setdefault("ratelimit", str(rate))
    return kwargs


class DownloadQueue:
    """Store download jobs in a JSON file so they can be resumed later."""

    def __init__(self, path: Optional[Union[str, os.PathLike[str]]] = None, *, db: Any = None):
        self.path = Path(path).expanduser() if path else default_queue_path()
        self.db = db
        self._lock = threading.Lock()
        self._items: List[Dict[str, Any]] = []
        self.load()

    # ----------------------------------------------------------------- storage
    def load(self) -> List[Dict[str, Any]]:
        if self.db is not None:
            return self._load_db()
        with self._lock:
            self._items = []
            if self.path.is_file():
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise MVDError(f"Cannot read queue file {self.path}: {exc}") from exc
                if isinstance(data, dict):
                    data = data.get("items", [])
                if isinstance(data, list):
                    self._items = [item for item in data if isinstance(item, dict)]
            # Jobs left in "running" state from a stopped process go back to pending.
            for item in self._items:
                if item.get("status") == RUNNING:
                    item["status"] = PENDING
            return [dict(item) for item in self._items]

    def _load_db(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self.db.query("SELECT * FROM download_queue ORDER BY added_at, id")
            self._items = []
            for row in rows:
                try:
                    kwargs = json.loads(row.get("kwargs") or "{}")
                except (TypeError, ValueError):
                    kwargs = {}
                item = {
                    "id": row["id"],
                    "url": row["url"],
                    "media_type": row.get("media_type") or "video",
                    "kwargs": kwargs,
                    "priority": int(row.get("priority") or 0),
                    "scheduled_for": row.get("scheduled_for"),
                    "status": row.get("status") or PENDING,
                    "attempts": int(row.get("attempts") or 0),
                    "path": row.get("path"),
                    "error": row.get("error"),
                    "added_at": row.get("added_at"),
                    "finished_at": row.get("finished_at"),
                }
                if item["status"] == RUNNING:
                    item["status"] = PENDING
                self._items.append(item)
            return [dict(item) for item in self._items]

    def _save_db(self) -> None:
        with self._lock:
            items = [dict(item) for item in self._items]
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM download_queue")
            for item in items:
                conn.execute(
                    "INSERT INTO download_queue(id, url, media_type, kwargs, priority, scheduled_for, "
                    "status, attempts, path, error, added_at, finished_at, owner_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(item.get("id")), str(item.get("url")),
                        str(item.get("media_type") or "video"),
                        json.dumps(item.get("kwargs") or {}, ensure_ascii=False),
                        int(item.get("priority") or 0), item.get("scheduled_for"),
                        str(item.get("status") or PENDING), int(item.get("attempts") or 0),
                        item.get("path"), item.get("error"),
                        str(item.get("added_at") or time.strftime("%Y-%m-%d %H:%M:%S")),
                        item.get("finished_at"), item.get("owner_id"),
                    ),
                )

    def save(self) -> None:
        if self.db is not None:
            self._save_db()
            return
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            payload = {"version": 1, "items": self._items}
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    # -------------------------------------------------------------- operations
    def add(
        self,
        url: str,
        media_type: Union[str, MediaType] = MediaType.VIDEO,
        priority: int = 0,
        scheduled_for: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Add one job. Duplicate pending/ok URLs are ignored.

        *priority* is an integer (higher runs first). *scheduled_for* is a
        ``YYYY-MM-DD HH:MM:SS`` time; the job waits until then.
        """
        text = str(url).strip()
        if not text:
            raise ValueError("URL must not be empty")
        if scheduled_for is not None:
            scheduled_for = str(scheduled_for).strip() or None
            if scheduled_for:
                try:
                    datetime.strptime(scheduled_for, SCHEDULE_FORMAT)
                except ValueError as exc:
                    raise ValueError(
                        "scheduled_for must use YYYY-MM-DD HH:MM:SS"
                    ) from exc
        mt = MediaType(media_type).value
        with self._lock:
            for item in self._items:
                if item.get("url") == text and item.get("media_type") == mt:
                    return dict(item)
            payload_kwargs = dict(kwargs)
            if payload_kwargs.get("rate_limit"):
                payload_kwargs["rate_limit"] = str(payload_kwargs["rate_limit"])
            item = {
                "id": uuid.uuid4().hex[:12],
                "url": text,
                "media_type": mt,
                "kwargs": payload_kwargs,
                "priority": int(priority or 0),
                "scheduled_for": scheduled_for,
                "status": PENDING,
                "attempts": 0,
                "path": None,
                "error": None,
                "added_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._items.append(item)
        self.save()
        return dict(item)

    def ordered_pending(self, now: Optional[Any] = None) -> List[Dict[str, Any]]:
        """Pending jobs that are due now, highest priority first."""
        current = now if now is not None else time.strftime("%Y-%m-%d %H:%M:%S")
        if not isinstance(current, str):
            current = current.strftime("%Y-%m-%d %H:%M:%S")
        due: List[Dict[str, Any]] = []
        for item in self.pending():
            when = item.get("scheduled_for")
            if when and str(when) > current:
                continue
            due.append(item)

        def sort_key(item: Dict[str, Any]) -> tuple:
            when = item.get("scheduled_for") or ""
            return (0 if when else 1, when, -int(item.get("priority") or 0), item.get("added_at") or "")

        due.sort(key=sort_key)
        return due

    def next_scheduled(self) -> Optional[str]:
        """Return the earliest future schedule time, or None."""
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        future = [
            str(item.get("scheduled_for"))
            for item in self.pending()
            if item.get("scheduled_for") and str(item.get("scheduled_for")) > now
        ]
        return min(future) if future else None

    def add_many(
        self, urls: Iterable[str], media_type: Union[str, MediaType] = MediaType.VIDEO, **kwargs: Any
    ) -> List[Dict[str, Any]]:
        return [self.add(url, media_type=media_type, **kwargs) for url in urls]

    def items(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            result = [dict(item) for item in self._items]
        if status:
            result = [item for item in result if item.get("status") == status]
        return result

    def pending(self) -> List[Dict[str, Any]]:
        return self.items(status=PENDING)

    def get(self, item_id: str) -> Optional[Dict[str, Any]]:
        for item in self.items():
            if item.get("id") == item_id:
                return item
        return None

    def remove(self, item_id: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [item for item in self._items if item.get("id") != item_id]
            removed = len(self._items) != before
        if removed:
            self.save()
        return removed

    def clear(self, include_pending: bool = False) -> int:
        """Remove finished jobs. With *include_pending* remove every job."""
        with self._lock:
            before = len(self._items)
            if include_pending:
                self._items = []
            else:
                self._items = [item for item in self._items if item.get("status") == PENDING]
            removed = before - len(self._items)
        if removed:
            self.save()
        return removed

    def retry_failed(self) -> int:
        """Move failed jobs back to pending. Return the number of jobs reset."""
        count = 0
        with self._lock:
            for item in self._items:
                if item.get("status") == FAILED:
                    item["status"] = PENDING
                    item["error"] = None
                    count += 1
        if count:
            self.save()
        return count

    def _claim_next(self, limit_ids: Optional[set] = None) -> Optional[Dict[str, Any]]:
        """Mark and return the next due job as running (thread-safe)."""
        with self._lock:
            current = time.strftime("%Y-%m-%d %H:%M:%S")
            due: List[Dict[str, Any]] = []
            for item in self._items:
                if item.get("status") != PENDING:
                    continue
                when = item.get("scheduled_for")
                if when and str(when) > current:
                    continue
                if limit_ids is not None and item.get("id") not in limit_ids:
                    continue
                due.append(item)
            due.sort(
                key=lambda item: (
                    0 if item.get("scheduled_for") else 1,
                    item.get("scheduled_for") or "",
                    -int(item.get("priority") or 0),
                    item.get("added_at") or "",
                )
            )
            if not due:
                return None
            job = due[0]
            job["status"] = RUNNING
            job["attempts"] = int(job.get("attempts") or 0) + 1
            claimed = dict(job)
        self.save()
        return claimed

    def _finish(self, job_id: str, result: DownloadResult) -> None:
        with self._lock:
            for stored in self._items:
                if stored.get("id") == job_id:
                    stored["status"] = DONE if result.ok else FAILED
                    stored["path"] = str(result.path) if result.path else None
                    stored["error"] = result.error
                    stored["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.save()

    def _run_job(
        self, downloader: Any, job: Dict[str, Any], count_attempt: bool = True
    ) -> DownloadResult:
        """Run one claimed job once and store the result."""
        job_id = job["id"]
        media_type = MediaType(job.get("media_type", "video"))
        with self._lock:
            for stored in self._items:
                if stored.get("id") == job_id:
                    stored["status"] = RUNNING
                    if count_attempt:
                        stored["attempts"] = int(stored.get("attempts") or 0) + 1
        self.save()
        try:
            result = downloader.download(
                job["url"], media_type=media_type, **_download_kwargs(job)
            )
        except Exception as exc:  # keep the queue usable after unexpected errors
            result = DownloadResult(url=job["url"], ok=False, error=str(exc), media_type=media_type)
        self._finish(job_id, result)
        return result

    def _requeue_if_retryable(self, job_id: str, max_attempts: int) -> bool:
        """Put a failed job back to pending when it has attempts left."""
        if int(max_attempts or 1) < 2:
            return False
        retry = False
        with self._lock:
            for stored in self._items:
                if stored.get("id") == job_id and stored.get("status") == FAILED:
                    if int(stored.get("attempts") or 0) < int(max_attempts):
                        stored["status"] = PENDING
                        stored["error"] = None
                        stored["finished_at"] = None
                        retry = True
                    break
        if retry:
            self.save()
        return retry
    def run_parallel(
        self,
        downloader_factory: Callable[[], Any],
        limit: Optional[int] = None,
        concurrency: int = 2,
        retry_failed: bool = False,
        max_attempts: Optional[int] = None,
    ) -> List[DownloadResult]:
        """Run due jobs with several workers.  Each job needs its own downloader."""
        from concurrent.futures import ThreadPoolExecutor

        if retry_failed:
            self.retry_failed()
        worker_count = max(1, int(concurrency or 1))
        attempts_allowed = max(1, int(max_attempts or 1))
        max_jobs = len(self.ordered_pending()) if limit is None else max(0, int(limit))
        if max_jobs == 0:
            return []
        results: List[DownloadResult] = []
        results_lock = threading.Lock()

        def worker() -> None:
            nonlocal max_jobs
            while True:
                with results_lock:
                    if max_jobs <= 0:
                        return
                    job = self._claim_next()
                    if job is None:
                        return
                    max_jobs -= 1
                try:
                    downloader = downloader_factory()
                except Exception as exc:
                    result = DownloadResult(
                        url=job["url"], ok=False, error=str(exc),
                        media_type=MediaType(job.get("media_type", "video")),
                    )
                    self._finish(job["id"], result)
                    with results_lock:
                        results.append(result)
                    continue
                # _claim_next already counted the first attempt.
                claimed = int(job.get("attempts") or 0)
                remaining = max(1, attempts_allowed - max(0, claimed - 1))
                for _attempt in range(remaining):
                    result = self._run_job(downloader, job, count_attempt=_attempt > 0)
                    if result.ok:
                        break
                with results_lock:
                    results.append(result)

        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            futures = [pool.submit(worker) for _ in range(worker_count)]
            for future in futures:
                future.result()
        return results

    def run(
        self,
        downloader: Any,
        limit: Optional[int] = None,
        retry_failed: bool = False,
        stop_on_error: bool = False,
        on_result: Optional[Callable[[Dict[str, Any], DownloadResult], None]] = None,
        max_attempts: Optional[int] = None,
    ) -> List[DownloadResult]:
        """Run pending jobs (and failed jobs when *retry_failed* is True).

        With *max_attempts* above 1 a failed job goes back to pending and is
        tried again until it reaches the attempt limit.
        """
        if retry_failed:
            self.retry_failed()
        attempts_allowed = max(1, int(max_attempts or 1))
        results: List[DownloadResult] = []
        jobs = self.ordered_pending()
        if limit is not None and limit >= 0:
            jobs = jobs[: int(limit)]
        queue_ids = [job["id"] for job in jobs]
        while queue_ids:
            retry_ids: List[str] = []
            for job_id in queue_ids:
                job = self.get(job_id)
                if not job or job.get("status") != PENDING:
                    continue
                result = self._run_job(downloader, job)
                results.append(result)
                if on_result:
                    on_result(job, result)
                if not result.ok:
                    if stop_on_error:
                        return results
                    if self._requeue_if_retryable(job_id, attempts_allowed):
                        retry_ids.append(job_id)
            queue_ids = retry_ids
        return results


__all__ = [
    "DownloadQueue",
    "default_queue_path",
    "queue_window_open",
    "shutdown_command",
    "shutdown_computer",
    "PENDING",
    "RUNNING",
    "DONE",
    "FAILED",
]
