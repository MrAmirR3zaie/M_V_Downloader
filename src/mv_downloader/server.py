"""Local web page and REST API built with the standard library."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .models import DownloadResult, MediaType

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>MV Downloader</title>
<style>
body { font-family: system-ui, sans-serif; max-width: 720px; margin: 2rem auto; padding: 0 1rem; }
label { display: block; margin-top: .7rem; }
input, select { width: 100%; padding: .4rem; }
button { margin-top: 1rem; padding: .5rem 1.2rem; }
pre { background: #f4f4f4; padding: 1rem; white-space: pre-wrap; }
</style>
</head>
<body>
<h1>MV Downloader</h1>
<p>Author: MrAmirRezaie &middot; <a href="https://github.com/MrAmirR3zaie">GitHub</a></p>
<label>URL <input id="url" placeholder="https://..."></label>
<label>Type
<select id="type">
<option>video</option><option>music</option><option>audio</option>
<option>subtitles</option><option>playlist</option></select></label>
<label>Format <input id="format" value="mp4"></label>
<label>Quality <input id="quality" value="best"></label>
<button onclick="run()">Download</button>
<pre id="out">Ready.</pre>
<script>
async function run() {
  const out = document.getElementById('out');
  out.textContent = 'Working...';
  const body = {url: url.value, media_type: type.value, format: format.value, quality: quality.value};
  try {
    const res = await fetch('/api/download', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    out.textContent = JSON.stringify(await res.json(), null, 2);
  } catch (e) { out.textContent = String(e); }
}
</script>
</body>
</html>
"""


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
) -> ThreadingHTTPServer:
    """Create (but do not start) the local HTTP server.

    The default downloader is created once with default settings.
    """
    state: Dict[str, Any] = {"downloader": downloader, "factory": downloader_factory}

    def get_downloader() -> Any:
        if state["downloader"] is None:
            if state["factory"] is not None:
                state["downloader"] = state["factory"]()
            else:
                from .downloader import MVDownloader

                state["downloader"] = MVDownloader()
        return state["downloader"]

    class Handler(BaseHTTPRequestHandler):
        server_version = "MVDownloader/1.0"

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

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/api/health":
                from . import __version__

                self._json(200, {"ok": True, "service": "mv-downloader", "version": __version__})
                return
            if path == "/api/history":
                query = parse_qs(parsed.query)
                limit_text = (query.get("limit") or ["20"])[0]
                try:
                    limit = int(limit_text)
                except ValueError:
                    limit = 20
                dl = get_downloader()
                entries = dl.history(limit=limit) if hasattr(dl, "history") else []
                self._json(200, {"ok": True, "items": entries})
                return
            self._json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != "/api/download":
                self._json(404, {"ok": False, "error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8") or "{}")
                if not isinstance(payload, dict):
                    raise ValueError("JSON body must be an object")
            except (ValueError, UnicodeDecodeError) as exc:
                self._json(400, {"ok": False, "error": f"Bad JSON: {exc}"})
                return
            status, response = _result_payload(payload, get_downloader())
            self._json(status, response)

    server = ThreadingHTTPServer((host, int(port)), Handler)
    server.daemon_threads = True
    server.mvd_state = state  # type: ignore[attr-defined]
    return server


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    downloader: Optional[Any] = None,
    downloader_factory: Optional[Callable[[], Any]] = None,
) -> None:
    """Start the local web server and block until Ctrl+C."""
    server = create_server(host, port, downloader=downloader, downloader_factory=downloader_factory)
    print(f"MV Downloader web UI: http://{host}:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


__all__ = ["create_server", "serve", "PAGE"]
