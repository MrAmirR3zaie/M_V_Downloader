"""Local web page, REST API (with API key and rate limit) and WebSocket server."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .config import Config, DEFAULTS
from .models import DownloadResult, MediaType

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
API_KEY_ENV = "MVD_API_KEY"
RATE_WINDOW_SECONDS = 60.0
MAX_BODY_BYTES = 1024 * 1024

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>MediaVault</title>
<style>
body { font-family: system-ui, sans-serif; max-width: 860px; margin: 2rem auto; padding: 0 1rem; }
section { border: 1px solid #ddd; border-radius: 8px; padding: 1rem; margin-top: 1rem; }
label { display: block; margin-top: .6rem; }
input, select, textarea { width: 100%; padding: .4rem; box-sizing: border-box; }
button { margin-top: .8rem; padding: .5rem 1.2rem; cursor: pointer; }
pre { background: #f4f4f4; padding: 1rem; white-space: pre-wrap; }
progress { width: 100%; height: 1.2rem; }
</style>
</head>
<body>
<h1>MediaVault</h1>
<p>Author: MrAmirRezaie &middot; <a href="https://github.com/MrAmirR3zaie">GitHub</a></p>

<section>
<h2>Download</h2>
<label>API key (only when the server has one) <input id="apikey" placeholder="MVD_API_KEY"></label>
<label>URL <input id="url" placeholder="https://..."></label>
<label>Type
<select id="type">
<option>video</option><option>music</option><option>audio</option>
<option>subtitles</option><option>playlist</option></select></label>
<label>Format <input id="format" value="mp4"></label>
<label>Quality <input id="quality" value="best"></label>
<button onclick="run()">Download</button>
<button onclick="control('pause')">Pause</button>
<button onclick="control('resume')">Resume</button>
<button onclick="control('cancel')">Cancel</button>
</section>

<section>
<h2>Live progress</h2>
<progress id="bar" value="0" max="100"></progress>
<pre id="live">Waiting for downloads...</pre>
</section>

<section>
<h2>Queue</h2>
<label>URLs (one per line) <textarea id="qurls" rows="3"></textarea></label>
<label>Priority <input id="qprio" type="number" value="0"></label>
<label>Scheduled for (YYYY-MM-DD HH:MM:SS, optional) <input id="qat"></label>
<button onclick="queueAdd()">Add to queue</button>
<button onclick="queueRun()">Run queue</button>
<button onclick="queueClear()">Clear finished</button>
<pre id="queue">Loading...</pre>
</section>

<section>
<h2>Feeds and sync</h2>
<label>Feed or playlist URL <input id="feedurl" placeholder="https://..."></label>
<button onclick="feedAdd()">Add RSS feed</button>
<button onclick="feedCheck()">Check new episodes</button>
<button onclick="syncAdd()">Add playlist/channel sync</button>
<button onclick="syncRun()">Run due sync jobs</button>
<pre id="feeds">Loading...</pre>
</section>

<section>
<h2>Settings</h2>
<textarea id="cfg" rows="10"></textarea>
<button onclick="saveConfig()">Save settings</button>
</section>

<section>
<h2>Result</h2>
<pre id="out">Ready.</pre>
</section>

<script>
function authHeaders(extra) {
  const h = Object.assign({'Content-Type': 'application/json'}, extra || {});
  const key = localStorage.getItem('mvd_api_key') || '';
  if (key) h['X-API-Key'] = key;
  return h;
}
async function api(path, body, method) {
  const options = body === undefined ? {headers: authHeaders()} : {method: method || 'POST', headers: authHeaders(), body: JSON.stringify(body)};
  const res = await fetch(path, options);
  try { return await res.json(); } catch (e) { return {ok: false, error: String(e)}; }
}
async function run() {
  const out = document.getElementById('out');
  document.getElementById('bar').value = 0;
  out.textContent = 'Working...';
  try {
    const data = await api('/api/download', {url: url.value, media_type: type.value, format: format.value, quality: quality.value});
    out.textContent = JSON.stringify(data, null, 2);
  } catch (e) { out.textContent = String(e); }
}
async function control(action) {
  const data = await api('/api/download/' + action, {});
  document.getElementById('out').textContent = JSON.stringify(data, null, 2);
}
async function queueAdd() {
  const urls = qurls.value.split('\\n').map(s => s.trim()).filter(Boolean);
  const data = await api('/api/queue/add', {urls: urls, media_type: type.value, format: format.value, quality: quality.value, priority: Number(qprio.value || 0), scheduled_for: qat.value || null});
  document.getElementById('out').textContent = JSON.stringify(data, null, 2);
  refreshQueue();
}
async function queueRun() { const data = await api('/api/queue/run', {}); document.getElementById('out').textContent = JSON.stringify(data, null, 2); refreshQueue(); }
async function queueClear() { await api('/api/queue/clear', {}); refreshQueue(); }
async function refreshQueue() {
  const data = await api('/api/queue');
  document.getElementById('queue').textContent = JSON.stringify(data.items || data, null, 2);
}
async function refreshFeeds() {
  const feeds = await api('/api/rss');
  const sync = await api('/api/sync');
  document.getElementById('feeds').textContent = JSON.stringify({feeds: feeds.items || [], sync: sync.items || []}, null, 2);
}
async function feedAdd() {
  const data = await api('/api/rss/add', {url: feedurl.value});
  document.getElementById('out').textContent = JSON.stringify(data, null, 2);
  refreshFeeds();
}
async function feedCheck() {
  const data = await api('/api/rss/check', {download: true});
  document.getElementById('out').textContent = JSON.stringify(data, null, 2);
  refreshFeeds();
}
async function syncAdd() {
  const data = await api('/api/sync/add', {url: feedurl.value});
  document.getElementById('out').textContent = JSON.stringify(data, null, 2);
  refreshFeeds();
}
async function syncRun() {
  const data = await api('/api/sync/run', {});
  document.getElementById('out').textContent = JSON.stringify(data, null, 2);
  refreshFeeds();
}
async function loadConfig() {
  const data = await api('/api/config');
  document.getElementById('cfg').value = JSON.stringify(data, null, 2);
}
async function saveConfig() {
  let values;
  try { values = JSON.parse(document.getElementById('cfg').value); } catch (e) { alert('Bad JSON: ' + e); return; }
  const data = await api('/api/config', values);
  document.getElementById('out').textContent = JSON.stringify(data, null, 2);
}
function connect() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const ws = new WebSocket(proto + '://' + location.host + '/ws');
  ws.onmessage = (event) => {
    const data = JSON.parse(event.data);
    const files = data.files || {};
    let latest = null;
    for (const key of Object.keys(files)) { latest = files[key]; }
    if (!latest) return;
    const total = latest.total_bytes || latest.total_bytes_estimate || 0;
    const done = latest.downloaded_bytes || 0;
    if (total) document.getElementById('bar').value = Math.min(100, done * 100 / total);
    document.getElementById('live').textContent = JSON.stringify(files, null, 2);
  };
  ws.onclose = () => setTimeout(connect, 2000);
}
document.getElementById('apikey').addEventListener('change', (e) => localStorage.setItem('mvd_api_key', e.target.value));
document.getElementById('apikey').value = localStorage.getItem('mvd_api_key') || '';
connect();
refreshQueue();
refreshFeeds();
try { loadConfig(); } catch (e) {}
</script>
</body>
</html>
"""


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
            {"application/json": {"schema": schema or {"type": "object"}}}
            if schema
            else {}
        )
        return {"description": description, "content": content} if content else {"description": description}

    object_schema = {"type": "object", "additionalProperties": True}
    paths: Dict[str, Any] = {
        "/api/health": {"get": {"summary": "Health check", "responses": {"200": response("Service is up", object_schema)}}},
        "/api/download": {
            "post": {
                "summary": "Download a URL (set async=true for a background job)",
                "requestBody": {"required": True, "content": {"application/json": {"schema": object_schema}}},
                "responses": {
                    "200": response("Download result", object_schema),
                    "202": response("Background job started", object_schema),
                    "400": response("Bad input"),
                    "413": response("Body too large"),
                    "429": response("Rate limit reached"),
                },
            }
        },
        "/api/download/pause": {"post": {"summary": "Pause running downloads", "responses": {"200": response("Paused", object_schema)}}},
        "/api/download/resume": {"post": {"summary": "Resume paused downloads", "responses": {"200": response("Resumed", object_schema)}}},
        "/api/download/cancel": {"post": {"summary": "Cancel running downloads", "responses": {"200": response("Cancelled", object_schema)}}},
        "/api/downloads": {"get": {"summary": "List background downloads", "responses": {"200": response("Jobs", object_schema)}}},
        "/api/downloads/{id}": {
            "get": {"summary": "Get one background download", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": response("Job", object_schema), "404": response("Not found")}},
            "delete": {"summary": "Forget a background download", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": response("Removed")}},
        },
        "/api/downloads/{id}/cancel": {
            "post": {"summary": "Cancel one background download", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": response("Cancelling", object_schema)}}
        },
        "/api/queue": {"get": {"summary": "List queue jobs (limit, offset)", "responses": {"200": response("Queue items", object_schema)}}},
        "/api/queue/add": {"post": {"summary": "Add URLs to the queue", "requestBody": {"required": True, "content": {"application/json": {"schema": object_schema}}}, "responses": {"200": response("Added", object_schema), "400": response("Bad input")}}},
        "/api/queue/run": {"post": {"summary": "Run due queue jobs", "responses": {"200": response("Results", object_schema)}}},
        "/api/queue/clear": {"post": {"summary": "Remove finished queue jobs", "responses": {"200": response("Removed", object_schema)}}},
        "/api/queue/retry": {"post": {"summary": "Move failed jobs back to pending", "responses": {"200": response("Reset", object_schema)}}},
        "/api/queue/{id}": {
            "delete": {"summary": "Remove one queue job", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": response("Removed"), "404": response("Not found")}}
        },
        "/api/config": {
            "get": {"summary": "Read settings", "responses": {"200": response("Settings", object_schema)}},
            "post": {"summary": "Update settings", "requestBody": {"required": True, "content": {"application/json": {"schema": object_schema}}}, "responses": {"200": response("Updated", object_schema), "400": response("Unknown setting")}},
        },
        "/api/history": {"get": {"summary": "Download history (limit, offset)", "responses": {"200": response("History", object_schema)}}},
        "/api/progress": {"get": {"summary": "Live progress of active downloads", "responses": {"200": response("Progress", object_schema)}}},
        "/api/files": {"get": {"summary": "List downloaded files in the output folder", "responses": {"200": response("Files", object_schema), "403": response("Outside the output folder")}}},
        "/api/rss": {"get": {"summary": "List RSS feeds", "responses": {"200": response("Feeds", object_schema)}}},
        "/api/rss/add": {"post": {"summary": "Add an RSS feed", "requestBody": {"required": True, "content": {"application/json": {"schema": object_schema}}}, "responses": {"200": response("Added", object_schema)}}},
        "/api/rss/check": {"post": {"summary": "Check feeds and download new items", "responses": {"200": response("Report", object_schema)}}},
        "/api/rss/{id}": {
            "delete": {"summary": "Remove an RSS feed", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": response("Removed"), "404": response("Not found")}}
        },
        "/api/sync": {"get": {"summary": "List sync jobs and history", "responses": {"200": response("Sync jobs", object_schema)}}},
        "/api/sync/add": {"post": {"summary": "Add a playlist/channel sync job", "requestBody": {"required": True, "content": {"application/json": {"schema": object_schema}}}, "responses": {"200": response("Added", object_schema)}}},
        "/api/sync/run": {"post": {"summary": "Run one or all due sync jobs", "responses": {"200": response("Reports", object_schema)}}},
        "/api/sync/{id}": {
            "delete": {"summary": "Remove a sync job", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": response("Removed"), "404": response("Not found")}}
        },
    }
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "MediaVault API",
            "version": __import__("mediavault").__version__,
            "description": (
                "Local MediaVault REST API. When the server was started with an API key, "
                "send it in the X-API-Key header or as Authorization: Bearer <key>. "
                f"Rate limit: {int(rate_limit)} requests per minute per address (0 = off)."
            ),
            "contact": {"name": "MrAmirRezaie", "url": "https://github.com/MrAmirR3zaie"},
        },
        "servers": [{"url": "/"}],
        "components": {
            "securitySchemes": {
                "ApiKeyHeader": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
                "BearerAuth": {"type": "http", "scheme": "bearer"},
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
    }

    def get_downloader() -> Any:
        if state["downloader"] is None:
            if state["factory"] is not None:
                state["downloader"] = state["factory"]()
            else:
                from .downloader import MVDownloader

                state["downloader"] = MVDownloader(
                    progress_hook=state["hub"].hook_for("download")
                )
        return state["downloader"]

    def get_queue() -> Any:
        if state["queue"] is None:
            from .queue import DownloadQueue

            state["queue"] = DownloadQueue()
        return state["queue"]

    def get_config() -> Config:
        return Config(state["config_path"])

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

    class Handler(BaseHTTPRequestHandler):
        server_version = "MediaVault/2.4"
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _client_ip(self) -> str:
            return str(self.client_address[0]) if self.client_address else "unknown"

        def _rate_ok(self) -> bool:
            allowed, retry_after = state["limiter"].allow(self._client_ip())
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

        def _auth_ok(self) -> bool:
            expected = state.get("api_key")
            if not expected:
                return True
            provided = self.headers.get("X-API-Key") or ""
            if not provided:
                authorization = self.headers.get("Authorization") or ""
                if authorization.lower().startswith("bearer "):
                    provided = authorization[7:].strip()
            if provided and hmac.compare_digest(str(provided), str(expected)):
                return True
            body = json.dumps(
                {"ok": False, "error": "API key required.", "code": "unauthorized"},
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(401)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("WWW-Authenticate", "Bearer")
            self.end_headers()
            self.wfile.write(body)
            return False

        def _guard(self) -> bool:
            if not self._rate_ok():
                return False
            return self._auth_ok()

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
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

        # ------------------------------------------------------------------ GET
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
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
                        "auth_required": bool(state.get("api_key")),
                        "rate_limit": state["rate_limit"],
                    },
                )
                return
            if not self._auth_ok():
                return

            if path == "/api/history":
                limit, offset = self._paging(parsed, default_limit=20)
                dl = get_downloader()
                entries = dl.history() if hasattr(dl, "history") else []
                total = len(entries)
                self._json(
                    200,
                    {"ok": True, "items": entries[offset : offset + limit], "total": total, "limit": limit, "offset": offset},
                )
                return
            if path == "/api/config":
                self._json(200, get_config().as_dict())
                return
            if path == "/api/queue":
                limit, offset = self._paging(parsed, default_limit=100)
                items = get_queue().items()
                self._json(
                    200,
                    {"ok": True, "items": items[offset : offset + limit], "total": len(items), "limit": limit, "offset": offset},
                )
                return
            if path == "/api/progress":
                self._json(200, {"ok": True, "files": state["hub"].snapshot()})
                return
            if path == "/api/downloads":
                self._json(200, {"ok": True, "items": state["downloads"].list()})
                return
            if path.startswith("/api/downloads/"):
                parts = path.strip("/").split("/")
                if len(parts) == 3:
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
                    {
                        "ok": True,
                        "items": jobs[offset : offset + limit],
                        "total": len(jobs),
                        "history": manager.history(limit=limit),
                    },
                )
                return
            self._error(404, "not found", "not_found")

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
                self._json(
                    200,
                    {
                        "ok": True,
                        "path": str(target),
                        "size": stat.st_size,
                        "modified": int(stat.st_mtime),
                    },
                )
                return
            if not target.is_dir():
                self._error(404, "File not found", "not_found")
                return
            rows: List[Dict[str, Any]] = []
            try:
                for entry in sorted(target.iterdir()):
                    if entry.is_file():
                        stat = entry.stat()
                        rows.append(
                            {
                                "name": entry.name,
                                "size": stat.st_size,
                                "modified": int(stat.st_mtime),
                            }
                        )
                        if len(rows) >= 500:
                            break
            except OSError as exc:
                self._error(500, str(exc), "server_error")
                return
            self._json(200, {"ok": True, "path": str(target), "items": rows, "total": len(rows)})

        # ----------------------------------------------------------------- POST
        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            if not self._guard():
                return
            payload = self._read_json()
            if payload is None:
                return
            if path == "/api/download":
                url = str(payload.get("url") or "").strip()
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
                parts = path.strip("/").split("/")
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
                config = get_config()
                updates: Dict[str, Any] = {}
                for key, value in payload.items():
                    if key not in DEFAULTS:
                        self._error(400, f"Unknown setting: {key}", "bad_request")
                        return
                    updates[key] = value
                config.update(updates)
                self._json(200, {"ok": True, "config": config.as_dict()})
                return
            if path == "/api/queue/add":
                urls = payload.get("urls") or []
                if isinstance(urls, str):
                    urls = [line.strip() for line in urls.splitlines() if line.strip()]
                if not urls:
                    single = str(payload.get("url") or "").strip()
                    urls = [single] if single else []
                if not urls:
                    self._error(400, "urls are required", "bad_request")
                    return
                queue = get_queue()
                media_type = payload.get("media_type") or payload.get("type") or "video"
                kwargs: Dict[str, Any] = {}
                for src, dst in (("format", "fmt"), ("quality", "quality"), ("output_dir", "output_dir")):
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
                queue = get_queue()
                dl = get_downloader()
                limit = payload.get("limit")
                try:
                    results = queue.run(
                        dl,
                        limit=int(limit) if limit is not None else None,
                        retry_failed=bool(payload.get("retry_failed")),
                    )
                except Exception as exc:
                    self._error(500, str(exc), "server_error")
                    return
                self._json(200, {"ok": True, "results": [r.as_dict() for r in results]})
                return
            if path == "/api/queue/clear":
                removed = get_queue().clear(include_pending=bool(payload.get("all")))
                self._json(200, {"ok": True, "removed": removed})
                return
            if path == "/api/queue/retry":
                count = get_queue().retry_failed()
                self._json(200, {"ok": True, "reset": count})
                return
            if path == "/api/rss/add":
                url = str(payload.get("url") or "").strip()
                if not url:
                    self._error(400, "url is required", "bad_request")
                    return
                try:
                    item = get_feeds().add(
                        url,
                        output_dir=payload.get("output_dir"),
                        media_type=str(payload.get("media_type") or "audio"),
                        interval_minutes=int(payload.get("interval_minutes") or 60),
                    )
                except ValueError as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, {"ok": True, "item": item})
                return
            if path == "/api/rss/check":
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
                url = str(payload.get("url") or "").strip()
                if not url:
                    self._error(400, "url is required", "bad_request")
                    return
                try:
                    job = get_sync().add(
                        url,
                        kind=str(payload.get("kind") or "playlist"),
                        output_dir=str(payload.get("output_dir") or "."),
                        media_type=str(payload.get("media_type") or "music"),
                        fmt=payload.get("format") or payload.get("fmt"),
                        quality=payload.get("quality"),
                        interval_minutes=int(payload.get("interval_minutes") or 60),
                    )
                except ValueError as exc:
                    self._error(400, str(exc), "bad_request")
                    return
                self._json(200, {"ok": True, "item": job})
                return
            if path == "/api/sync/run":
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
            self._error(404, "not found", "not_found")

        # --------------------------------------------------------------- DELETE
        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            if not self._guard():
                return
            parts = path.strip("/").split("/")
            if path.startswith("/api/queue/") and len(parts) == 3:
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
                if get_feeds().remove(parts[2]):
                    self._json(200, {"ok": True, "removed": parts[2]})
                else:
                    self._error(404, "Feed not found", "not_found")
                return
            if path.startswith("/api/sync/") and len(parts) == 3:
                if get_sync().remove(parts[2]):
                    self._json(200, {"ok": True, "removed": parts[2]})
                else:
                    self._error(404, "Sync job not found", "not_found")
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
                        {"type": "progress", "files": state["hub"].snapshot()},
                        default=str,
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
    server.mvd_state = state  # type: ignore[attr-defined]
    return server


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    downloader: Optional[Any] = None,
    downloader_factory: Optional[Callable[[], Any]] = None,
    queue: Optional[Any] = None,
    config_path: Optional[str] = None,
    api_key: Optional[str] = None,
    rate_limit: int = 0,
) -> None:
    """Start the local web server and block until Ctrl+C."""
    server = create_server(
        host,
        port,
        downloader=downloader,
        downloader_factory=downloader_factory,
        queue=queue,
        config_path=config_path,
        api_key=api_key,
        rate_limit=rate_limit,
    )
    print(f"MediaVault web UI: http://{host}:{port}  (Ctrl+C to stop)")
    if server.mvd_state.get("api_key"):  # type: ignore[attr-defined]
        print("API key protection is ON. Send the key in X-API-Key or Authorization: Bearer.")
    if rate_limit:
        print(f"Rate limit: {rate_limit} requests per minute per address.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


__all__ = [
    "API_KEY_ENV",
    "DownloadRegistry",
    "PAGE",
    "ProgressHub",
    "RateLimiter",
    "create_server",
    "openapi_schema",
    "serve",
    "websocket_accept",
    "websocket_frame",
]
