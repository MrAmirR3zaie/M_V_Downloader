"""Playlist and channel synchronisation with history and a background scheduler."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from .config import default_config_path
from .events import EventType, emit_all
from .exceptions import MVDError
from .models import MediaType

logger = logging.getLogger("mediavault")


def default_sync_path() -> Path:
    return default_config_path().parent / "sync_jobs.json"


def default_sync_history_path() -> Path:
    return default_config_path().parent / "sync_history.jsonl"


class SyncManager:
    """Store sync jobs and download only new entries of a playlist or channel."""

    def __init__(
        self,
        path: Optional[Union[str, os.PathLike[str]]] = None,
        history_file: Optional[Union[str, os.PathLike[str]]] = None,
    ):
        self.path = Path(path).expanduser() if path else default_sync_path()
        self.history_file = (
            Path(history_file).expanduser() if history_file else default_sync_history_path()
        )
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self.load()

    # ----------------------------------------------------------------- storage
    def load(self) -> List[Dict[str, Any]]:
        self._jobs = {}
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise MVDError(f"Cannot read sync file {self.path}: {exc}") from exc
            if isinstance(data, dict):
                data = data.get("jobs", {})
            if isinstance(data, list):
                data = {str(item.get("id")): item for item in data if isinstance(item, dict)}
            if isinstance(data, dict):
                self._jobs = {
                    str(key): dict(value)
                    for key, value in data.items()
                    if isinstance(value, dict) and value.get("url")
                }
        return self.list()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        payload = {"version": 1, "jobs": self._jobs}
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    # -------------------------------------------------------------- operations
    def add(
        self,
        url: str,
        *,
        kind: str = "playlist",
        output_dir: str = ".",
        media_type: str = "music",
        fmt: Optional[str] = None,
        quality: Optional[str] = None,
        interval_minutes: int = 60,
        name: Optional[str] = None,
        **extra: Any,
    ) -> Dict[str, Any]:
        text = str(url or "").strip()
        if not text.startswith(("http://", "https://")):
            raise ValueError("Sync URL must start with http:// or https://")
        kind_norm = str(kind or "playlist").lower()
        if kind_norm not in ("playlist", "channel"):
            raise ValueError("kind must be playlist or channel")
        mt = str(media_type or "music").lower()
        if mt not in ("music", "video", "audio"):
            raise ValueError("media_type must be music, audio or video")
        for existing in self._jobs.values():
            if existing.get("url") == text:
                return dict(existing)
        job_id = uuid.uuid4().hex[:10]
        job = {
            "id": job_id,
            "name": name or text,
            "url": text,
            "kind": kind_norm,
            "output_dir": str(Path(output_dir).expanduser()) if output_dir else ".",
            "media_type": mt,
            "fmt": fmt or ("mp3" if mt in ("music", "audio") else "mp4"),
            "quality": quality or ("320" if mt in ("music", "audio") else "best"),
            "interval_minutes": max(1, int(interval_minutes)),
            "extra": dict(extra),
            "seen": [],
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "last_sync": None,
            "last_error": None,
            "items_done": 0,
        }
        self._jobs[job_id] = job
        self.save()
        return dict(job)

    def list(self) -> List[Dict[str, Any]]:
        return [dict(job) for job in self._jobs.values()]

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        job = self._jobs.get(job_id)
        return dict(job) if job else None

    def remove(self, job_id: str) -> bool:
        if job_id in self._jobs:
            del self._jobs[job_id]
            self.save()
            return True
        return False

    def history(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        if not self.history_file.is_file():
            return []
        rows: List[Dict[str, Any]] = []
        for line in self.history_file.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
        rows.reverse()
        return rows[:limit] if limit is not None else rows

    def _append_history(self, entry: Dict[str, Any]) -> None:
        try:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            with self.history_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            logger.debug("Cannot write sync history", exc_info=True)

    # ------------------------------------------------------------------- sync
    def list_entries(self, downloader: Any, url: str, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """List playlist or channel entries without downloading media."""
        opts = downloader._base_opts(None, "%(title)s.%(ext)s")
        opts.update(
            {
                "skip_download": True,
                "extract_flat": "in_playlist",
                "quiet": True,
                "no_warnings": True,
                "noplaylist": False,
            }
        )
        if limit is not None and limit > 0:
            opts["playlistend"] = int(limit)
        info = downloader._extract(url, opts)
        entries: List[Dict[str, Any]] = []
        for entry in info.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            video_id = entry.get("id") or entry.get("url")
            item_url = (
                entry.get("webpage_url")
                or entry.get("url")
                or (f"https://www.youtube.com/watch?v={video_id}" if video_id else None)
            )
            if not item_url:
                continue
            entries.append(
                {
                    "id": str(video_id or item_url),
                    "url": str(item_url),
                    "title": entry.get("title"),
                }
            )
        return entries

    def sync(
        self,
        job_id: str,
        downloader: Any,
        *,
        download: bool = True,
        limit: Optional[int] = None,
        progress: Optional[Callable[[int, int, Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Find new entries of one job and download them independently."""
        job = self._jobs.get(job_id)
        if not job:
            raise MVDError(f"Sync job not found: {job_id}")
        emit_all(downloader.events if hasattr(downloader, "events") else None,
                 EventType.SYNC_STARTED, {"job_id": job_id, "url": job["url"], "kind": job["kind"]})
        report: Dict[str, Any] = {
            "job_id": job_id,
            "url": job["url"],
            "name": job.get("name"),
            "found": 0,
            "new": [],
            "downloaded": [],
            "errors": [],
        }
        try:
            entries = self.list_entries(downloader, job["url"], limit=limit)
        except Exception as exc:
            job["last_error"] = str(exc)
            job["last_sync"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self.save()
            report["errors"].append({"error": str(exc)})
            self._append_history(
                {"time": job["last_sync"], "job_id": job_id, "found": 0, "new": 0, "downloaded": 0, "errors": 1}
            )
            emit_all(downloader.events if hasattr(downloader, "events") else None,
                     EventType.SYNC_COMPLETED, {"job_id": job_id, "ok": False, "error": str(exc)})
            return report

        report["found"] = len(entries)
        seen = set(job.get("seen") or [])
        new_entries = [entry for entry in entries if entry["id"] not in seen]
        report["new"] = [entry["id"] for entry in new_entries]
        media_type = MediaType("music" if job.get("media_type") == "audio" else job.get("media_type", "music"))
        done_ids: List[str] = []
        total = len(new_entries)
        for index, entry in enumerate(new_entries, 1):
            if progress:
                try:
                    progress(index, total, entry)
                except Exception:
                    pass
            if not download:
                continue
            kwargs: Dict[str, Any] = {
                "fmt": job.get("fmt") or ("mp3" if media_type != MediaType.VIDEO else "mp4"),
                "quality": job.get("quality") or ("320" if media_type != MediaType.VIDEO else "best"),
                "output_dir": job.get("output_dir") or ".",
            }
            kwargs.update(dict(job.get("extra") or {}))
            if media_type == MediaType.VIDEO:
                kwargs["metadata"] = kwargs.pop("metadata", False)
            try:
                result = downloader.download(entry["url"], media_type=media_type, **kwargs)
                row = result.as_dict()
                row["id"] = entry["id"]
                row["title"] = result.title or entry.get("title")
                report["downloaded"].append(row)
                if result.ok:
                    done_ids.append(entry["id"])
                else:
                    report["errors"].append({"id": entry["id"], "error": result.error})
            except Exception as exc:
                report["errors"].append({"id": entry["id"], "error": str(exc)})

        job["seen"] = list(job.get("seen") or []) + done_ids
        job["items_done"] = int(job.get("items_done") or 0) + len(done_ids)
        job["last_sync"] = time.strftime("%Y-%m-%d %H:%M:%S")
        job["last_error"] = report["errors"][-1].get("error") if report["errors"] else None
        with self._lock:
            self._jobs[job_id] = job
            self.save()
        self._append_history(
            {
                "time": job["last_sync"],
                "job_id": job_id,
                "url": job["url"],
                "found": report["found"],
                "new": len(new_entries),
                "downloaded": len(done_ids),
                "errors": len(report["errors"]),
            }
        )
        emit_all(
            downloader.events if hasattr(downloader, "events") else None,
            EventType.SYNC_COMPLETED,
            {
                "job_id": job_id,
                "ok": not report["errors"],
                "found": report["found"],
                "new": len(new_entries),
                "downloaded": len(done_ids),
            },
        )
        return report

    def due_jobs(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Jobs whose interval since the last sync has passed."""
        current = now if now is not None else time.time()
        due = []
        for job in self.list():
            last = job.get("last_sync")
            interval = int(job.get("interval_minutes") or 60) * 60
            if not last:
                due.append(job)
                continue
            try:
                parsed = time.mktime(time.strptime(str(last), "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                due.append(job)
                continue
            if current - parsed >= interval:
                due.append(job)
        return due

    def sync_due(self, downloader: Any, download: bool = True, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Sync all jobs that are due now."""
        return [self.sync(job["id"], downloader, download=download, limit=limit) for job in self.due_jobs()]


class Scheduler:
    """Run a callback in a background thread at a fixed poll interval."""

    def __init__(
        self,
        callback: Callable[[], Any],
        poll_seconds: float = 30.0,
        stop_event: Optional[threading.Event] = None,
        run_immediately: bool = True,
    ):
        self.callback = callback
        self.poll_seconds = max(0.05, float(poll_seconds))
        self.stop_event = stop_event or threading.Event()
        self.run_immediately = bool(run_immediately)
        self._thread: Optional[threading.Thread] = None
        self.runs = 0
        self.last_error: Optional[str] = None
        self.last_run: Optional[float] = None

    def start(self) -> "Scheduler":
        if self._thread and self._thread.is_alive():
            return self
        self._thread = threading.Thread(target=self._loop, daemon=True, name="mediavault-scheduler")
        self._thread.start()
        return self

    def _loop(self) -> None:
        first = True
        while not self.stop_event.is_set():
            if not first or self.run_immediately:
                try:
                    self.callback()
                    self.last_error = None
                except Exception as exc:
                    self.last_error = str(exc)
                    logger.warning("Scheduler run failed: %s", exc)
                self.runs += 1
                self.last_run = time.time()
            first = False
            if self.stop_event.wait(self.poll_seconds):
                break

    def stop(self, timeout: float = 5.0) -> None:
        self.stop_event.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def __enter__(self) -> "Scheduler":
        return self.start()

    def __exit__(self, *exc_info: Any) -> None:
        self.stop()


__all__ = [
    "Scheduler",
    "SyncManager",
    "default_sync_history_path",
    "default_sync_path",
]
