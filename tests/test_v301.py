"""Tests for MediaVault 3.0.1 download and queue upgrades."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

import pytest

from mediavault.cli import main
from mediavault.db import Database
from mediavault.models import DownloadResult, MediaType
from mediavault.queue import (
    DownloadQueue,
    queue_window_open,
    shutdown_command,
    shutdown_computer,
)


class _FlakyDownloader:
    """Fail the given URL a number of times, then succeed."""

    def __init__(self, tmp_path, fail_urls=None, fail_times=1):
        self.tmp_path = Path(tmp_path)
        self.fail_urls = set(fail_urls or ())
        self.fail_times = fail_times
        self.calls = []
        self.kwargs = []

    def download(self, url, media_type=MediaType.VIDEO, **kwargs):
        self.calls.append(url)
        self.kwargs.append(kwargs)
        left = int(self.fail_times)
        failed_so_far = sum(1 for call in self.calls if call == url) - 1
        if url in self.fail_urls and failed_so_far < left:
            return DownloadResult(url=url, ok=False, error="temporary", media_type=media_type)
        return DownloadResult(
            url=url,
            ok=True,
            path=self.tmp_path / "out.mp4",
            media_type=media_type,
        )


def test_queue_auto_retry_until_success(tmp_path):
    queue = DownloadQueue(tmp_path / "queue.json")
    queue.add("https://e.com/1")
    downloader = _FlakyDownloader(tmp_path, fail_urls={"https://e.com/1"}, fail_times=2)
    results = queue.run(downloader, max_attempts=3)
    assert [r.ok for r in results] == [False, False, True]
    item = queue.items()[0]
    assert item["status"] == "ok" and item["attempts"] == 3
    # Without max_attempts the job fails once and stops.
    queue2 = DownloadQueue(tmp_path / "queue2.json")
    queue2.add("https://e.com/1")
    once = queue2.run(_FlakyDownloader(tmp_path, fail_urls={"https://e.com/1"}, fail_times=2))
    assert [r.ok for r in once] == [False]
    assert queue2.items()[0]["status"] == "failed" and queue2.items()[0]["attempts"] == 1


def test_queue_parallel_auto_retry_and_speed_limit(tmp_path):
    db = Database(tmp_path / "mvd.db")
    queue = DownloadQueue(db=db)
    queue.add("https://e.com/1", priority=1, rate_limit="2M")
    queue.add("https://e.com/2", priority=2)
    downloaders = []

    def factory():
        dl = _FlakyDownloader(tmp_path, fail_urls={"https://e.com/1"}, fail_times=1)
        downloaders.append(dl)
        return dl

    results = queue.run_parallel(factory, concurrency=2, max_attempts=2)
    assert len(results) == 2 and all(r.ok for r in results)
    items = {item["url"]: item for item in queue.items()}
    assert all(item["status"] == "ok" for item in items.values())
    assert items["https://e.com/1"]["attempts"] == 2
    speed_kwargs = [kw for dl in downloaders for url, kw in zip(dl.calls, dl.kwargs) if url == "https://e.com/1"]
    assert speed_kwargs and all(kw.get("ratelimit") == "2M" for kw in speed_kwargs)
    assert int(items["https://e.com/2"]["attempts"]) == 1


def test_queue_window_and_shutdown_helpers():
    assert queue_window_open(None) is True
    inside = datetime(2026, 1, 5, 1, 0, tzinfo=timezone.utc)
    outside = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)
    assert queue_window_open("23:00-06:00 UTC", inside) is True
    assert queue_window_open("23:00-06:00 UTC", outside) is False
    with pytest.raises(ValueError):
        queue_window_open("not-a-window")

    assert shutdown_command("win32") == ["shutdown", "/s", "/t", "0"]
    assert shutdown_command("darwin")[:2] == ["osascript", "-e"]
    linux = shutdown_command("linux")
    assert linux[0] in ("systemctl", "shutdown")

    seen = []

    def ok_runner(command, check=False):
        seen.append(command)
        return subprocess.CompletedProcess(command, 0)

    result = shutdown_computer("win32", runner=ok_runner)
    assert result["ok"] is True and seen == [["shutdown", "/s", "/t", "0"]]

    def bad_runner(command, check=False):
        raise OSError("no power")

    failed = shutdown_computer("linux", runner=bad_runner)
    assert failed["ok"] is False and "no power" in failed["error"]


def test_cli_queue_run_parallel_retry_window_and_shutdown(tmp_path, monkeypatch, capsys):
    qfile = tmp_path / "queue.json"
    common = ["--file", str(qfile), "--no-config"]
    assert main(["queue", "add", "https://e.com/1", "https://e.com/2", "--rate-limit", "1M", *common]) == 0
    items = DownloadQueue(qfile).items()
    assert all(item["kwargs"]["rate_limit"] == "1M" for item in items)
    capsys.readouterr()

    from mediavault import cli as cli_mod

    downloaders = []

    def fake_make(args, config):
        dl = _FlakyDownloader(tmp_path, fail_urls={"https://e.com/1"}, fail_times=1)
        downloaders.append(dl)
        return dl

    monkeypatch.setattr(cli_mod, "_make_downloader", fake_make)
    # Closed window: nothing runs.
    assert main(["queue", "run", "--window", "23:00-06:00 UTC", *common]) == 0
    out = capsys.readouterr().out
    assert "Outside the queue time window" in out
    assert all(item["status"] == "pending" for item in DownloadQueue(qfile).items())

    assert main(["queue", "run", "-j", "2", "--max-attempts", "2", *common]) == 0
    capsys.readouterr()
    items = DownloadQueue(qfile).items()
    assert all(item["status"] == "ok" for item in items)
    retried = next(item for item in items if item["url"] == "https://e.com/1")
    assert retried["attempts"] == 2

    # Shutdown is called only after a successful run with results.
    calls = []

    def fake_shutdown(platform=None, runner=None):
        calls.append(True)
        return {"ok": True, "command": ["fake"]}

    import mediavault.queue as queue_mod

    monkeypatch.setattr(queue_mod, "shutdown_computer", fake_shutdown)
    assert main(["queue", "add", "https://e.com/3", *common]) == 0
    capsys.readouterr()
    assert main(["queue", "run", "--shutdown", *common]) == 0
    assert calls == [True]


def _json_call(url, payload=None, headers=None, method=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    if method:
        request.get_method = lambda: method
    with urlopen(request, timeout=10) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def test_server_queue_speed_limit_and_parallel_payload(tmp_path):
    from mediavault.server import create_server

    calls = {}

    class FakeDownloader:
        def download(self, url, media_type=MediaType.VIDEO, **kwargs):
            calls[url] = kwargs
            return DownloadResult(url=url, ok=True, path=tmp_path / "x.mp4", media_type=media_type)

    server = create_server(
        "127.0.0.1",
        0,
        downloader=FakeDownloader(),
        downloader_factory=lambda: FakeDownloader(),
        config_path=str(tmp_path / "cfg.json"),
        db_path=str(tmp_path / "mvd.db"),
        api_key="secret",
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    headers = {"X-API-Key": "secret"}
    try:
        _status, added = _json_call(
            base + "/api/queue/add",
            {"urls": ["https://e.com/1", "https://e.com/2"], "speed_limit": "2M"},
            headers,
        )
        assert added["items"][0]["kwargs"]["rate_limit"] == "2M"
        _status, run = _json_call(
            base + "/api/queue/run", {"concurrency": 2, "max_attempts": 2}, headers
        )
        assert run["ok"] and len(run["results"]) == 2 and all(r["ok"] for r in run["results"])
        assert calls["https://e.com/1"].get("ratelimit") == "2M"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
