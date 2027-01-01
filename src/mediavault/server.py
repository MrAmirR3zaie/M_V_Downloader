"""Local web dashboard, REST API (multi-user auth, API key, rate limit) and WebSocket server."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import secrets
import socket
import struct
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse

from .config import REDACTED, SENSITIVE_KEYS, Config, DEFAULTS
from .exceptions import MVDError
from .models import DownloadResult, MediaType

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
API_KEY_ENV = "MVD_API_KEY"
RATE_WINDOW_SECONDS = 60.0
MAX_BODY_BYTES = 1024 * 1024
DEVICE_PERMISSIONS = ("download", "queue", "read")
BLOCKED_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "metadata",
    "metadata.google.internal",
    "instance-data",
    "metadata.goog",
}


class ProgressHub:
    """Collect the latest progress status of downloads for the web page."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._files: Dict[str, Dict[str, Any]] = {}

    def update(self, key: str, status: Dict[str, Any]) -> None:
        if not isinstance(status, dict):
            return
        with self._lock:
            self._files[str(key)] = dict(status)

    def hook_for(self, key: str) -> Callable[[Dict[str, Any]], None]:
        return lambda status: self.update(key, status)

    def snapshot(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return {key: dict(value) for key, value in self._files.items()}

    def clear(self, key: Optional[str] = None) -> None:
        with self._lock:
            if key is None:
                self._files.clear()
            else:
                self._files.pop(str(key), None)


class DownloadRegistry:
    """Track background (async) download jobs started from the API."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: Dict[str, Dict[str, Any]] = {}

    def create(self, url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        job = {
            "id": uuid.uuid4().hex[:12],
            "url": url,
            "status": "running",
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": None,
            "result": None,
        }
        with self._lock:
            self._jobs[job["id"]] = job
        return dict(job)

    def finish(self, job_id: str, status: str, result: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job["status"] = status
            job["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            job["result"] = result

    def list(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(job) for job in self._jobs.values()]

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def remove(self, job_id: str) -> bool:
        with self._lock:
            return self._jobs.pop(job_id, None) is not None


class RateLimiter:
    """Sliding-window request limiter per client address."""

    def __init__(self, limit_per_minute: int = 0, window: float = RATE_WINDOW_SECONDS) -> None:
        self.limit = max(0, int(limit_per_minute or 0))
        self.window = float(window)
        self._lock = threading.Lock()
        self._hits: Dict[str, List[float]] = {}

    def allow(self, key: str, now: Optional[float] = None) -> Tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        if self.limit <= 0:
            return True, 0
        current = now if now is not None else time.time()
        with self._lock:
            hits = [stamp for stamp in self._hits.get(key, []) if current - stamp < self.window]
            if len(hits) >= self.limit:
                retry_after = max(1, int(self.window - (current - hits[0])) + 1)
                self._hits[key] = hits
                return False, retry_after
            hits.append(current)
            self._hits[key] = hits
            return True, 0


def websocket_accept(key: str) -> str:
    """Compute the Sec-WebSocket-Accept header value."""
    digest = hashlib.sha1((key + WS_GUID).encode("utf-8")).digest()
    return base64.b64encode(digest).decode("ascii")


def websocket_frame(payload: bytes) -> bytes:
    """Build one unmasked text frame (opcode 0x1)."""
    data = bytes(payload)
    header = bytearray([0x81])
    length = len(data)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack(">H", length))
    else:
        header.append(127)
        header.extend(struct.pack(">Q", length))
    return bytes(header) + data


def openapi_schema(rate_limit: int = 0) -> Dict[str, Any]:
    """Return an OpenAPI 3 description of the REST API."""

    def response(description: str, schema: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        content = (
            {"application/json": {"schema": schema or {"type": "object"}}} if schema else {}
        )
        return {"description": description, "content": content} if content else {"description": description}

    obj = {"type": "object", "additionalProperties": True}
    path_param = lambda name="id": [{"name": name, "in": "path", "required": True, "schema": {"type": "string"}}]  # noqa: E731
    paths: Dict[str, Any] = {
        "/api/health": {"get": {"summary": "Health check", "responses": {"200": response("Service is up", obj)}}},
        "/api/auth/status": {"get": {"summary": "Auth status", "responses": {"200": response("Status", obj)}}},
        "/api/auth/login": {"post": {"summary": "Login with username and password", "requestBody": {"required": True, "content": {"application/json": {"schema": obj}}}, "responses": {"200": response("Session token", obj), "401": response("Bad login")}}},
        "/api/auth/register": {"post": {"summary": "Register a standard user (when enabled)", "responses": {"200": response("User", obj), "403": response("Registration is off")}}},
        "/api/auth/logout": {"post": {"summary": "End the current session", "responses": {"200": response("Logged out", obj)}}},
        "/api/auth/me": {"get": {"summary": "Current user", "responses": {"200": response("User", obj)}}},
        "/api/auth/password": {"post": {"summary": "Change own password", "responses": {"200": response("Changed", obj)}}},
        "/api/users": {
            "get": {"summary": "List users (admin)", "responses": {"200": response("Users", obj)}},
            "post": {"summary": "Create user (admin)", "requestBody": {"required": True, "content": {"application/json": {"schema": obj}}}, "responses": {"200": response("User", obj)}},
        },
        "/api/users/{name}": {
            "patch": {"summary": "Change role or active state (admin)", "parameters": path_param("name"), "responses": {"200": response("User", obj)}},
            "delete": {"summary": "Delete user (admin)", "parameters": path_param("name"), "responses": {"200": response("Deleted", obj)}},
        },
        "/api/users/{name}/password": {"post": {"summary": "Reset a password (admin)", "parameters": path_param("name"), "responses": {"200": response("Changed", obj)}}},
        "/api/tokens": {
            "get": {"summary": "List API tokens", "responses": {"200": response("Tokens", obj)}},
            "post": {"summary": "Create API token (shown once)", "responses": {"200": response("Token", obj)}},
        },
        "/api/tokens/{id}": {"delete": {"summary": "Revoke API token", "parameters": path_param(), "responses": {"200": response("Revoked", obj)}}},
        "/api/audit": {"get": {"summary": "Audit log (admin)", "responses": {"200": response("Entries", obj)}}},
        "/api/download": {
            "post": {
                "summary": "Download a URL (set async=true for a background job)",
                "requestBody": {"required": True, "content": {"application/json": {"schema": obj}}},
                "responses": {"200": response("Download result", obj), "202": response("Background job started", obj), "400": response("Bad input"), "413": response("Body too large"), "429": response("Rate limit reached")},
            }
        },
        "/api/download/pause": {"post": {"summary": "Pause running downloads", "responses": {"200": response("Paused", obj)}}},
        "/api/download/resume": {"post": {"summary": "Resume paused downloads", "responses": {"200": response("Resumed", obj)}}},
        "/api/download/cancel": {"post": {"summary": "Cancel running downloads", "responses": {"200": response("Cancelled", obj)}}},
        "/api/downloads": {"get": {"summary": "List background downloads", "responses": {"200": response("Jobs", obj)}}},
        "/api/downloads/{id}": {
            "get": {"summary": "Get one background download", "parameters": path_param(), "responses": {"200": response("Job", obj), "404": response("Not found")}},
            "delete": {"summary": "Forget a background download", "parameters": path_param(), "responses": {"200": response("Removed")}},
        },
        "/api/downloads/{id}/cancel": {"post": {"summary": "Cancel one background download", "parameters": path_param(), "responses": {"200": response("Cancelling", obj)}}},
        "/api/queue": {"get": {"summary": "List queue jobs (limit, offset)", "responses": {"200": response("Queue items", obj)}}},
        "/api/queue/add": {"post": {"summary": "Add URLs to the queue", "requestBody": {"required": True, "content": {"application/json": {"schema": obj}}}, "responses": {"200": response("Added", obj), "400": response("Bad input")}}},
        "/api/queue/run": {"post": {"summary": "Run due queue jobs (limit, concurrency, max_attempts, retry_failed)", "responses": {"200": response("Results", obj)}}},
        "/api/queue/clear": {"post": {"summary": "Remove finished queue jobs", "responses": {"200": response("Removed", obj)}}},
        "/api/queue/retry": {"post": {"summary": "Move failed jobs back to pending", "responses": {"200": response("Reset", obj)}}},
        "/api/queue/{id}": {"delete": {"summary": "Remove one queue job", "parameters": path_param(), "responses": {"200": response("Removed"), "404": response("Not found")}}},
        "/api/config": {
            "get": {"summary": "Read settings", "responses": {"200": response("Settings", obj)}},
            "post": {"summary": "Update settings", "requestBody": {"required": True, "content": {"application/json": {"schema": obj}}}, "responses": {"200": response("Updated", obj), "400": response("Unknown setting")}},
        },
        "/api/history": {"get": {"summary": "Download history (limit, offset)", "responses": {"200": response("History", obj)}}},
        "/api/progress": {"get": {"summary": "Live progress of active downloads", "responses": {"200": response("Progress", obj)}}},
        "/api/files": {"get": {"summary": "List downloaded files in the output folder", "responses": {"200": response("Files", obj), "403": response("Outside the output folder")}}},
        "/api/rss": {"get": {"summary": "List RSS feeds", "responses": {"200": response("Feeds", obj)}}},
        "/api/rss/add": {"post": {"summary": "Add an RSS feed", "responses": {"200": response("Added", obj)}}},
        "/api/rss/check": {"post": {"summary": "Check feeds and download new items", "responses": {"200": response("Report", obj)}}},
        "/api/rss/{id}": {"delete": {"summary": "Remove an RSS feed", "parameters": path_param(), "responses": {"200": response("Removed"), "404": response("Not found")}}},
        "/api/sync": {"get": {"summary": "List sync jobs and history", "responses": {"200": response("Sync jobs", obj)}}},
        "/api/sync/add": {"post": {"summary": "Add a playlist/channel sync job", "responses": {"200": response("Added", obj)}}},
        "/api/sync/run": {"post": {"summary": "Run one or all due sync jobs", "responses": {"200": response("Reports", obj)}}},
        "/api/sync/{id}": {"delete": {"summary": "Remove a sync job", "parameters": path_param(), "responses": {"200": response("Removed"), "404": response("Not found")}}},
        "/api/library": {"get": {"summary": "Search the media library (query, fmt, source, sort, limit, offset)", "responses": {"200": response("Items", obj)}}},
        "/api/library/scan": {"post": {"summary": "Scan a folder and update the library", "responses": {"200": response("Scan report", obj)}}},
        "/api/library/refresh": {"post": {"summary": "Detect missing or restored files", "responses": {"200": response("Changed count", obj)}}},
        "/api/library/{id}": {
            "get": {"summary": "Library item details", "parameters": path_param(), "responses": {"200": response("Item", obj)}},
            "delete": {"summary": "Delete item file (needs confirm=1)", "parameters": path_param(), "responses": {"200": response("Deleted", obj)}},
        },
        "/api/library/{id}/thumbnail": {"get": {"summary": "Cover image bytes", "parameters": path_param(), "responses": {"200": {"description": "Image"}, "404": response("No cover")}}},
        "/api/library/{id}/file": {"get": {"summary": "Download the media file", "parameters": path_param(), "responses": {"200": {"description": "File"}}}},
        "/api/library/{id}/rename": {"post": {"summary": "Rename a library file", "parameters": path_param(), "responses": {"200": response("Renamed", obj)}}},
        "/api/analytics/summary": {"get": {"summary": "Totals, disk and top errors", "responses": {"200": response("Summary", obj)}}},
        "/api/analytics/daily": {"get": {"summary": "Daily downloads (days)", "responses": {"200": response("Series", obj)}}},
        "/api/analytics/weekly": {"get": {"summary": "Weekly downloads (weeks)", "responses": {"200": response("Series", obj)}}},
        "/api/analytics/monthly": {"get": {"summary": "Monthly downloads (months)", "responses": {"200": response("Series", obj)}}},
        "/api/analytics/errors": {"get": {"summary": "Most frequent errors", "responses": {"200": response("Errors", obj)}}},
        "/api/analytics/export": {"get": {"summary": "Export a report as CSV or JSON (report, format)", "responses": {"200": response("Export", obj)}}},
        "/api/backups": {
            "get": {"summary": "Backup history (admin)", "responses": {"200": response("Backups", obj)}},
            "post": {"summary": "Create a backup (admin)", "responses": {"200": response("Backup info", obj)}},
        },
        "/api/backups/verify": {"post": {"summary": "Verify a backup file (admin)", "responses": {"200": response("Verification", obj)}}},
        "/api/backups/restore": {"post": {"summary": "Restore a backup (admin)", "responses": {"200": response("Restore report", obj)}}},
        "/api/backups/prune": {"post": {"summary": "Apply the retention policy (admin)", "responses": {"200": response("Removed", obj)}}},
        "/api/conversions/profiles": {
            "get": {"summary": "List conversion presets", "responses": {"200": response("Profiles", obj)}},
            "post": {"summary": "Save a custom preset", "responses": {"200": response("Profile", obj)}},
        },
        "/api/conversions/add": {"post": {"summary": "Queue files for conversion", "responses": {"200": response("Jobs", obj)}}},
        "/api/conversions/jobs": {"get": {"summary": "List conversion jobs", "responses": {"200": response("Jobs", obj)}}},
        "/api/conversions/run": {"post": {"summary": "Run pending conversion jobs", "responses": {"200": response("Results", obj)}}},
        "/api/conversions/retry": {"post": {"summary": "Retry failed conversion jobs", "responses": {"200": response("Reset", obj)}}},
        "/api/conversions/clear": {"post": {"summary": "Clear finished conversion jobs", "responses": {"200": response("Removed", obj)}}},
        "/api/media/scenes": {"post": {"summary": "Detect scene changes (ffmpeg)", "responses": {"200": response("Scenes", obj)}}},
        "/api/media/smart-compress": {"post": {"summary": "Analyse or remove silence", "responses": {"200": response("Report", obj)}}},
        "/api/media/thumbnail": {"post": {"summary": "Generate a cover image", "responses": {"200": response("Cover", obj)}}},
        "/api/media/delogo": {"post": {"summary": "Cover a watermark area in a new file", "responses": {"200": response("Output", obj)}}},
        "/api/scheduler": {
            "get": {"summary": "Scheduler status", "responses": {"200": response("Status", obj)}},
            "post": {"summary": "Update schedule windows and time zone", "responses": {"200": response("Status", obj)}},
        },
        "/api/scheduler/run": {"post": {"summary": "Run one scheduler cycle now", "responses": {"200": response("Report", obj)}}},
        "/api/devices": {
            "get": {"summary": "List remote download devices", "responses": {"200": response("Devices", obj)}},
            "post": {"summary": "Create a device token (shown once)", "responses": {"200": response("Device token", obj)}},
        },
        "/api/devices/{id}": {"delete": {"summary": "Revoke a device", "parameters": path_param(), "responses": {"200": response("Revoked", obj)}}},
        "/api/workers": {"get": {"summary": "List workers (admin)", "responses": {"200": response("Workers", obj)}}},
        "/api/workers/register": {"post": {"summary": "Register a worker and get its token (admin)", "responses": {"200": response("Worker token", obj)}}},
        "/api/workers/{id}": {"delete": {"summary": "Remove a worker (admin)", "parameters": path_param(), "responses": {"200": response("Removed", obj)}}},
        "/api/workers/jobs": {
            "get": {"summary": "List worker jobs (admin)", "responses": {"200": response("Jobs", obj)}},
            "post": {"summary": "Submit a job for workers (admin)", "responses": {"200": response("Job", obj)}},
        },
        "/api/workers/jobs/{id}/cancel": {"post": {"summary": "Cancel a worker job (admin)", "parameters": path_param(), "responses": {"200": response("Cancelled", obj)}}},
        "/api/workers/claim": {"post": {"summary": "Worker: claim one job (X-Worker-Token)", "responses": {"200": response("Job", obj), "401": response("Bad worker token")}}},
        "/api/workers/heartbeat": {"post": {"summary": "Worker: send status (X-Worker-Token)", "responses": {"200": response("OK", obj)}}},
        "/api/workers/complete": {"post": {"summary": "Worker: report a job result (X-Worker-Token)", "responses": {"200": response("OK", obj)}}},
        "/api/extractors": {"get": {"summary": "List site extractors", "responses": {"200": response("Extractors", obj)}}},
        "/api/extract": {"post": {"summary": "Read media info with the matching extractor", "responses": {"200": response("Media info", obj)}}},
        "/api/oauth": {"get": {"summary": "OAuth status for Google Drive and Dropbox (admin)", "responses": {"200": response("Providers", obj)}}},
        "/api/oauth/{provider}/authorize": {"post": {"summary": "Build an OAuth authorization URL (admin)", "parameters": path_param("provider"), "responses": {"200": response("URL and PKCE data", obj)}}},
        "/api/oauth/{provider}/callback": {"post": {"summary": "Exchange an authorization code (admin)", "parameters": path_param("provider"), "responses": {"200": response("Status", obj)}}},
        "/api/oauth/{provider}/revoke": {"post": {"summary": "Revoke OAuth access (admin)", "parameters": path_param("provider"), "responses": {"200": response("Revoked", obj)}}},
    }
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "MediaVault API",
            "version": __import__("mediavault").__version__,
            "description": (
                "Local MediaVault REST API with multi-user sessions, API tokens, device tokens "
                "and a legacy API key (X-API-Key header). Rate limit: "
                f"{int(rate_limit)} requests per minute per address (0 = off)."
            ),
            "contact": {"name": "MrAmirRezaie", "url": "https://github.com/MrAmirR3zaie"},
        },
        "servers": [{"url": "/"}],
        "components": {
            "securitySchemes": {
                "ApiKeyHeader": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
                "BearerAuth": {"type": "http", "scheme": "bearer"},
                "WorkerToken": {"type": "apiKey", "in": "header", "name": "X-Worker-Token"},
            }
        },
        "security": [{"ApiKeyHeader": []}, {"BearerAuth": []}],
        "paths": paths,
    }


def _result_payload(payload: Dict[str, Any], downloader: Any) -> Tuple[int, Dict[str, Any]]:
    url = str(payload.get("url") or "").strip()
    if not url:
        return 400, {"ok": False, "error": "url is required"}
    media_type = payload.get("media_type") or payload.get("type") or "video"
    kwargs: Dict[str, Any] = {}
    for src, dst in (
        ("format", "fmt"),
        ("fmt", "fmt"),
        ("quality", "quality"),
        ("output_dir", "output_dir"),
        ("metadata", "metadata"),
    ):
        if payload.get(src) not in (None, ""):
            kwargs[dst] = payload[src]
    try:
        result = downloader.download(url, media_type=MediaType(media_type), **kwargs)
    except Exception as exc:
        return 500, {"ok": False, "error": str(exc)}
    if isinstance(result, DownloadResult):
        return 200, result.as_dict()
    return 200, {"ok": bool(result), "raw": str(result)}


def is_safe_remote_url(url: str, *, resolve: bool = False) -> Tuple[bool, str]:
    """Reject non-HTTP links, local names and private/loopback/metadata addresses."""
    text = str(url or "").strip()
    try:
        parsed = urlparse(text)
    except ValueError:
        return False, "Invalid URL."
    if parsed.scheme.lower() not in ("http", "https"):
        return False, "Only http and https links are allowed."
    host = (parsed.hostname or "").lower().strip(".")
    if not host:
        return False, "URL has no host name."
    if host in BLOCKED_HOSTS or host.endswith(".local") or host.endswith(".internal"):
        return False, "Local and metadata host names are blocked for remote downloads."
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not literal.is_global:
            return False, "Private, loopback and link-local addresses are blocked."
        return True, ""
    if resolve:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
        except OSError:
            return False, "Host name could not be resolved."
        for info in infos:
            try:
                address = ipaddress.ip_address(info[4][0])
            except ValueError:
                return False, "Host resolved to an invalid address."
            if not address.is_global:
                return False, "Host resolves to a private or local address."
    return True, ""


def _load_json_field(text: Any, fallback: Any = None) -> Any:
    if isinstance(text, (dict, list)):
        return text
    if not text:
        return fallback
    try:
        return json.loads(str(text))
    except (TypeError, ValueError):
        return fallback


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    downloader: Optional[Any] = None,
    downloader_factory: Optional[Callable[[], Any]] = None,
    queue: Optional[Any] = None,
    config_path: Optional[str] = None,
    api_key: Optional[str] = None,
    rate_limit: int = 0,
    feeds_path: Optional[str] = None,
    sync_path: Optional[str] = None,
    db_path: Optional[str] = None,
    auth: bool = True,
    block_private_urls: bool = True,
    library_dir: Optional[str] = None,
) -> ThreadingHTTPServer:
    """Create (but do not start) the local HTTP + WebSocket server."""
    key_value = api_key if api_key is not None else os.environ.get(API_KEY_ENV) or None
    state: Dict[str, Any] = {
        "downloader": downloader,
        "factory": downloader_factory,
        "queue": queue,
        "hub": ProgressHub(),
        "config_path": config_path,
        "api_key": key_value,
        "rate_limit": int(rate_limit or 0),
        "limiter": RateLimiter(int(rate_limit or 0)),
        "downloads": DownloadRegistry(),
        "feeds_path": feeds_path,
        "feeds": None,
        "sync_path": sync_path,
        "sync": None,
        "db_path": db_path,
        "db": None,
        "auth": None,
        "auth_enabled": bool(auth),
        "block_private_urls": bool(block_private_urls),
        "library": None,
        "library_dir": library_dir,
        "analytics": None,
        "backups": None,
        "conversions": None,
        "scheduler": None,
        "worker_queue": None,
        "extractors": None,
    }

    def get_db(required: bool = False) -> Any:
        if state["db"] is not None:
            return state["db"]
        path = state["db_path"] or os.environ.get("MVD_DB_PATH")
        if not path:
            if not required:
                return None
            from .db import default_db_path

            path = str(default_db_path())
        from .db import open_database

        state["db"] = open_database(path, migrate=True)
        return state["db"]

    def get_auth() -> Any:
        from .auth import AuthManager

        db = get_db(required=True)
        if state["auth"] is None:
            state["auth"] = AuthManager(db)
        return state["auth"]

    def get_config() -> Config:
        return Config(state["config_path"])

    def get_downloader() -> Any:
        if state["downloader"] is None:
            if state["factory"] is not None:
                state["downloader"] = state["factory"]()
            else:
                from .downloader import MVDownloader

                state["downloader"] = MVDownloader(progress_hook=state["hub"].hook_for("download"))
        return state["downloader"]

    def get_queue() -> Any:
        if state["queue"] is None:
            from .queue import DownloadQueue

            db = get_db()
            state["queue"] = DownloadQueue(db=db) if db is not None else DownloadQueue()
        return state["queue"]

    def get_feeds() -> Any:
        from .rss import FeedStore, default_feeds_path

        if state["feeds"] is None:
            state["feeds"] = FeedStore(state["feeds_path"] or default_feeds_path())
        return state["feeds"]

    def get_sync() -> Any:
        from .sync import SyncManager, default_sync_path

        if state["sync"] is None:
            path = state["sync_path"] or default_sync_path()
            state["sync"] = SyncManager(path, Path(path).with_name("sync_history.jsonl"))
        return state["sync"]

    def get_library() -> Any:
        from .library import MediaLibrary

        db = get_db(required=True)
        if state["library"] is None:
            folder = state["library_dir"]
            if not folder:
                try:
                    folder = get_config().get("output_dir")
                except Exception:
                    folder = "."
            state["library"] = MediaLibrary(db, folder or ".")
        return state["library"]

    def get_analytics() -> Any:
        from .analytics import Analytics

        db = get_db(required=True)
        if state["analytics"] is None:
            try:
                folder = get_config().get("output_dir")
            except Exception:
                folder = "."
            state["analytics"] = Analytics(db, folder)
        return state["analytics"]

    def get_backups() -> Any:
        from .backup import BackupManager

        db = get_db(required=True)
        if state["backups"] is None:
            try:
                retention = int(get_config().get("backup_retention") or 7)
            except Exception:
                retention = 7
            state["backups"] = BackupManager(db, config_path=state["config_path"], retention=retention)
        return state["backups"]

    def get_conversions() -> Any:
        from .mediapro import ConversionQueue

        db = get_db(required=True)
        if state["conversions"] is None:
            state["conversions"] = ConversionQueue(db)
        return state["conversions"]

    def get_worker_queue() -> Any:
        from .workers import WorkerQueue

        db = get_db(required=True)
        if state["worker_queue"] is None:
            state["worker_queue"] = WorkerQueue(db)
        return state["worker_queue"]

    def get_extractors() -> Any:
        from .extractors import ExtractorRegistry

        if state["extractors"] is None:
            state["extractors"] = ExtractorRegistry()
        return state["extractors"]

    def make_scheduler() -> Any:
        from .scheduler import DownloadScheduler

        config = get_config()
        scheduler = DownloadScheduler(
            get_queue(),
            lambda: get_downloader(),
            windows=config.get("schedule_windows") or [],
            tz_name=config.get("schedule_timezone") or None,
            concurrency=int(config.get("queue_concurrency") or 1),
            enabled=bool(config.get("schedule_enabled", False)),
            db=get_db(),
        )
        state["scheduler"] = scheduler
        return scheduler

    def scheduler_status() -> Dict[str, Any]:
        config = get_config()
        scheduler = state.get("scheduler")
        if scheduler is None:
            from .scheduler import describe_windows, is_within, next_start, parse_windows

            try:
                windows = parse_windows(config.get("schedule_windows") or [])
                tz_name = config.get("schedule_timezone") or None
                active = is_within(windows, tz_name=tz_name) if windows else True
                upcoming = next_start(windows, tz_name=tz_name) if windows else None
                description = describe_windows(windows)
            except ValueError:
                windows, active, upcoming, description = [], True, None, "invalid schedule"
            return {
                "ok": True,
                "enabled": bool(config.get("schedule_enabled", False)),
                "running": False,
                "active": active,
                "windows": windows,
                "timezone": tz_name,
                "next_start": upcoming.strftime("%Y-%m-%d %H:%M:%S") if upcoming else None,
                "description": description,
                "concurrency": int(config.get("queue_concurrency") or 1),
            }
        status = scheduler.status()
        status.update({"ok": True, "concurrency": scheduler.concurrency})
        return status

    # ------------------------------------------------------------------ devices
    def create_device(db: Any, name: str, actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        label = str(name or "").strip() or "device"
        token = "mvdv_" + secrets.token_urlsafe(24)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        cur = db.execute(
            "INSERT INTO devices(name, token_hash, created_at, active) VALUES (?, ?, ?, 1)",
            (label, hashlib.sha256(token.encode()).hexdigest(), stamp),
        )
        if state.get("auth"):
            state["auth"].audit("device.create", actor, label)
        return {"ok": True, "id": int(cur.lastrowid), "name": label, "token": token, "created_at": stamp}

    def list_devices(db: Any) -> List[Dict[str, Any]]:
        rows = db.query("SELECT id, name, created_at, last_seen, active FROM devices ORDER BY id")
        for row in rows:
            row["active"] = bool(row["active"])
        return rows

    def resolve_device(db: Any, token: str) -> Optional[Dict[str, Any]]:
        if not token or not token.startswith("mvdv_"):
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        row = db.query_one("SELECT * FROM devices WHERE token_hash = ? AND active = 1", (digest,))
        if row is None:
            return None
        try:
            db.execute(
                "UPDATE devices SET last_seen = ? WHERE id = ?",
                (time.strftime("%Y-%m-%d %H:%M:%S"), row["id"]),
            )
        except Exception:
            pass
        return {
            "id": None,
            "username": f"device:{row['name']}",
            "role": "device",
            "active": True,
            "permissions": list(DEVICE_PERMISSIONS),
            "auth_via": "device",
            "device_id": row["id"],
        }

    class Handler(BaseHTTPRequestHandler):
        server_version = "MediaVault/3.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        # ------------------------------------------------------------ helpers
        def _client_ip(self) -> str:
            return str(self.client_address[0]) if self.client_address else "unknown"

        def _rate_ok(self, key: Optional[str] = None) -> bool:
            allowed, retry_after = state["limiter"].allow(key or self._client_ip())
            if allowed:
                return True
            body = json.dumps(
                {"ok": False, "error": "Too many requests. Try again later.", "code": "rate_limited"},
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(429)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Retry-After", str(retry_after))
            self.end_headers()
            self.wfile.write(body)
            return False

        def _send(self, status: int, body: bytes, content_type: str, extra: Optional[Dict[str, str]] = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: Any) -> None:
            body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def _error(self, status: int, message: str, code: str) -> None:
            self._json(status, {"ok": False, "error": message, "code": code})

        def _read_json(self) -> Optional[Dict[str, Any]]:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._error(400, "Invalid Content-Length", "bad_request")
                return None
            if length > MAX_BODY_BYTES:
                self._error(413, "Request body is too large.", "payload_too_large")
                return None
            try:
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8") or "{}")
                if not isinstance(payload, dict):
                    raise ValueError("JSON body must be an object")
                return payload
            except (ValueError, UnicodeDecodeError) as exc:
                self._error(400, f"Bad JSON: {exc}", "bad_json")
                return None

        @staticmethod
        def _paging(parsed: Any, default_limit: int = 50, max_limit: int = 500) -> Tuple[int, int]:
            query = parse_qs(parsed.query)
            try:
                limit = int((query.get("limit") or [str(default_limit)])[0])
            except ValueError:
                limit = default_limit
            try:
                offset = int((query.get("offset") or ["0"])[0])
            except ValueError:
                offset = 0
            limit = max(1, min(max_limit, limit))
            offset = max(0, offset)
            return limit, offset

        def _provided_token(self) -> str:
            header = self.headers.get("Authorization") or ""
            if header.lower().startswith("bearer "):
                return header[7:].strip()
            api_key = (self.headers.get("X-API-Key") or "").strip()
            if api_key:
                return api_key
            query_token = getattr(self, "_query_token", "")
            return str(query_token or "")

        def _auth_required(self) -> bool:
            if state.get("api_key"):
                return True
            if not state.get("auth_enabled"):
                return False
            if not state.get("db_path") and not os.environ.get("MVD_DB_PATH"):
                return False
            db = get_db()
            if db is None:
                return False
            try:
                return get_auth().user_count() > 0
            except Exception:
                return False

        def _authenticate(self) -> Optional[Dict[str, Any]]:
            provided = self._provided_token()
            expected = state.get("api_key")
            if expected and provided and hmac.compare_digest(str(provided), str(expected)):
                return {
                    "id": None, "username": "api-key", "role": "admin", "active": True,
                    "permissions": ["*"], "auth_via": "api_key",
                }
            if not state.get("auth_enabled"):
                if expected:
                    return None
                return {
                    "id": None, "username": "local", "role": "admin", "active": True,
                    "permissions": ["*"], "auth_via": "local",
                }
            db = get_db()
            auth = state.get("auth")
            if db is not None and auth is None:
                try:
                    auth = get_auth()
                except Exception:
                    auth = None
            if db is not None and auth is not None:
                if provided:
                    user = auth.authenticate_request({"Authorization": f"Bearer {provided}"})
                    if user:
                        return user
                    device = resolve_device(db, provided)
                    if device:
                        return device
                if auth.user_count() > 0:
                    return None
            if expected and not provided:
                return None
            if db is not None and auth is not None and auth.user_count() > 0:
                return None
            return {
                "id": None, "username": "local", "role": "admin", "active": True,
                "permissions": ["*"], "auth_via": "local",
            }

        def _require(self, permission: str) -> Optional[Dict[str, Any]]:
            user = self._authenticate()
            if user is None:
                body = json.dumps(
                    {"ok": False, "error": "Authentication required.", "code": "unauthorized"},
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(401)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("WWW-Authenticate", "Bearer")
                self.end_headers()
                self.wfile.write(body)
                return None
            from .auth import AuthManager

            if not AuthManager.can(user, permission):
                self._error(403, "You do not have permission for this action.", "forbidden")
                return None
            return user

        def _check_remote_url(self, user: Dict[str, Any], url: str) -> bool:
            if not url:
                return True
            via = user.get("auth_via")
            if not state.get("block_private_urls"):
                return True
            if via == "device":
                ok, message = is_safe_remote_url(url, resolve=True)
            elif via == "local" and self._client_ip() in ("127.0.0.1", "::1"):
                return True
            else:
                # Resolve only when the server is reachable from outside this computer.
                external = state.get("bind") if "bind" in state else None
                ok, message = is_safe_remote_url(url, resolve=bool(external))
            if not ok:
                self._error(400, message, "blocked_url")
                return False
            return True

        def _run(self, func: Callable[[], None]) -> None:
            from .auth import AuthError
            from .exceptions import MVDError

            try:
                func()
            except AuthError as exc:
                self._error(exc.status, str(exc), exc.code)
            except MVDError as exc:
                message = str(exc)
                status = 404 if "not found" in message.lower() else 400
                self._error(status, message, "bad_request")
            except BrokenPipeError:
                pass
            except Exception as exc:  # keep the server alive on unexpected errors
                try:
                    self._error(500, str(exc), "server_error")
                except Exception:
                    pass

        # ------------------------------------------------------------------ GET
        def do_GET(self) -> None:  # noqa: N802
            self._run(self._handle_get)

        def _handle_get(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            self._query_token = (query.get("token") or [""])[0]
            if path in ("/", "/index.html", "/dashboard"):
                from .webui import dashboard_html

                self._send(200, dashboard_html().encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/ws":
                self._websocket()
                return
            if path == "/openapi.json":
                self._json(200, openapi_schema(state["rate_limit"]))
                return
            if not self._rate_ok():
                return
            if path == "/api/health":
                from . import __version__

                self._json(
                    200,
                    {
                        "ok": True,
                        "service": "mediavault",
                        "version": __version__,
                        "auth_required": self._auth_required(),
                        "rate_limit": state["rate_limit"],
                    },
                )
                return
            if path == "/api/auth/status":
                db = get_db()
                count = 0
                allow_registration = False
                if db is not None:
                    try:
                        count = int(db.scalar("SELECT COUNT(*) FROM users", default=0))
                        allow_registration = bool(db.get_setting("allow_registration", False))
                    except Exception:
                        count = 0
                self._json(
                    200,
                    {
                        "ok": True,
                        "auth_required": self._auth_required(),
                        "initialized": count > 0,
                        "user_count": count,
                        "allow_registration": allow_registration,
                        "legacy_api_key": bool(state.get("api_key")),
                        "database": bool(state.get("db") is not None or state.get("db_path")),
                    },
                )
                return

            parts = path.strip("/").split("/")

            # --- public static/media routes with token in the query
            if path.startswith("/api/library/") and len(parts) == 4 and parts[3] in ("thumbnail", "file"):
                user = self._require("read")
                if user is None:
                    return
                self._library_content(parts[2], parts[3])
                return

            user = self._require("read")
            if user is None:
                return

            if path == "/api/auth/me":
                self._json(200, {"ok": True, "user": user})
                return
            if path == "/api/history":
                limit, offset = self._paging(parsed, default_limit=20)
                db = get_db()
                if db is not None:
                    total = int(db.scalar("SELECT COUNT(*) FROM download_history", default=0))
                    rows = db.query(
                        "SELECT * FROM download_history ORDER BY id DESC LIMIT ? OFFSET ?",
                        (limit, offset),
                    )
                    entries = []
                    for row in rows:
                        entry = dict(row)
                        entry["ok"] = bool(entry.get("ok"))
                        entries.append(entry)
                else:
                    dl = get_downloader()
                    all_entries = dl.history() if hasattr(dl, "history") else []
                    total = len(all_entries)
                    entries = all_entries[offset : offset + limit]
                self._json(200, {"ok": True, "items": entries, "total": total, "limit": limit, "offset": offset})
                return
            if path == "/api/config":
                config = get_config()
                from .config import redact_config

                self._json(200, redact_config(config.as_dict(), keep_secrets=False))
                return
            if path == "/api/queue":
                limit, offset = self._paging(parsed, default_limit=100)
                items = get_queue().items()
                self._json(200, {"ok": True, "items": items[offset : offset + limit], "total": len(items), "limit": limit, "offset": offset})
                return
            if path == "/api/progress":
                self._json(200, {"ok": True, "files": state["hub"].snapshot()})
                return
            if path == "/api/downloads":
                self._json(200, {"ok": True, "items": state["downloads"].list()})
                return
            if path.startswith("/api/downloads/") and len(parts) == 3:
                job = state["downloads"].get(parts[2])
                if job is None:
                    self._error(404, "Download not found", "not_found")
                    return
                self._json(200, {"ok": True, "item": job})
                return
            if path == "/api/files":
                self._files_list(parsed)
                return
            if path == "/api/rss":
                self._json(200, {"ok": True, "items": get_feeds().list()})
                return
            if path == "/api/sync":
                limit, offset = self._paging(parsed, default_limit=50)
                manager = get_sync()
                jobs = manager.list()
                self._json(
                    200,
                    {"ok": True, "items": jobs[offset : offset + limit], "total": len(jobs), "history": manager.history(limit=limit)},
                )
                return
            if path == "/api/library":
                self._library_list(parsed)
                return
            if path.startswith("/api/library/") and len(parts) == 3:
                item = get_library().get(int(parts[2])) if parts[2].isdigit() else None
                if item is None:
                    self._error(404, "Library item not found", "not_found")
                    return
                self._json(200, get_library().details(int(parts[2])))
                return
            if path == "/api/analytics/summary":
                self._json(200, get_analytics().summary())
                return
            if path.startswith("/api/analytics/"):
                self._analytics_get(path, query)
                return
            if path == "/api/backups":
                actor = self._require("backup")
                if actor is None:
                    return
                self._json(200, {"ok": True, "items": get_backups().list(limit=100)})
                return
            if path == "/api/conversions/profiles":
                self._json(200, {"ok": True, "items": get_conversions().list_profiles()})
                return
            if path == "/api/conversions/jobs":
                limit, _offset = self._paging(parsed, default_limit=200)
                self._json(200, {"ok": True, "items": get_conversions().items(limit=limit)})
                return
            if path == "/api/scheduler":
                self._json(200, scheduler_status())
                return
            if path == "/api/devices":
                if self._require("devices") is None:
                    return
                self._json(200, {"ok": True, "items": list_devices(get_db(required=True))})
                return
            if path in ("/api/users", "/api/audit"):
                if self._require("users" if path == "/api/users" else "read") is None:
                    return
                db = get_db(required=True)
                if path == "/api/users":
                    if self._require("users") is None:
                        return
                    self._json(200, {"ok": True, "items": get_auth().list_users()})
                else:
                    if not (user.get("role") == "admin" or user.get("auth_via") in ("api_key", "local")):
                        self._error(403, "Admin access is needed for the audit log.", "forbidden")
                        return
                    limit, _offset = self._paging(parsed, default_limit=100)
                    self._json(200, {"ok": True, "items": get_auth().audit_entries(limit)})
                return
            if path == "/api/tokens":
                db = get_db(required=True)
                is_admin = user.get("role") == "admin" or user.get("auth_via") in ("api_key", "local")
                tokens = get_auth().list_tokens(None if is_admin else user.get("id"))
                self._json(200, {"ok": True, "items": tokens})
                return
            if path == "/api/workers":
                if self._require("workers") is None:
                    return
                from .workers import list_workers

                self._json(200, {"ok": True, "items": list_workers(get_db(required=True))})
                return
            if path == "/api/workers/jobs":
                if self._require("workers") is None:
                    return
                limit, _offset = self._paging(parsed, default_limit=200)
                q = get_worker_queue()
                self._json(200, {"ok": True, "items": q.list(limit=limit), "stats": q.stats()})
                return
            if path == "/api/extractors":
                self._json(200, {"ok": True, "items": get_extractors().describe()})
                return
            if path == "/api/oauth":
                if user.get("role") != "admin" and user.get("auth_via") not in ("api_key", "local"):
                    self._error(403, "Admin access is needed for OAuth.", "forbidden")
                    return
                from .oauth import OAuthManager, PROVIDERS

                db = get_db(required=True)
                self._json(200, {"ok": True, "items": [OAuthManager(db, name).status() for name in PROVIDERS]})
                return
            if path.startswith("/api/oauth/") and len(parts) == 4 and parts[3] == "status":
                from .oauth import OAuthManager

                self._json(200, {"ok": True, **OAuthManager(get_db(required=True), parts[2]).status()})
                return
            self._error(404, "not found", "not_found")

        def _analytics_get(self, path: str, query: Dict[str, List[str]]) -> None:
            analytics = get_analytics()
            name = path.rsplit("/", 1)[-1]
            try:
                days = int((query.get("days") or ["30"])[0])
                weeks = int((query.get("weeks") or ["12"])[0])
                months = int((query.get("months") or ["12"])[0])
                limit = int((query.get("limit") or ["10"])[0])
            except ValueError:
                days, weeks, months, limit = 30, 12, 12, 10
            if name == "daily":
                self._json(200, analytics.daily(days))
                return
            if name == "weekly":
                self._json(200, analytics.weekly(weeks))
                return
            if name == "monthly":
                self._json(200, analytics.monthly(months))
                return
            if name == "errors":
                self._json(200, analytics.errors(limit))
                return
            if name == "conversions":
                self._json(200, analytics.conversions(days))
                return
            if name == "export":
                fmt = str((query.get("format") or ["json"])[0]).lower()
                report = str((query.get("report") or ["daily"])[0]).lower()
                days = max(1, min(366, days))
                try:
                    data = analytics.export(report, fmt, days=days, weeks=weeks, months=months, limit=limit)
                except ValueError as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                body = data["content"].encode("utf-8")
                content_type = "text/csv; charset=utf-8" if fmt == "csv" else "application/json; charset=utf-8"
                extra = {"Content-Disposition": f'attachment; filename="mediavault-{report}.{fmt}"'}
                cache = self._query_token
                self._query_token = cache
                self._send(200, body, content_type, extra)
                return
            self._error(404, "not found", "not_found")

        def _library_list(self, parsed: Any) -> None:
            query = parse_qs(parsed.query)
            limit, offset = self._paging(parsed, default_limit=100, max_limit=500)
            library = get_library()
            try:
                result = library.items(
                    query=(query.get("query") or [""])[0] or None,
                    fmt=(query.get("fmt") or [""])[0] or None,
                    source=(query.get("source") or [""])[0] or None,
                    status=(query.get("status") or [""])[0] or None,
                    min_size=int(query["min_size"][0]) if query.get("min_size") else None,
                    max_size=int(query["max_size"][0]) if query.get("max_size") else None,
                    min_duration=float(query["min_duration"][0]) if query.get("min_duration") else None,
                    max_duration=float(query["max_duration"][0]) if query.get("max_duration") else None,
                    date_from=(query.get("date_from") or [""])[0] or None,
                    date_to=(query.get("date_to") or [""])[0] or None,
                    sort=(query.get("sort") or ["added"])[0],
                    order=(query.get("order") or ["desc"])[0],
                    limit=limit,
                    offset=offset,
                )
            except ValueError as exc:
                self._error(400, f"Bad filter: {exc}", "bad_request")
                return
            result["stats"] = library.stats()
            result["facets"] = library.facets()
            self._json(200, result)

        def _library_content(self, item_id: str, kind: str) -> None:
            if not item_id.isdigit():
                self._error(400, "Bad item id", "bad_request")
                return
            item = get_library().get(int(item_id))
            if item is None:
                self._error(404, "Library item not found", "not_found")
                return
            if kind == "thumbnail":
                thumb = Path(str(item.get("thumbnail") or ""))
                if not thumb.is_file():
                    try:
                        generated = get_library().generate_thumbnail(int(item_id))
                    except Exception:
                        generated = None
                    thumb = Path(generated) if generated else thumb
                if not thumb.is_file():
                    self._error(404, "No cover image", "not_found")
                    return
                content_type = mimetypes.guess_type(thumb.name)[0] or "image/jpeg"
                self._send(200, thumb.read_bytes(), content_type)
                return
            path = Path(str(item["path"]))
            if not path.is_file():
                self._error(404, "File is missing on disk", "not_found")
                return
            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            extra = {"Content-Disposition": f"inline; filename*=UTF-8''{quote(path.name)}"}
            self._send(200, path.read_bytes(), content_type, extra)

        def _files_list(self, parsed: Any) -> None:
            dl = get_downloader()
            base = Path(getattr(dl, "output_dir", ".")).expanduser().resolve()
            query = parse_qs(parsed.query)
            requested = (query.get("path") or [""])[0]
            target = (base / requested).resolve() if requested else base
            if target != base and base not in target.parents:
                self._error(403, "Path is outside the output folder.", "forbidden")
                return
            if target.is_file():
                stat = target.stat()
                self._json(200, {"ok": True, "path": str(target), "size": stat.st_size, "modified": int(stat.st_mtime)})
                return
            if not target.is_dir():
                self._error(404, "File not found", "not_found")
                return
            rows: List[Dict[str, Any]] = []
            try:
                for entry in sorted(target.iterdir()):
                    if entry.is_file():
                        stat = entry.stat()
                        rows.append({"name": entry.name, "size": stat.st_size, "modified": int(stat.st_mtime)})
                        if len(rows) >= 500:
                            break
            except OSError as exc:
                self._error(500, str(exc), "server_error")
                return
            self._json(200, {"ok": True, "path": str(target), "items": rows, "total": len(rows)})

        # ----------------------------------------------------------------- POST
        def do_POST(self) -> None:  # noqa: N802
            self._run(self._handle_post)

        def do_PATCH(self) -> None:  # noqa: N802
            self._run(self._handle_patch)

        def do_DELETE(self) -> None:  # noqa: N802
            self._run(self._handle_delete)

        def _handle_post(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if not self._rate_ok():
                return
            payload = self._read_json()
            if payload is None:
                return
            parts = path.strip("/").split("/")

            # ---- public auth endpoints
            if path == "/api/auth/login":
                from .auth import AuthError

                limit = getattr(state["limiter"], "limit", 0)
                if limit <= 0 and not state["limiter"].allow("login:" + self._client_ip()):
                    self._error(429, "Too many login attempts. Try again later.", "rate_limited")
                    return
                db = get_db()
                if db is None:
                    self._error(400, "User accounts need the database. Start the server with --db PATH.", "bad_request")
                    return
                try:
                    result = get_auth().login(
                        str(payload.get("username") or ""),
                        str(payload.get("password") or ""),
                        ip=self._client_ip(),
                        user_agent=self.headers.get("User-Agent"),
                    )
                except AuthError as exc:
                    self._error(exc.status, str(exc), exc.code)
                    return
                self._json(200, {"ok": True, **result})
                return
            if path == "/api/auth/register":
                db = get_db()
                if db is None or not bool(db.get_setting("allow_registration", False)):
                    self._error(403, "Registration is disabled. Ask an administrator to create an account.", "forbidden")
                    return
                try:
                    created = get_auth().create_user(
                        str(payload.get("username") or ""), str(payload.get("password") or ""), "user"
                    )
                except Exception as exc:
                    status = getattr(exc, "status", 400)
                    self._error(status, str(exc), getattr(exc, "code", "bad_request"))
                    return
                self._json(200, {"ok": True, "user": created})
                return

            # ---- worker endpoints use their own token
            if path in ("/api/workers/claim", "/api/workers/heartbeat", "/api/workers/complete"):
                from .workers import WorkerError, authenticate_worker

                db = get_db(required=True)
                token = (self.headers.get("X-Worker-Token") or "").strip()
                worker = authenticate_worker(db, token)
                if worker is None:
                    self._error(401, "Bad worker token.", "unauthorized")
                    return
                db.execute("UPDATE workers SET last_seen = ? WHERE id = ?", (time.time(), worker["id"]))
                queue_obj = get_worker_queue()
                if path == "/api/workers/heartbeat":
                    status = str(payload.get("status") or "idle")[:32]
                    db.execute("UPDATE workers SET status = ? WHERE id = ?", (status, worker["id"]))
                    self._json(200, {"ok": True, "worker": worker["id"]})
                    return
                if path == "/api/workers/claim":
                    job = queue_obj.claim(worker["id"])
                    self._json(200, {"ok": True, "job": job})
                    return
                try:
                    updated = queue_obj.complete(
                        worker["id"], str(payload.get("job_id") or ""), bool(payload.get("ok")),
                        payload.get("result"), payload.get("error"),
                    )
                except WorkerError as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, {"ok": True, "job": updated})
                return

            user = self._require("read")
            if user is None:
                return

            if path == "/api/auth/logout":
                token = self._provided_token()
                removed = get_auth().logout(token) if token and state.get("db") is not None else False
                self._json(200, {"ok": True, "removed": removed})
                return
            if path == "/api/auth/password":
                if user.get("id") is None:
                    self._error(400, "This login method has no password.", "bad_request")
                    return
                get_auth().change_password(
                    str(user["username"]), str(payload.get("old_password") or ""),
                    str(payload.get("new_password") or ""), actor=user, ip=self._client_ip(),
                )
                self._json(200, {"ok": True})
                return

            if path == "/api/download":
                url = str(payload.get("url") or "").strip()
                if not self._check_remote_url(user, url):
                    return
                if self._require("download") is None:
                    return
                dl = get_downloader()
                if hasattr(dl, "progress_hook"):
                    try:
                        dl.progress_hook = state["hub"].hook_for(url or "download")
                    except Exception:
                        pass
                if payload.get("async"):
                    if not url:
                        self._error(400, "url is required", "bad_request")
                        return
                    job = state["downloads"].create(url, payload)
                    job_id = job["id"]

                    def worker() -> None:
                        try:
                            status_code, response = _result_payload(payload, dl)
                            ok = bool(response.get("ok")) and status_code == 200
                            state["downloads"].finish(job_id, "completed" if ok else "failed", response)
                        except Exception as exc:
                            state["downloads"].finish(job_id, "failed", {"ok": False, "error": str(exc)})

                    threading.Thread(target=worker, daemon=True, name="mediavault-api-job").start()
                    self._json(202, {"ok": True, "id": job_id, "status": "running"})
                    return
                status, response = _result_payload(payload, dl)
                self._json(status, response)
                return
            if path in ("/api/download/pause", "/api/download/resume", "/api/download/cancel"):
                if self._require("download") is None:
                    return
                dl = get_downloader()
                action = path.rsplit("/", 1)[-1]
                if action == "pause" and hasattr(dl, "pause"):
                    dl.pause()
                elif action == "resume" and hasattr(dl, "resume"):
                    dl.resume()
                elif action == "cancel" and hasattr(dl, "cancel"):
                    dl.cancel()
                self._json(200, {"ok": True, "action": action, "paused": bool(getattr(dl, "is_paused", lambda: False)())})
                return
            if path.startswith("/api/downloads/") and path.endswith("/cancel"):
                job_id = parts[2] if len(parts) == 4 else ""
                job = state["downloads"].get(job_id)
                if job is None:
                    self._error(404, "Download not found", "not_found")
                    return
                dl = get_downloader()
                if hasattr(dl, "cancel"):
                    dl.cancel()
                state["downloads"].finish(job_id, "cancelled", {"ok": False, "error": "cancelled"})
                self._json(200, {"ok": True, "id": job_id, "status": "cancelled"})
                return
            if path == "/api/config":
                if self._require("settings") is None:
                    return
                config = get_config()
                updates: Dict[str, Any] = {}
                for key, value in payload.items():
                    if key not in DEFAULTS:
                        self._error(400, f"Unknown setting: {key}", "bad_request")
                        return
                    if key in SENSITIVE_KEYS and value == REDACTED:
                        continue
                    updates[key] = value
                config.update(updates)
                db = get_db()
                if db is not None:
                    for key in (
                        "schedule_enabled", "schedule_windows", "schedule_timezone",
                        "queue_concurrency", "queue_window", "queue_max_attempts",
                    ):
                        if key in updates:
                            db.set_setting(key, updates[key])
                    if state.get("scheduler") is not None and any(
                        key in updates for key in (
                            "schedule_enabled", "schedule_windows", "schedule_timezone", "queue_concurrency"
                        )
                    ):
                        state["scheduler"] = None
                self._json(200, {"ok": True, "config": config.as_dict()})
                return
            if path == "/api/queue/add":
                if self._require("queue") is None:
                    return
                urls = payload.get("urls") or []
                if isinstance(urls, str):
                    urls = [line.strip() for line in urls.splitlines() if line.strip()]
                if not urls:
                    single = str(payload.get("url") or "").strip()
                    urls = [single] if single else []
                if not urls:
                    self._error(400, "urls are required", "bad_request")
                    return
                for url in urls:
                    if not self._check_remote_url(user, str(url)):
                        return
                queue = get_queue()
                media_type = payload.get("media_type") or payload.get("type") or "video"
                kwargs: Dict[str, Any] = {}
                for src, dst in (
                    ("format", "fmt"), ("quality", "quality"), ("output_dir", "output_dir"),
                    ("speed_limit", "rate_limit"), ("rate_limit", "rate_limit"),
                ):
                    if payload.get(src) not in (None, ""):
                        kwargs[dst] = payload[src]
                try:
                    added = [
                        queue.add(
                            url,
                            media_type=media_type,
                            priority=int(payload.get("priority") or 0),
                            scheduled_for=payload.get("scheduled_for") or None,
                            **kwargs,
                        )
                        for url in urls
                    ]
                except ValueError as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, {"ok": True, "items": added})
                return
            if path == "/api/queue/run":
                if self._require("queue") is None:
                    return
                queue = get_queue()
                dl = get_downloader()
                limit = payload.get("limit")
                try:
                    max_attempts = int(payload.get("max_attempts") or 0) or None
                    concurrency = int(payload.get("concurrency") or payload.get("jobs") or 0)
                    if concurrency > 1 and state.get("factory") is not None:
                        results = queue.run_parallel(
                            state["factory"],
                            limit=int(limit) if limit is not None else None,
                            concurrency=concurrency,
                            retry_failed=bool(payload.get("retry_failed")),
                            max_attempts=max_attempts,
                        )
                    else:
                        results = queue.run(
                            dl,
                            limit=int(limit) if limit is not None else None,
                            retry_failed=bool(payload.get("retry_failed")),
                            max_attempts=max_attempts,
                        )
                except Exception as exc:
                    self._error(500, str(exc), "server_error")
                    return
                self._json(200, {"ok": True, "results": [r.as_dict() for r in results]})
                return
            if path == "/api/queue/clear":
                if self._require("queue") is None:
                    return
                removed = get_queue().clear(include_pending=bool(payload.get("all")))
                self._json(200, {"ok": True, "removed": removed})
                return
            if path == "/api/queue/retry":
                if self._require("queue") is None:
                    return
                count = get_queue().retry_failed()
                self._json(200, {"ok": True, "reset": count})
                return
            if path == "/api/rss/add":
                if self._require("queue") is None:
                    return
                url = str(payload.get("url") or "").strip()
                if not url:
                    self._error(400, "url is required", "bad_request")
                    return
                try:
                    item = get_feeds().add(
                        url, output_dir=payload.get("output_dir"),
                        media_type=str(payload.get("media_type") or "audio"),
                        interval_minutes=int(payload.get("interval_minutes") or 60),
                    )
                except ValueError as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, {"ok": True, "item": item})
                return
            if path == "/api/rss/check":
                if self._require("queue") is None:
                    return
                from .rss import FeedManager

                manager = FeedManager(get_feeds())
                try:
                    reports = manager.check(
                        payload.get("feed_id") or None,
                        download=bool(payload.get("download")),
                        limit=payload.get("limit"),
                    )
                except Exception as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, {"ok": True, "reports": reports})
                return
            if path == "/api/sync/add":
                if self._require("queue") is None:
                    return
                url = str(payload.get("url") or "").strip()
                if not url:
                    self._error(400, "url is required", "bad_request")
                    return
                try:
                    job = get_sync().add(
                        url, kind=str(payload.get("kind") or "playlist"),
                        output_dir=str(payload.get("output_dir") or "."),
                        media_type=str(payload.get("media_type") or "music"),
                        fmt=payload.get("format") or payload.get("fmt"), quality=payload.get("quality"),
                        interval_minutes=int(payload.get("interval_minutes") or 60),
                    )
                except ValueError as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, {"ok": True, "item": job})
                return
            if path == "/api/sync/run":
                if self._require("queue") is None:
                    return
                manager = get_sync()
                dl = get_downloader()
                job_id = payload.get("job_id")
                try:
                    if job_id:
                        reports = [manager.sync(str(job_id), dl, download=bool(payload.get("download", True)))]
                    else:
                        reports = manager.sync_due(dl, download=bool(payload.get("download", True)))
                except Exception as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, {"ok": True, "reports": reports})
                return

            # --------------------------------------------------- Phase 2 groups
            if path == "/api/library/scan":
                if self._require("library_write") is None:
                    return
                try:
                    report = get_library().scan(
                        payload.get("directory") or None,
                        recursive=bool(payload.get("recursive", True)),
                        thumbnails=bool(payload.get("thumbnails", False)),
                    )
                except MVDErrorProxy as exc:  # pragma: no cover
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, report)
                return
            if path == "/api/library/refresh":
                if self._require("library_write") is None:
                    return
                changed = get_library().refresh()
                self._json(200, {"ok": True, "changed": changed})
                return
            if path.startswith("/api/library/") and len(parts) == 4:
                if self._require("library_write") is None:
                    return
                if not parts[2].isdigit():
                    self._error(400, "Bad item id", "bad_request")
                    return
                item_id = int(parts[2])
                library = get_library()
                if parts[3] == "rename":
                    result = library.rename(item_id, str(payload.get("name") or ""))
                    self._json(200, result)
                    return
                if parts[3] == "thumbnail":
                    path_out = library.generate_thumbnail(
                        item_id,
                        position=payload.get("position"),
                        width=int(payload.get("width") or 320),
                        fmt=str(payload.get("format") or "jpg"),
                    )
                    self._json(200, {"ok": True, "thumbnail": path_out})
                    return
                if parts[3] == "cover":
                    cover = payload.get("path")
                    if not cover:
                        self._error(400, "path is required", "bad_request")
                        return
                    self._json(200, {"ok": True, "thumbnail": library.set_thumbnail(item_id, str(cover))})
                    return

            if path == "/api/backups":
                if self._require("backup") is None:
                    return
                result = get_backups().create(kind=str(payload.get("kind") or "manual"))
                self._json(200 if result.get("ok") else 500, result)
                return
            if path == "/api/backups/verify":
                if self._require("backup") is None:
                    return
                result = get_backups().verify(str(payload.get("path") or ""))
                self._json(200, result)
                return
            if path == "/api/backups/restore":
                if self._require("backup") is None:
                    return
                get_backups().restore(str(payload.get("path") or ""), restore_config=bool(payload.get("config", True)))
                self._json(200, {"ok": True, "restored": True})
                return
            if path == "/api/backups/prune":
                if self._require("backup") is None:
                    return
                removed = get_backups().prune()
                self._json(200, {"ok": True, "removed": removed})
                return

            if path == "/api/conversions/profiles":
                if self._require("library_write") is None:
                    return
                name = str(payload.get("name") or "").strip()
                definition = payload.get("definition") or {}
                if not name or not isinstance(definition, dict) or not definition.get("ext"):
                    self._error(400, "name and definition (with ext) are required", "bad_request")
                    return
                self._json(200, {"ok": True, "item": get_conversions().save_profile(name, definition)})
                return
            if path == "/api/conversions/add":
                if self._require("library_write") is None:
                    return
                sources = payload.get("sources") or payload.get("files") or []
                if isinstance(sources, str):
                    sources = [line.strip() for line in sources.splitlines() if line.strip()]
                if not sources:
                    self._error(400, "sources are required", "bad_request")
                    return
                try:
                    items_added = get_conversions().add(
                        sources, str(payload.get("preset") or "mp4_h264"),
                        output_dir=payload.get("output_dir"),
                        priority=int(payload.get("priority") or 0),
                        owner_id=user.get("id"),
                    )
                except MVDErrorProxy as exc:  # pragma: no cover
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, {"ok": True, "items": items_added})
                return
            if path == "/api/conversions/run":
                if self._require("library_write") is None:
                    return
                try:
                    results = get_conversions().run(
                        workers=int(payload.get("workers") or 1),
                        limit=int(payload["limit"]) if payload.get("limit") is not None else None,
                    )
                except Exception as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, {"ok": True, "results": results})
                return
            if path == "/api/conversions/retry":
                if self._require("library_write") is None:
                    return
                self._json(200, {"ok": True, "reset": get_conversions().retry_failed()})
                return
            if path == "/api/conversions/clear":
                if self._require("library_write") is None:
                    return
                self._json(200, {"ok": True, "removed": get_conversions().clear(bool(payload.get("all")))})
                return

            if path == "/api/scheduler":
                if self._require("settings") is None:
                    return
                from .scheduler import parse_windows

                updates: Dict[str, Any] = {}
                if "windows" in payload:
                    try:
                        windows = payload.get("windows")
                        parsed_windows = parse_windows(windows)
                    except ValueError as exc:
                        self._error(400, str(exc), "bad_request")
                        return
                    updates["schedule_windows"] = parsed_windows
                if "timezone" in payload:
                    tz = payload.get("timezone") or None
                    if tz:
                        from .scheduler import resolve_tz

                        try:
                            resolve_tz(str(tz))
                        except ValueError as exc:
                            self._error(400, str(exc), "bad_request")
                            return
                    updates["schedule_timezone"] = tz
                if "enabled" in payload:
                    updates["schedule_enabled"] = bool(payload.get("enabled"))
                if "concurrency" in payload:
                    updates["queue_concurrency"] = max(1, min(16, int(payload.get("concurrency") or 1)))
                if updates:
                    get_config().update(updates)
                    db = get_db()
                    if db is not None:
                        for key, value in updates.items():
                            db.set_setting(key, value)
                    state["scheduler"] = None
                self._json(200, scheduler_status())
                return
            if path == "/api/scheduler/run":
                if self._require("settings") is None:
                    return
                scheduler = state.get("scheduler") or make_scheduler()
                report = scheduler.run_once(force=bool(payload.get("force", True)))
                self._json(200, {"ok": True, **report, "status": scheduler_status()})
                return

            if path == "/api/media/scenes":
                if self._require("library_write") is None:
                    return
                from .mediapro import detect_scenes, split_scenes

                src = str(payload.get("src") or payload.get("path") or "")
                if not src:
                    self._error(400, "src is required", "bad_request")
                    return
                try:
                    result = detect_scenes(
                        src,
                        threshold=float(payload.get("threshold") or 0.35),
                        min_scene_len=float(payload.get("min_scene_len") or 1.0),
                    )
                    if payload.get("split"):
                        out_dir = str(payload.get("output_dir") or Path(src).parent)
                        outputs = split_scenes(
                            src, out_dir, threshold=float(payload.get("threshold") or 0.35),
                            min_scene_len=float(payload.get("min_scene_len") or 1.0),
                        )
                        result["outputs"] = [str(p) for p in outputs]
                except MVDErrorProxy as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, result)
                return
            if path == "/api/media/smart-compress":
                if self._require("library_write") is None:
                    return
                from .mediapro import smart_compress

                src = str(payload.get("src") or payload.get("path") or "")
                if not src:
                    self._error(400, "src is required", "bad_request")
                    return
                try:
                    result = smart_compress(
                        src, payload.get("dst"),
                        profile=str(payload.get("profile") or "podcast"),
                        threshold_db=payload.get("threshold_db"),
                        min_silence=payload.get("min_silence"),
                        loudnorm=payload.get("loudnorm"),
                        preview=bool(payload.get("preview", True)),
                        confirm_music_safe=bool(payload.get("confirm_music_safe", False)),
                    )
                except MVDErrorProxy as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, result)
                return
            if path == "/api/media/thumbnail":
                if self._require("library_write") is None:
                    return
                from .mediapro import ThumbnailGenerator

                src = str(payload.get("src") or payload.get("path") or "")
                if not src:
                    self._error(400, "src is required", "bad_request")
                    return
                try:
                    result = ThumbnailGenerator().generate(
                        src, payload.get("dst"),
                        fmt=str(payload.get("format") or "jpg"),
                        width=int(payload.get("width") or 1280),
                        height=int(payload["height"]) if payload.get("height") else None,
                        title=payload.get("title"), subtitle=payload.get("subtitle"),
                        time_at=payload.get("time_at"), count=int(payload.get("count") or 5),
                    )
                except MVDErrorProxy as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, result)
                return
            if path == "/api/media/delogo":
                if self._require("library_write") is None:
                    return
                from .mediapro import remove_watermark

                src = str(payload.get("src") or payload.get("path") or "")
                try:
                    out = remove_watermark(
                        src, payload.get("dst"),
                        x=int(payload.get("x") or 0), y=int(payload.get("y") or 0),
                        width=int(payload.get("width") or 0), height=int(payload.get("height") or 0),
                        start=payload.get("start"), end=payload.get("end"),
                    )
                except (MVDErrorProxy, TypeError, ValueError) as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, {"ok": True, "dst": str(out)})
                return

            if path == "/api/extract":
                url = str(payload.get("url") or "").strip()
                if not url:
                    self._error(400, "url is required", "bad_request")
                    return
                if not self._check_remote_url(user, url):
                    return
                from .extractors import ExtractorError

                options: Dict[str, Any] = {}
                for key in ("cookiefile", "cookies_from_browser", "proxy"):
                    if payload.get(key):
                        options[key] = payload[key]
                try:
                    info = get_extractors().extract(url, **options)
                except ExtractorError as exc:
                    self._error(400, str(exc), "extractor_error")
                    return
                self._json(200, {"ok": True, "item": info.as_dict()})
                return

            if path == "/api/devices":
                actor = self._require("devices")
                if actor is None:
                    return
                self._json(200, create_device(get_db(required=True), str(payload.get("name") or "device"), actor))
                return

            if path == "/api/users":
                actor = self._require("users")
                if actor is None:
                    return
                created = get_auth().create_user(
                    str(payload.get("username") or ""), str(payload.get("password") or ""),
                    str(payload.get("role") or "user"), bool(payload.get("active", True)),
                )
                self._json(200, {"ok": True, "user": created})
                return
            if path.startswith("/api/users/") and len(parts) == 4 and parts[3] == "password":
                actor = self._require("users")
                if actor is None:
                    return
                get_auth().change_password(parts[2], None, str(payload.get("password") or ""), actor=actor, ip=self._client_ip())
                self._json(200, {"ok": True})
                return
            if path == "/api/tokens":
                token_name = str(payload.get("name") or "api-token")
                target_id = payload.get("user_id")
                if user.get("auth_via") in ("local", "api_key") or user.get("role") == "admin":
                    if target_id is not None and not str(target_id).isdigit():
                        self._error(400, "user_id must be a number", "bad_request")
                        return
                    uid = int(target_id) if target_id is not None else user.get("id")
                else:
                    uid = user.get("id")
                issued = get_auth().issue_token(
                    uid, token_name,
                    int(payload["expires_days"]) if payload.get("expires_days") else None,
                    actor=user,
                )
                self._json(200, {"ok": True, **issued})
                return

            if path == "/api/workers/register":
                if self._require("workers") is None:
                    return
                from .workers import register_worker

                created = register_worker(
                    get_db(required=True), str(payload.get("name") or "worker"),
                    payload.get("url"), payload.get("capabilities"),
                )
                self._json(200, {"ok": True, **created})
                return
            if path == "/api/workers/jobs":
                if self._require("workers") is None:
                    return
                url = str(payload.get("url") or "").strip()
                if not url:
                    self._error(400, "url is required", "bad_request")
                    return
                if not self._check_remote_url(user, url):
                    return
                kwargs: Dict[str, Any] = {}
                for src, dst in (("format", "fmt"), ("quality", "quality"), ("output_dir", "output_dir")):
                    if payload.get(src) not in (None, ""):
                        kwargs[dst] = payload[src]
                job = get_worker_queue().submit(
                    url, media_type=str(payload.get("media_type") or payload.get("type") or "video"),
                    kwargs=kwargs, priority=int(payload.get("priority") or 0), owner_id=user.get("id"),
                )
                self._json(200, {"ok": True, "item": job})
                return
            if path.startswith("/api/workers/jobs/") and len(parts) == 5 and parts[4] == "cancel":
                if self._require("workers") is None:
                    return
                self._json(200, {"ok": get_worker_queue().cancel(parts[3]), "id": parts[3]})
                return

            if path.startswith("/api/oauth/") and len(parts) == 4:
                if user.get("role") != "admin" and user.get("auth_via") not in ("api_key", "local"):
                    self._error(403, "Admin access is needed for OAuth.", "forbidden")
                    return
                from .oauth import OAuthManager

                manager = OAuthManager(get_db(required=True), parts[2])
                action = parts[3]
                if action == "authorize":
                    redirect = str(payload.get("redirect_uri") or "http://127.0.0.1:8765/oauth/callback")
                    request_data = manager.auth_url(redirect)
                    self._json(200, {"ok": True, **request_data})
                    return
                if action == "callback":
                    status = manager.exchange(
                        str(payload.get("code") or ""), str(payload.get("redirect_uri") or ""),
                        str(payload.get("code_verifier") or ""),
                    )
                    self._json(200, {"ok": True, **status})
                    return
                if action == "revoke":
                    self._json(200, manager.revoke())
                    return
                if action == "client":
                    manager.set_credentials(str(payload.get("client_id") or ""), payload.get("client_secret"))
                    self._json(200, {"ok": True, **manager.status()})
                    return
            self._error(404, "not found", "not_found")

        # ----------------------------------------------------------------- PATCH
        def _handle_patch(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if not self._rate_ok():
                return
            payload = self._read_json()
            if payload is None:
                return
            parts = path.strip("/").split("/")
            if path.startswith("/api/users/") and len(parts) == 3:
                actor = self._require("users")
                if actor is None:
                    return
                auth = get_auth()
                user_name = parts[2]
                updated = None
                if "role" in payload:
                    updated = auth.set_role(user_name, str(payload.get("role") or ""), actor)
                if "active" in payload:
                    updated = auth.set_active(user_name, bool(payload.get("active")), actor)
                if updated is None:
                    self._error(400, "Nothing to change. Send role or active.", "bad_request")
                    return
                self._json(200, {"ok": True, "user": updated})
                return
            self._error(404, "not found", "not_found")

        # ---------------------------------------------------------------- DELETE
        def _handle_delete(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            self._query_token = (query.get("token") or [""])[0]
            if not self._rate_ok():
                return
            user = self._require("read")
            if user is None:
                return
            parts = path.strip("/").split("/")
            if path.startswith("/api/queue/") and len(parts) == 3:
                if self._require("queue") is None:
                    return
                if get_queue().remove(parts[2]):
                    self._json(200, {"ok": True, "removed": parts[2]})
                else:
                    self._error(404, "Job not found", "not_found")
                return
            if path.startswith("/api/downloads/") and len(parts) == 3:
                if state["downloads"].remove(parts[2]):
                    self._json(200, {"ok": True, "removed": parts[2]})
                else:
                    self._error(404, "Download not found", "not_found")
                return
            if path.startswith("/api/rss/") and len(parts) == 3:
                if self._require("queue") is None:
                    return
                if get_feeds().remove(parts[2]):
                    self._json(200, {"ok": True, "removed": parts[2]})
                else:
                    self._error(404, "Feed not found", "not_found")
                return
            if path.startswith("/api/sync/") and len(parts) == 3:
                if self._require("queue") is None:
                    return
                if get_sync().remove(parts[2]):
                    self._json(200, {"ok": True, "removed": parts[2]})
                else:
                    self._error(404, "Sync job not found", "not_found")
                return
            if path.startswith("/api/library/") and len(parts) == 3:
                if self._require("library_write") is None:
                    return
                if not parts[2].isdigit():
                    self._error(400, "Bad item id", "bad_request")
                    return
                confirm = str((query.get("confirm") or ["0"])[0]).lower() in ("1", "true", "yes")
                result = get_library().delete(int(parts[2]), confirm=confirm)
                self._json(200, result)
                return
            if path.startswith("/api/tokens/") and len(parts) == 3:
                if not parts[2].isdigit():
                    self._error(400, "Bad token id", "bad_request")
                    return
                target_id = int(parts[2])
                is_admin = user.get("auth_via") in ("api_key", "local") or user.get("role") == "admin"
                token_row = get_db(required=True).query_one("SELECT * FROM api_tokens WHERE id = ?", (target_id,))
                if token_row is None:
                    self._error(404, "Token not found", "not_found")
                    return
                if not is_admin and token_row.get("user_id") != user.get("id"):
                    self._error(403, "You can only revoke your own tokens.", "forbidden")
                    return
                self._json(200, {"ok": get_auth().revoke_token(target_id, actor=user), "revoked": target_id})
                return
            if path.startswith("/api/users/") and len(parts) == 3:
                actor = self._require("users")
                if actor is None:
                    return
                self._json(200, {"ok": get_auth().delete_user(parts[2], actor), "deleted": parts[2]})
                return
            if path.startswith("/api/devices/") and len(parts) == 3:
                actor = self._require("devices")
                if actor is None:
                    return
                if not parts[2].isdigit():
                    self._error(400, "Bad device id", "bad_request")
                    return
                cur = get_db(required=True).execute(
                    "UPDATE devices SET active = 0 WHERE id = ?", (int(parts[2]),)
                )
                if cur.rowcount == 0:
                    self._error(404, "Device not found", "not_found")
                    return
                self._json(200, {"ok": True, "revoked": int(parts[2])})
                return
            if path.startswith("/api/workers/") and len(parts) == 3:
                if self._require("workers") is None:
                    return
                from .workers import remove_worker

                removed = remove_worker(get_db(required=True), parts[2])
                self._json(200 if removed else 404, {"ok": removed, "removed": parts[2] if removed else None, "error": None if removed else "Worker not found"})
                return
            self._error(404, "not found", "not_found")

        def _websocket(self) -> None:
            key = self.headers.get("Sec-WebSocket-Key")
            if not key:
                self._error(400, "WebSocket key is missing", "bad_request")
                return
            self.send_response(101, "Switching Protocols")
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", websocket_accept(key))
            self.end_headers()
            try:
                self.wfile.flush()
                self.connection.settimeout(1.0)
                while True:
                    message = json.dumps(
                        {"type": "progress", "files": state["hub"].snapshot()}, default=str
                    ).encode("utf-8")
                    self.wfile.write(websocket_frame(message))
                    self.wfile.flush()
                    try:
                        data = self.connection.recv(2)
                        if not data or (data[0] & 0x0F) == 0x8:
                            break
                    except Exception:
                        pass
                    time.sleep(0.3)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                self.close_connection = True

    server = ThreadingHTTPServer((host, int(port)), Handler)
    server.daemon_threads = True
    state["bind"] = host not in ("127.0.0.1", "localhost", "::1")
    server.mvd_state = state  # type: ignore[attr-defined]

    def stop_services() -> None:
        scheduler = state.get("scheduler")
        if scheduler is not None and hasattr(scheduler, "stop"):
            try:
                scheduler.stop()
            except Exception:
                pass

    server.mvd_stop = stop_services  # type: ignore[attr-defined]
    return server


MVDErrorProxy = MVDError


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    downloader: Optional[Any] = None,
    downloader_factory: Optional[Callable[[], Any]] = None,
    queue: Optional[Any] = None,
    config_path: Optional[str] = None,
    api_key: Optional[str] = None,
    rate_limit: int = 0,
    db_path: Optional[str] = None,
    scheduler: bool = False,
) -> None:
    """Start the local web server and block until Ctrl+C."""
    from .downloader import MVDownloader
    from .queue import DownloadQueue

    server = create_server(
        host, port, downloader=downloader, downloader_factory=downloader_factory, queue=queue,
        config_path=config_path, api_key=api_key, rate_limit=rate_limit, db_path=db_path,
    )
    print(f"MediaVault dashboard: http://{host}:{port}  (Ctrl+C to stop)")
    state = server.mvd_state  # type: ignore[attr-defined]
    if state.get("api_key"):
        print("API key protection is ON. Send the key in X-API-Key or Authorization: Bearer.")
    if db_path or os.environ.get("MVD_DB_PATH"):
        print(f"Database: {state['db'].path if state.get('db') else db_path}")
    if rate_limit:
        print(f"Rate limit: {rate_limit} requests per minute per address.")
    if host not in ("127.0.0.1", "localhost", "::1"):
        print("Warning: the dashboard is reachable from the network. Use HTTPS and strong accounts.")
    scheduler_obj = None
    if scheduler:
        from .scheduler import DownloadScheduler

        config = Config(config_path)
        db = state.get("db")
        if db is None:
            from .db import open_database

            db = open_database(db_path, migrate=True) if db_path else None
            state["db"] = db
        scheduler_obj = DownloadScheduler(
            state["queue"] or (DownloadQueue(db=db) if db is not None else None),
            lambda: state["downloader"] or MVDownloader(),
            windows=config.get("schedule_windows") or [],
            tz_name=config.get("schedule_timezone") or None,
            concurrency=int(config.get("queue_concurrency") or 1),
            enabled=bool(config.get("schedule_enabled", False)),
            db=db,
        )
        state["scheduler"] = scheduler_obj
        state["queue"] = scheduler_obj.queue
        scheduler_obj.start()
        print(f"Download scheduler is ON: {scheduler_obj.status()['description']}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            server.mvd_stop()  # type: ignore[attr-defined]
        except Exception:
            pass
        server.shutdown()
        server.server_close()


__all__ = [
    "API_KEY_ENV",
    "DownloadRegistry",
    "PAGE",
    "ProgressHub",
    "RateLimiter",
    "create_server",
    "is_safe_remote_url",
    "openapi_schema",
    "serve",
    "websocket_accept",
    "websocket_frame",
]
