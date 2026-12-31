"""Distributed download workers backed by the central SQLite database.

The central server keeps workers and jobs in SQLite.  Worker nodes talk to the
server over HTTP with their own token, claim one job at a time, and report the
result.  Expired leases move a job back to the queue so that another worker can
take it; the lease check prevents two workers from running the same job.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from .db import Database, now_text
from .exceptions import MVDError


class WorkerError(MVDError):
    """Worker or job error."""


def _token_hash(token: str) -> str:
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def _public_worker(row: Dict[str, Any], online_seconds: float = 30.0) -> Dict[str, Any]:
    now = time.time()
    online = now - float(row.get("last_seen") or 0) <= online_seconds
    worker = {key: value for key, value in row.items() if key != "token_hash"}
    worker["online"] = online
    try:
        worker["capabilities"] = json.loads(worker.get("capabilities") or "[]")
    except (TypeError, ValueError):
        worker["capabilities"] = []
    return worker


def register_worker(
    db: Database, name: str, url: Optional[str] = None, capabilities: Optional[List[str]] = None
) -> Dict[str, Any]:
    """Create one worker and return its token once (only the hash is stored)."""
    worker_name = str(name or "").strip()
    if not worker_name:
        raise WorkerError("Worker name is required.")
    worker_id = secrets.token_hex(6)
    token = "mvdw_" + secrets.token_urlsafe(24)
    db.execute(
        "INSERT INTO workers(id, name, token_hash, url, status, last_seen, capabilities) "
        "VALUES (?, ?, ?, ?, 'idle', ?, ?)",
        (
            worker_id, worker_name, _token_hash(token), url, time.time(),
            json.dumps(list(capabilities or ["yt-dlp", "ffmpeg"])),
        ),
    )
    db.add_event("worker.register", f"Worker registered: {worker_name}", {"id": worker_id})
    return {"id": worker_id, "name": worker_name, "token": token}


def authenticate_worker(db: Database, token: str) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    row = db.query_one("SELECT * FROM workers WHERE token_hash = ?", (_token_hash(token),))
    if row is None:
        return None
    if not hmac.compare_digest(str(row["token_hash"]), _token_hash(token)):
        return None
    return row


def list_workers(db: Database, online_seconds: float = 30.0) -> List[Dict[str, Any]]:
    rows = db.query("SELECT * FROM workers ORDER BY name")
    return [_public_worker(row, online_seconds) for row in rows]


def remove_worker(db: Database, worker_id: str) -> bool:
    cur = db.execute("DELETE FROM workers WHERE id = ?", (str(worker_id),))
    return cur.rowcount > 0


class WorkerQueue:
    """Central job queue with leases for workers."""

    def __init__(self, db: Database, lease_seconds: float = 300.0):
        self.db = db
        self.lease_seconds = float(lease_seconds)

    def submit(
        self,
        url: str,
        *,
        media_type: str = "video",
        kwargs: Optional[Dict[str, Any]] = None,
        priority: int = 0,
        owner_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        text = str(url or "").strip()
        if not text:
            raise WorkerError("url is required")
        job_id = secrets.token_hex(6)
        self.db.execute(
            "INSERT INTO worker_jobs(id, url, media_type, kwargs, status, priority, created_at, owner_id) "
            "VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)",
            (job_id, text, str(media_type or "video"), json.dumps(kwargs or {}, ensure_ascii=False),
             int(priority or 0), now_text(), owner_id),
        )
        return self.get(job_id) or {"id": job_id}

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.query_one("SELECT * FROM worker_jobs WHERE id = ?", (str(job_id),))
        return self._decorate(row)

    @staticmethod
    def _decorate(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        for key in ("kwargs", "result"):
            value = row.get(key)
            if isinstance(value, str) and value:
                try:
                    row[key] = json.loads(value)
                except ValueError:
                    pass
        return row

    def list(self, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        if status:
            rows = self.db.query(
                "SELECT * FROM worker_jobs WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (str(status), int(limit)),
            )
        else:
            rows = self.db.query("SELECT * FROM worker_jobs ORDER BY created_at DESC LIMIT ?", (int(limit),))
        return [self._decorate(row) or {} for row in rows]

    def stats(self) -> Dict[str, int]:
        rows = self.db.query("SELECT status, COUNT(*) AS n FROM worker_jobs GROUP BY status")
        result = {"pending": 0, "running": 0, "done": 0, "failed": 0, "cancelled": 0}
        for row in rows:
            result[str(row["status"])] = int(row["n"])
        return result

    def release_expired(self, now: Optional[float] = None) -> int:
        current = now if now is not None else time.time()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE worker_jobs SET status = 'pending', worker_id = NULL, lease_until = NULL, "
                "error = 'worker lease expired' WHERE status = 'running' AND lease_until IS NOT NULL "
                "AND lease_until < ?",
                (current,),
            )
            return cur.rowcount

    def claim(self, worker_id: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """Give one pending job to *worker_id* and set a lease on it."""
        current = now if now is not None else time.time()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE worker_jobs SET status = 'pending', worker_id = NULL, lease_until = NULL, "
                "error = 'worker lease expired' WHERE status = 'running' AND lease_until IS NOT NULL "
                "AND lease_until < ?",
                (current,),
            )
            row = conn.execute(
                "SELECT * FROM worker_jobs WHERE status = 'pending' "
                "ORDER BY priority DESC, created_at ASC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE worker_jobs SET status = 'running', worker_id = ?, lease_until = ?, "
                "attempts = attempts + 1 WHERE id = ?",
                (worker_id, current + self.lease_seconds, row["id"]),
            )
            claimed = conn.execute("SELECT * FROM worker_jobs WHERE id = ?", (row["id"],)).fetchone()
        return self._decorate(dict(claimed) if claimed else None)

    def renew(self, worker_id: str, job_id: str) -> bool:
        cur = self.db.execute(
            "UPDATE worker_jobs SET lease_until = ? WHERE id = ? AND worker_id = ? AND status = 'running'",
            (time.time() + self.lease_seconds, str(job_id), str(worker_id)),
        )
        return cur.rowcount > 0

    def complete(
        self, worker_id: str, job_id: str, ok: bool, result: Any = None, error: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        row = self.db.query_one("SELECT * FROM worker_jobs WHERE id = ?", (str(job_id),))
        if row is None:
            return None
        if row["worker_id"] != worker_id or row["status"] != "running":
            raise WorkerError("Job is not owned by this worker or is no longer running.")
        self.db.execute(
            "UPDATE worker_jobs SET status = ?, result = ?, error = ?, finished_at = ?, lease_until = NULL "
            "WHERE id = ?",
            (
                "done" if ok else "failed",
                json.dumps(result, ensure_ascii=False, default=str),
                None if ok else (error or "download failed"),
                now_text(),
                str(job_id),
            ),
        )
        self.db.add_event(
            "worker.job", "Worker job finished", {"job": str(job_id), "worker": worker_id, "ok": bool(ok)}
        )
        return self.get(str(job_id))

    def cancel(self, job_id: str) -> bool:
        cur = self.db.execute(
            "UPDATE worker_jobs SET status = 'cancelled', finished_at = ?, lease_until = NULL "
            "WHERE id = ? AND status IN ('pending', 'running')",
            (now_text(), str(job_id)),
        )
        return cur.rowcount > 0

    def retry_failed(self) -> int:
        cur = self.db.execute(
            "UPDATE worker_jobs SET status = 'pending', worker_id = NULL, lease_until = NULL, "
            "error = NULL, result = NULL, finished_at = NULL WHERE status IN ('failed', 'cancelled')"
        )
        return cur.rowcount

    def clear(self) -> int:
        cur = self.db.execute("DELETE FROM worker_jobs WHERE status IN ('done', 'failed', 'cancelled')")
        return cur.rowcount


class WorkerClient:
    """Worker node: claim jobs from a central server and download them."""

    def __init__(
        self,
        server_url: str,
        token: str,
        *,
        name: Optional[str] = None,
        downloader_factory: Optional[Callable[[], Any]] = None,
        poll_seconds: float = 2.0,
        heartbeat_seconds: float = 15.0,
        timeout: float = 30.0,
    ):
        self.server_url = str(server_url or "").rstrip("/")
        if not self.server_url.startswith(("http://", "https://")):
            raise WorkerError("Worker server URL must start with http:// or https://")
        self.token = str(token or "")
        if not self.token:
            raise WorkerError("Worker token is required.")
        self.name = name or "worker"
        self.downloader_factory = downloader_factory
        self.poll_seconds = max(0.1, float(poll_seconds))
        self.heartbeat_seconds = max(1.0, float(heartbeat_seconds))
        self.timeout = float(timeout)
        self.stop_event = threading.Event()
        self.completed = 0
        self.failed = 0
        self._last_job_id: Optional[str] = None

    def _request(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = f"{self.server_url}{path}"
        data = json.dumps(payload or {}).encode("utf-8") if payload is not None else None
        headers = {"X-Worker-Token": self.token, "Content-Type": "application/json"}
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8") or "{}"
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise WorkerError(f"Server error {exc.code}: {body[:200]}") from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise WorkerError(f"Cannot reach server: {exc}") from exc

    def heartbeat(self, status: str = "idle") -> Dict[str, Any]:
        return self._request("POST", "/api/workers/heartbeat", {"status": status, "name": self.name})

    def _make_downloader(self) -> Any:
        if self.downloader_factory is not None:
            return self.downloader_factory()
        from .downloader import MVDownloader

        return MVDownloader()

    def run_once(self) -> Optional[Dict[str, Any]]:
        """Claim and run one job.  Return the result or None when idle."""
        self.heartbeat("idle")
        response = self._request("POST", "/api/workers/claim", {})
        job = response.get("job")
        if not job:
            return None
        job_id = str(job["id"])
        self._last_job_id = job_id
        self.heartbeat("busy")
        try:
            downloader = self._make_downloader()
            from .models import MediaType

            media_type = job.get("media_type") or "video"
            kwargs = job.get("kwargs") or {}
            result = downloader.download(job["url"], media_type=MediaType(media_type), **kwargs)
            payload = result.as_dict() if hasattr(result, "as_dict") else {"ok": bool(result)}
            ok = bool(payload.get("ok"))
            self._request(
                "POST",
                "/api/workers/complete",
                {"job_id": job_id, "ok": ok, "result": payload, "error": payload.get("error")},
            )
            if ok:
                self.completed += 1
            else:
                self.failed += 1
            return {"job_id": job_id, "ok": ok, "result": payload}
        except Exception as exc:
            self.failed += 1
            try:
                self._request(
                    "POST",
                    "/api/workers/complete",
                    {"job_id": job_id, "ok": False, "error": str(exc)},
                )
            except WorkerError:
                pass
            return {"job_id": job_id, "ok": False, "error": str(exc)}

    def run(self, *, once: bool = False, max_jobs: int = 0) -> int:
        """Run until stopped (or once).  Return the number of finished jobs."""
        done = 0
        while not self.stop_event.is_set():
            try:
                result = self.run_once()
            except WorkerError:
                result = None
            if result is not None:
                done += 1
                if max_jobs and done >= max_jobs:
                    break
            else:
                if once:
                    break
                self.stop_event.wait(self.poll_seconds)
            if once:
                break
        return done

    def stop(self) -> None:
        self.stop_event.set()


__all__ = [
    "WorkerClient",
    "WorkerError",
    "WorkerQueue",
    "authenticate_worker",
    "list_workers",
    "register_worker",
    "remove_worker",
]
