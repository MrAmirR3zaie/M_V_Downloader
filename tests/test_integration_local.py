"""Integration tests with a local HTTP server and a fake ffmpeg script (no internet)."""

from __future__ import annotations

import os
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mv_downloader import MVDownloader  # noqa: E402
from mv_downloader import ffmpeg_tools, utils  # noqa: E402

PAYLOAD = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 8


class _MediaHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path != "/sample.mp4":
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(PAYLOAD)))
        self.end_headers()
        self.wfile.write(PAYLOAD)

    def log_message(self, *args):
        return


def test_real_ytdlp_download_from_local_site(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MediaHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        dl = MVDownloader(output_dir=tmp_path, quiet=True, retries=1, socket_timeout=5)
        result = dl.video(f"http://127.0.0.1:{port}/sample.mp4", fmt=None, quality="best")
        assert result.ok, result.error
        assert result.path is not None and result.path.is_file()
        assert result.path.read_bytes() == PAYLOAD
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def fake_ffmpeg_binary(tmp_path, monkeypatch):
    script = tmp_path / "ffmpeg"
    script.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = \"-version\" ]; then\n"
        "  echo \"ffmpeg version fake-test\"\n"
        "  exit 0\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FFMPEG_BINARY", str(script))
    monkeypatch.setattr(utils.shutil, "which", lambda name: None)
    return script


@pytest.mark.skipif(sys.platform == "win32", reason="fake ffmpeg is a POSIX shell script")
def test_fake_ffmpeg_is_detected_and_runs(fake_ffmpeg_binary, tmp_path):
    assert utils.find_ffmpeg() == str(fake_ffmpeg_binary)
    assert utils.check_ffmpeg() is True
    source = tmp_path / "in.mp4"
    source.write_bytes(b"v")
    out = ffmpeg_tools.change_speed(source, tmp_path / "fast.mp4", factor=2.0)
    assert out == tmp_path / "fast.mp4"
    assert ffmpeg_tools.require_ffmpeg() == str(fake_ffmpeg_binary)
