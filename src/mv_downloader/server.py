"""Local web page, REST API and WebSocket progress server (standard library)."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .config import Config, DEFAULTS
from .models import DownloadResult, MediaType

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>MV Downloader</title>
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
<h1>MV Downloader</h1>
<p>Author: MrAmirRezaie &middot; <a href="https://github.com/MrAmirR3zaie">GitHub</a></p>

<section>
<h2>Download</h2>
<label>URL <input id="url" placeholder="https://..."></label>
<label>Type
<select id="type">
<option>video</option><option>music</option><option>audio</option>
<option>subtitles</option><option>playlist</option></select></label>
<label>Format <input id="format" value="mp4"></label>
<label>Quality <input id="quality" value="best"></label>
<button onclick="run()">Download</button>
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
<h2>Settings</h2>
<textarea id="cfg" rows="10"></textarea>
<button onclick="saveConfig()">Save settings</button>
</section>

<section>
<h2>Result</h2>
<pre id="out">Ready.</pre>
</section>

<script>
async function api(path, body) {
  const options = body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)};
  const res = await fetch(path, options);
  return await res.json();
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
connect();
refreshQueue();
loadConfig();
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
) -> ThreadingHTTPServer:
    """Create (but do not start) the local HTTP + WebSocket server."""
    state: Dict[str, Any] = {
        "downloader": downloader,
        "factory": downloader_factory,
        "queue": queue,
        "hub": ProgressHub(),
        "config_path": config_path,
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

    class Handler(BaseHTTPRequestHandler):
        server_version = "MVDownloader/1.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: Any) -> None:
            body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def _read_json(self) -> Optional[Dict[str, Any]]:
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8") or "{}")
                if not isinstance(payload, dict):
                    raise ValueError("JSON body must be an object")
                return payload
            except (ValueError, UnicodeDecodeError) as exc:
                self._json(400, {"ok": False, "error": f"Bad JSON: {exc}"})
                return None

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/ws":
                self._websocket()
                return
            if path == "/api/health":
                from . import __version__

                self._json(200, {"ok": True, "service": "mv-downloader", "version": __version__})
                return
            if path == "/api/history":
                query = parse_qs(parsed.query)
                try:
                    limit = int((query.get("limit") or ["20"])[0])
                except ValueError:
                    limit = 20
                dl = get_downloader()
                entries = dl.history(limit=limit) if hasattr(dl, "history") else []
                self._json(200, {"ok": True, "items": entries})
                return
            if path == "/api/config":
                self._json(200, get_config().as_dict())
                return
            if path == "/api/queue":
                self._json(200, {"ok": True, "items": get_queue().items()})
                return
            if path == "/api/progress":
                self._json(200, {"ok": True, "files": state["hub"].snapshot()})
                return
            self._json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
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
                status, response = _result_payload(payload, dl)
                self._json(status, response)
                return
            if path == "/api/config":
                config = get_config()
                updates: Dict[str, Any] = {}
                for key, value in payload.items():
                    if key not in DEFAULTS:
                        self._json(400, {"ok": False, "error": f"Unknown setting: {key}"})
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
                    self._json(400, {"ok": False, "error": "urls are required"})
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
                    self._json(400, {"ok": False, "error": str(exc)})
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
                    self._json(500, {"ok": False, "error": str(exc)})
                    return
                self._json(200, {"ok": True, "results": [r.as_dict() for r in results]})
                return
            if path == "/api/queue/clear":
                removed = get_queue().clear(include_pending=bool(payload.get("all")))
                self._json(200, {"ok": True, "removed": removed})
                return
            self._json(404, {"ok": False, "error": "not found"})

        def _websocket(self) -> None:
            key = self.headers.get("Sec-WebSocket-Key")
            if not key:
                self._json(400, {"ok": False, "error": "WebSocket key is missing"})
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
                    # Drain client frames (close/ping) without blocking the loop for long.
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
) -> None:
    """Start the local web server and block until Ctrl+C."""
    server = create_server(
        host,
        port,
        downloader=downloader,
        downloader_factory=downloader_factory,
        queue=queue,
        config_path=config_path,
    )
    print(f"MV Downloader web UI: http://{host}:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


__all__ = [
    "create_server",
    "serve",
    "PAGE",
    "ProgressHub",
    "websocket_accept",
    "websocket_frame",
]
