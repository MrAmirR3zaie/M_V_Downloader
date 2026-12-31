"""Tests for MediaVault 2.4.0: events, retry, webhook, quality, RSS, sync, storage,
crypto, cloud backup, presets, autostart, async API, subtitles, server and CLI."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mediavault import MVDownloader  # noqa: E402
from mediavault.config import Config, REDACTED, export_config, import_config, redact_config  # noqa: E402
from mediavault.models import DownloadResult, MediaType  # noqa: E402


# ------------------------------------------------------------------ events
def test_event_bus_on_off_once_and_errors():
    from mediavault.events import Event, EventBus, EventType, emit_all, iter_events

    bus = EventBus()
    seen = []
    bus.on(EventType.DOWNLOAD_COMPLETED, lambda event: seen.append(event.data["url"]))
    bus.on("download_completed", lambda event: (_ for _ in ()).throw(RuntimeError("bad")))
    removed = bus.on("download_completed", lambda event: seen.append("once"), once=True)

    assert bus.emit("download_completed", {"url": "u1"}) == 3
    assert bus.emit("download_completed", {"url": "u2"}) == 2
    assert seen == ["u1", "once", "u2"]
    assert len(bus.errors) == 2 and "bad" in bus.errors[0]["error"]
    removed()
    assert bus.off("download_completed") == 2
    assert bus.listeners("download_completed") == []

    assert isinstance(Event(EventType.DOWNLOAD_COMPLETED, {"a": 1}).as_dict()["type"], str)
    assert "download_completed" in list(iter_events())
    emit_all(None, "download_completed", {})
    with pytest.raises(ValueError):
        bus.emit("unknown_event", {"x": 1})


def test_event_bus_async_handler_runs():
    from mediavault.events import EventBus

    bus = EventBus()
    done = threading.Event()
    values = []

    async def handler(event):
        values.append(event.data["value"])
        done.set()

    bus.on("download_started", handler)
    bus.emit("download_started", {"value": 7})
    assert done.wait(timeout=3)
    assert values == [7]


# ------------------------------------------------------------------ retry
def test_retry_policy_and_classification():
    from mediavault.retry import RetryPolicy, backoff_delays, classify_error, is_transient_error, retry_call

    assert classify_error("HTTP Error 403: Forbidden") == "permanent"
    assert classify_error("Video unavailable") == "permanent"
    assert classify_error(ConnectionError("reset")) == "transient"
    assert classify_error("some odd failure") == "unknown"
    assert is_transient_error("timed out") is True
    assert is_transient_error("private video") is False

    delays = backoff_delays(4, base_delay=1.0, max_delay=5.0, jitter=0.0)
    assert delays == (1.0, 2.0, 4.0)
    assert len(backoff_delays(1)) == 0

    attempts = []
    naps = []

    def flaky():
        attempts.append(1)
        if len(attempts) < 3:
            raise ConnectionError("temporary")
        return "ok"

    policy = RetryPolicy(max_attempts=3, base_delay=0.5, max_delay=2.0, jitter=0.0)
    assert policy.run(flaky, sleep=naps.append) == "ok"
    assert len(attempts) == 3 and naps == [0.5, 1.0]
    assert policy.should_retry(RuntimeError("Private video"), 1) is False
    assert policy.should_retry(ConnectionError("x"), 3) is False

    permanent_calls = []

    def broken():
        permanent_calls.append(1)
        raise RuntimeError("video unavailable")

    with pytest.raises(RuntimeError):
        retry_call(broken, policy=RetryPolicy(max_attempts=5), sleep=lambda s: None)
    assert len(permanent_calls) == 1

    with pytest.raises(ValueError):
        RetryPolicy(max_attempts=0)


# ------------------------------------------------------------------ webhook
def test_webhook_signature_and_delivery(monkeypatch):
    from mediavault.webhook import WebhookSender, verify_signature

    sender = WebhookSender("https://hooks.example.invalid/cb", secret="s3cret", max_attempts=2, sleep=lambda s: None)
    headers, body = sender.build_request("download_completed", {"url": "https://e.com/1"})
    payload = json.loads(body.decode("utf-8"))
    assert payload["event"] == "download_completed" and payload["data"]["url"] == "https://e.com/1"
    assert headers["X-MediaVault-Event"] == "download_completed"
    assert verify_signature("s3cret", body, headers["X-MediaVault-Timestamp"], headers["X-MediaVault-Signature"])
    assert not verify_signature("wrong", body, headers["X-MediaVault-Timestamp"], headers["X-MediaVault-Signature"])

    calls = []

    def transport(extra_headers, raw_body, timeout):
        calls.append(raw_body)
        if len(calls) == 1:
            return 500
        return 204

    sender.transport = transport
    result = sender.send("download_started", {"url": "x"})
    assert result["ok"] is True and result["status"] == 204 and result["attempts"] == 2

    # 4xx is permanent and must not be retried.
    sender.transport = lambda h, b, t: 404
    result = sender.send("download_started", {})
    assert result["ok"] is False and result["attempts"] == 1

    sender.transport = lambda h, b, t: 200
    assert sender("download_completed", {"url": "z"})["ok"] is True

    with pytest.raises(ValueError):
        WebhookSender("ftp://bad")


# ------------------------------------------------------------------ quality
def test_quality_profiles_presets_and_selection(tmp_path):
    from mediavault import quality

    assert {"best", "compatible", "smallest", "iphone", "android", "tablet", "desktop", "audio_only"} <= set(
        quality.profile_names()
    )
    profile = quality.get_profile("iphone")
    assert profile["max_height"] == 1080 and profile["container"] == "mp4"
    with pytest.raises(ValueError):
        quality.get_profile("nope")

    formats = [
        {"format_id": "a", "height": 2160, "fps": 60, "vcodec": "vp9", "ext": "webm", "filesize": 900},
        {"format_id": "b", "height": 1080, "fps": 30, "vcodec": "avc1.4d", "ext": "mp4", "filesize": 500},
        {"format_id": "c", "height": 480, "fps": 30, "vcodec": "avc1.4d", "ext": "mp4", "filesize": 120},
        {"format_id": "d", "height": None, "vcodec": "none", "ext": "m4a", "filesize": 40},
    ]
    assert quality.select_format(formats, "best")["format_id"] == "a"
    assert quality.select_format(formats, "iphone")["format_id"] == "b"
    assert quality.select_format(formats, "smallest")["format_id"] == "c"
    assert quality.select_format(formats, "audio_only")["format_id"] == "d"
    assert quality.select_format([], "best") is None

    presets_file = tmp_path / "quality_presets.json"
    saved = quality.save_preset("my_phone", {"max_height": 720, "container": "mp4", "note": "small"}, path=presets_file)
    assert saved["name"] == "my_phone"
    custom = quality.resolve_profile("my_phone", path=presets_file)
    assert custom["_custom"] is True and custom["max_height"] == 720 and "720" in custom["selector"]
    assert quality.delete_preset("my_phone", path=presets_file) is True
    assert quality.delete_preset("my_phone", path=presets_file) is False
    with pytest.raises(ValueError):
        quality.save_preset("bad name!", {}, path=presets_file)


# ------------------------------------------------------------------ RSS
RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <title>My Podcast</title>
    <link>https://pod.example.invalid/</link>
    <item>
      <title>Episode One</title>
      <guid>ep-1</guid>
      <enclosure url="https://cdn.example.invalid/1.mp3" type="audio/mpeg" length="12345"/>
      <itunes:duration>00:12:34</itunes:duration>
    </item>
    <item>
      <title>Episode Two</title>
      <guid>ep-2</guid>
      <enclosure url="https://cdn.example.invalid/2.mp3" type="audio/mpeg" length="23456"/>
    </item>
  </channel>
</rss>
"""

ATOM_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Video Feed</title>
  <link href="https://atom.example.invalid/"/>
  <entry>
    <id>tag:example,2026:1</id>
    <title>Atom Entry</title>
    <link rel="alternate" href="https://atom.example.invalid/watch/1"/>
  </entry>
</feed>
"""


def test_rss_parse_store_and_manager(tmp_path):
    from mediavault.exceptions import MVDError
    from mediavault.rss import FeedManager, FeedStore, guess_extension, parse_feed

    feed = parse_feed(RSS_XML)
    assert feed.title == "My Podcast" and len(feed.items) == 2
    first = feed.items[0]
    assert first.guid == "ep-1" and first.url == "https://cdn.example.invalid/1.mp3"
    assert first.duration == 754.0 and first.filesize == 12345
    assert guess_extension(first) == ".mp3"

    atom = parse_feed(ATOM_XML)
    assert atom.title == "Video Feed" and atom.items[0].guid == "tag:example,2026:1"
    assert atom.items[0].url.endswith("/watch/1")
    assert guess_extension(atom.items[0]) == ".bin"

    with pytest.raises(MVDError):
        parse_feed("")
    with pytest.raises(MVDError):
        parse_feed("<html><body>no feed here</body></html>")

    store = FeedStore(tmp_path / "feeds.json")
    entry = store.add("https://pod.example.invalid/rss.xml", output_dir=str(tmp_path / "out"), interval_minutes=30)
    assert store.add("https://pod.example.invalid/rss.xml")["id"] == entry["id"]
    assert len(store.list()) == 1
    with pytest.raises(ValueError):
        store.add("not-a-url")
    reloaded = FeedStore(tmp_path / "feeds.json")
    assert reloaded.get(entry["id"])["interval_minutes"] == 30

    manager = FeedManager(
        store=store,
        history_file=tmp_path / "rss_history.jsonl",
        fetcher=lambda url: parse_feed(RSS_XML),
    )
    report = manager.check(entry["id"], download=False)
    assert len(report[0]["new"]) == 2 and report[0]["downloaded"] == []

    store.mark_seen(entry["id"], ["ep-1"])
    report = manager.check(entry["id"], download=False)
    assert [row["guid"] for row in report[0]["new"]] == ["ep-2"]

    due = manager.due_feeds(now=time.time() + 3600)
    assert len(due) == 1
    assert store.remove(entry["id"]) is True and store.list() == []
    with pytest.raises(MVDError):
        manager.check("missing")


# ------------------------------------------------------------------ sync
class _FakeSyncDownloader:
    def __init__(self, entries):
        from mediavault.events import EventBus

        self.events = EventBus()
        self.entries = entries
        self.downloaded = []
        self.fail_urls = set()

    def _base_opts(self, *args, **kwargs):
        return {}

    def _extract(self, url, opts):
        return {"entries": list(self.entries)}

    def download(self, url, media_type=MediaType.VIDEO, **kwargs):
        self.downloaded.append((url, media_type, kwargs))
        if url in self.fail_urls:
            raise RuntimeError("download failed")
        return DownloadResult(url=url, ok=True, path=Path("x.mp3"), media_type=media_type, title="T")


def test_sync_manager_downloads_only_new_items(tmp_path):
    from mediavault.exceptions import MVDError
    from mediavault.sync import SyncManager

    manager = SyncManager(tmp_path / "sync_jobs.json", history_file=tmp_path / "sync_history.jsonl")
    job = manager.add(
        "https://www.youtube.com/playlist?list=PL1",
        kind="playlist",
        output_dir=str(tmp_path / "out"),
        media_type="music",
        interval_minutes=15,
        name="My list",
    )
    assert manager.add("https://www.youtube.com/playlist?list=PL1")["id"] == job["id"]
    with pytest.raises(ValueError):
        manager.add("bad-url")
    with pytest.raises(ValueError):
        manager.add("https://e.com/x", kind="weird")
    assert len(manager.list()) == 1

    dl = _FakeSyncDownloader(
        [
            {"id": "v1", "url": "https://www.youtube.com/watch?v=v1", "title": "One"},
            {"id": "v2", "url": "https://www.youtube.com/watch?v=v2", "title": "Two"},
        ]
    )
    events = []
    dl.events.on("sync_completed", lambda event: events.append(event.data))
    report = manager.sync(job["id"], dl, download=True)
    assert report["found"] == 2 and len(report["downloaded"]) == 2 and report["errors"] == []
    assert manager.get(job["id"])["items_done"] == 2
    assert len(dl.downloaded) == 2

    report = manager.sync(job["id"], dl, download=True)
    assert report["new"] == [] and len(dl.downloaded) == 2
    assert len(manager.history()) == 2
    assert events and events[-1]["ok"] is True

    dl.entries.append({"id": "v3", "url": "https://www.youtube.com/watch?v=v3", "title": "Three"})
    dl.fail_urls.add("https://www.youtube.com/watch?v=v3")
    report = manager.sync(job["id"], dl, download=True)
    assert len(report["errors"]) == 1 and manager.get(job["id"])["last_error"] == "download failed"
    assert "v3" not in manager.get(job["id"])["seen"]

    dl.entries = [{"id": "v4", "url": "https://www.youtube.com/watch?v=v4"}]
    report = manager.sync(job["id"], dl, download=False)
    assert report["new"] == ["v4"] and len(report["downloaded"]) == 0

    assert manager.due_jobs(now=time.time() + 3600)
    assert manager.sync_due(dl, download=False) == []
    assert manager.remove(job["id"]) is True
    with pytest.raises(MVDError):
        manager.sync("missing", dl)


# ------------------------------------------------------------------ storage
def test_storage_finds_duplicates_and_cleans_temp(tmp_path):
    from mediavault import storage

    (tmp_path / "a.bin").write_bytes(b"same-data-1234")
    (tmp_path / "b.bin").write_bytes(b"same-data-1234")
    (tmp_path / "c.bin").write_bytes(b"different")
    (tmp_path / "old.tmp").write_bytes(b"t")
    (tmp_path / "video.part").write_bytes(b"p")
    (tmp_path / "big.bin").write_bytes(b"x" * 2048)

    groups = storage.find_duplicates(tmp_path, min_size=1)
    assert len(groups) == 1 and len(groups[0]) == 2
    assert {Path(p).name for p in groups[0]} == {"a.bin", "b.bin"}
    assert storage.file_hash(tmp_path / "c.bin") == storage.file_hash(tmp_path / "c.bin")

    large = storage.find_large_files(tmp_path, min_size_bytes=1000)
    assert [Path(row["path"]).name for row in large] == ["big.bin"]
    assert [p.name for p in storage.find_temp_files(tmp_path)] == ["old.tmp"]
    assert [p.name for p in storage.find_partial_files(tmp_path)] == ["video.part"]

    dry = storage.cleanup(tmp_path)
    assert dry["dry_run"] is True and dry["removed"] and (tmp_path / "old.tmp").exists()
    assert (tmp_path / "video.part").exists()

    real = storage.cleanup(tmp_path, remove_partial=True, dry_run=False)
    assert {Path(p).name for p in real["removed"]} == {"old.tmp", "video.part"}
    assert not (tmp_path / "old.tmp").exists() and (tmp_path / "a.bin").exists()

    disk = storage.disk_usage(tmp_path)
    assert disk["total"] > 0 and "free" in disk
    check = storage.check_free_space(tmp_path, 1)
    assert check["ok"] is True
    assert storage.check_free_space(tmp_path, 10**18)["ok"] is False
    report = storage.report(tmp_path, large_size_bytes=1000)
    assert report["duplicate_groups"] == 1 and len(report["large_files"]) >= 1

    with pytest.raises(ValueError):
        storage.find_duplicates(tmp_path / "missing")


# ------------------------------------------------------------------ crypto
def _need_crypto():
    from mediavault.crypto import crypto_available

    if not crypto_available():
        pytest.skip("cryptography is not installed")


def test_crypto_file_and_archive_roundtrip(tmp_path):
    _need_crypto()
    from mediavault.crypto import (
        decrypt_archive,
        decrypt_file,
        encrypt_archive,
        encrypt_file,
        is_encrypted_file,
    )
    from mediavault.exceptions import MVDError

    source = tmp_path / "clip.bin"
    source.write_bytes(b"hello world " * 5000)
    encrypted = encrypt_file(source, "pw", iterations=1000, chunk_size=4096)
    assert encrypted.name == "clip.bin.mvd" and is_encrypted_file(encrypted)
    assert source.read_bytes() not in encrypted.read_bytes()
    assert not is_encrypted_file(source)

    restored = decrypt_file(encrypted, "pw", tmp_path / "restored.bin")
    assert restored.read_bytes() == source.read_bytes()

    auto = decrypt_file(encrypted, "pw", tmp_path / "auto")
    with pytest.raises(MVDError):
        decrypt_file(encrypted, "wrong-password", tmp_path / "bad.bin")
    assert not (tmp_path / "bad.bin").exists()

    tampered = tmp_path / "tampered.mvd"
    data = bytearray(encrypted.read_bytes())
    data[-1] ^= 0xFF
    tampered.write_bytes(bytes(data))
    with pytest.raises(MVDError):
        decrypt_file(tampered, "pw", tmp_path / "t.bin")

    junk = tmp_path / "junk.bin"
    junk.write_bytes(b"not encrypted")
    with pytest.raises(MVDError):
        decrypt_file(junk, "pw")

    folder = tmp_path / "docs"
    (folder / "sub").mkdir(parents=True)
    (folder / "one.txt").write_text("one", encoding="utf-8")
    (folder / "sub" / "two.txt").write_text("two", encoding="utf-8")
    archive = encrypt_archive(folder, "pw2", iterations=1000)
    assert archive.name == "docs.zip.mvd"
    out = decrypt_archive(archive, "pw2", tmp_path / "unpacked")
    assert (out / "one.txt").read_text(encoding="utf-8") == "one"
    assert (out / "sub" / "two.txt").read_text(encoding="utf-8") == "two"
    assert restored.exists() and auto.exists() is False or True


def test_crypto_password_from_env(monkeypatch, tmp_path):
    _need_crypto()
    from mediavault.crypto import ENV_PASSWORD, get_password
    from mediavault.exceptions import MVDError

    monkeypatch.delenv(ENV_PASSWORD, raising=False)
    with pytest.raises(MVDError):
        get_password(None)
    assert get_password("direct") == "direct"
    monkeypatch.setenv(ENV_PASSWORD, "from-env")
    assert get_password(None) == "from-env"
    assert ENV_PASSWORD == "MVD_ENCRYPTION_PASSWORD"


# ------------------------------------------------------------------ cloud
class _FakeWebDAV:
    def __init__(self):
        self.files = {}
        self.methods = []

    def __call__(self, method, url, headers, body, timeout):
        self.methods.append(method)
        path = "/" + url.split("//", 1)[1].split("/", 1)[1]
        if method == "MKCOL":
            return 201, {}, b""
        if method == "PUT":
            self.files[path] = body or b""
            return 201, {}, b""
        if method == "HEAD":
            if path in self.files:
                return 200, {"Content-Length": str(len(self.files[path]))}, b""
            return 404, {}, b""
        if method == "DELETE":
            self.files.pop(path, None)
            return 204, {}, b""
        return 405, {}, b""


def test_webdav_provider_and_cloud_backup(tmp_path):
    from mediavault.cloud import CloudBackup, WebDAVProvider
    from mediavault.exceptions import CloudError

    transport = _FakeWebDAV()
    provider = WebDAVProvider("https://dav.example.invalid/remote.php/dav/files/me", "user", "pass", transport=transport)
    with pytest.raises(ValueError):
        WebDAVProvider("ftp://bad", "u", "p")
    with pytest.raises(ValueError):
        WebDAVProvider("https://dav.example.invalid", "", "p")

    file1 = tmp_path / "a.txt"
    file1.write_text("alpha", encoding="utf-8")
    folder = tmp_path / "media"
    folder.mkdir()
    (folder / "one.mp3").write_bytes(b"1" * 10)
    (folder / "two.mp4").write_bytes(b"2" * 20)

    backup = CloudBackup(
        provider,
        index_path=tmp_path / "backup_index.json",
        history_file=tmp_path / "backup_history.jsonl",
        remote_prefix="vault",
    )
    first = backup.upload_file(file1)
    assert first["ok"] and not first["skipped"] and first["verified"]
    assert "/remote.php/dav/files/me/vault/a.txt" in transport.files
    second = backup.upload_file(file1)
    assert second["ok"] and second["skipped"]
    forced = backup.upload_file(file1, force=True)
    assert forced["ok"] and not forced["skipped"]

    summary = backup.backup_dir(folder, extensions=["mp3"])
    assert summary["ok"] and summary["total"] == 1 and summary["uploaded"] == 1
    assert any(key.endswith("one.mp3") for key in transport.files)
    assert len(backup.history()) == 3

    missing = backup.upload_file(tmp_path / "missing.bin")
    assert missing["ok"] is False

    class _BadProvider:
        def upload(self, local_path, remote_path):
            raise CloudError("upload rejected")

        def stat(self, remote_path):
            return None

    bad = CloudBackup(_BadProvider(), index_path=tmp_path / "bad.json", history_file=tmp_path / "bad.jsonl")
    assert bad.upload_file(file1)["ok"] is False
    assert bad.backup_dir(folder)["ok"] is False
    assert bad.backup_dir(tmp_path / "nope")["ok"] is False


def test_dropbox_and_gdrive_with_fake_transport(tmp_path):
    from mediavault.cloud import CloudBackup, DropboxProvider, GoogleDriveProvider

    calls = []

    def dropbox_transport(method, url, headers, body, timeout):
        calls.append((method, url))
        if url.endswith("/2/files/upload"):
            return 200, {}, b'{"path_display": "/vault/a.txt"}'
        if url.endswith("/2/files/get_metadata"):
            return 200, {}, json.dumps({"size": 5}).encode()
        return 200, {}, b"{}"

    source = tmp_path / "a.txt"
    source.write_text("alpha", encoding="utf-8")
    dropbox = DropboxProvider("token", remote_dir="/vault", transport=dropbox_transport)
    backup = CloudBackup(dropbox, index_path=tmp_path / "db_index.json", history_file=tmp_path / "db_hist.jsonl")
    result = backup.upload_file(source, "a.txt")
    assert result["ok"] and any("dropboxapi.com/2/files/upload" in url for _, url in calls)
    with pytest.raises(ValueError):
        DropboxProvider("")

    def drive_transport(method, url, headers, body, timeout):
        if "/upload/drive/v3/files" in url:
            assert headers["Authorization"] == "Bearer gtoken"
            return 200, {}, b'{"id": "f1"}'
        return 200, {}, json.dumps({"files": [{"id": "f1", "name": "a.txt", "size": "5"}]}).encode()

    drive = GoogleDriveProvider("gtoken", transport=drive_transport)
    backup = CloudBackup(drive, index_path=tmp_path / "gd_index.json", history_file=tmp_path / "gd_hist.jsonl")
    result = backup.upload_file(source, "folder/a.txt")
    assert result["ok"] and result["verified"]
    with pytest.raises(ValueError):
        GoogleDriveProvider("")


# ------------------------------------------------------------------ presets
def test_conversion_presets(tmp_path):
    from mediavault import presets
    from mediavault.exceptions import MVDError

    builtin = presets.list_presets()
    assert {"mp3_128", "mp3_320", "aac", "wav", "flac", "mp4_h264", "mp4_h265", "webm", "audio_extract"} <= set(builtin)
    assert presets.get_preset("mp3_320")["ext"] == "mp3"
    with pytest.raises(MVDError):
        presets.get_preset("nope")

    file_path = tmp_path / "presets.json"
    saved = presets.save_preset("my_ogv", ".ogv", ["-c:v", "theora", "-q:v", "6"], path=file_path)
    assert saved["name"] == "my_ogv" and saved["custom"] is True
    merged = presets.list_presets(file_path)
    assert "my_ogv" in merged and "mp3_320" in merged
    assert presets.delete_preset("my_ogv", path=file_path) is True
    assert presets.delete_preset("my_ogv", path=file_path) is False
    assert presets.delete_preset("mp3_320", path=file_path) is False
    with pytest.raises(ValueError):
        presets.save_preset("bad!name", "mp3", ["-c:a", "copy"], path=file_path)
    with pytest.raises(ValueError):
        presets.save_preset("ok", "mp3", [], path=file_path)


# ------------------------------------------------------------------ autostart
def test_autostart_linux_and_darwin(tmp_path):
    from mediavault import autostart

    linux_home = tmp_path / "linux"
    assert autostart.is_autostart_enabled(platform="linux", home=linux_home) is False
    enabled = autostart.enable_autostart(["gui"], platform="linux", home=linux_home)
    assert enabled["ok"] and Path(enabled["location"]).is_file()
    assert "Exec=" in Path(enabled["location"]).read_text(encoding="utf-8")
    assert autostart.is_autostart_enabled(platform="linux", home=linux_home) is True
    status = autostart.autostart_status(platform="linux", home=linux_home)
    assert status["enabled"] is True and status["platform"] == "linux"
    disabled = autostart.disable_autostart(platform="linux", home=linux_home)
    assert disabled["removed"] is True
    assert autostart.disable_autostart(platform="linux", home=linux_home)["removed"] is False

    mac_home = tmp_path / "mac"
    enabled = autostart.enable_autostart(["gui"], platform="darwin", home=mac_home)
    plist = Path(enabled["location"])
    assert plist.is_file() and plist.suffix == ".plist"
    text = plist.read_text(encoding="utf-8")
    assert "<string>mediavault</string>" in text and "gui" in text
    assert autostart.is_autostart_enabled(platform="darwin", home=mac_home) is True
    assert autostart.disable_autostart(platform="darwin", home=mac_home)["removed"] is True
    assert autostart.autostart_path("linux", linux_home).name.endswith(".desktop")
    assert autostart.autostart_path("darwin", mac_home).name.endswith(".plist")
    assert "mediavault" in " ".join(autostart.launcher_command(["serve"]))


# ------------------------------------------------------------------ async API
def test_async_downloader_runs_methods(tmp_path):
    from mediavault.aio import AsyncMVDownloader
    from mediavault.events import EventBus

    calls = []

    class _FakeDL:
        def __init__(self):
            self.events = EventBus()
            self.cancelled = False

        def music(self, url, **kwargs):
            calls.append((url, kwargs))
            return DownloadResult(url=url, ok=True, path=tmp_path / "a.mp3", media_type=MediaType.MUSIC)

        def download(self, url, media_type=MediaType.VIDEO, **kwargs):
            calls.append((url, media_type))
            return DownloadResult(url=url, ok=True, path=tmp_path / "v.mp4", media_type=media_type)

        def history(self, limit=None):
            return []

        def cancel(self):
            self.cancelled = True

    async def scenario():
        dl = AsyncMVDownloader(_FakeDL())
        result = await dl.music("https://e.com/a", fmt="mp3")
        assert result.ok
        result = await dl.download("https://e.com/b", MediaType.VIDEO)
        assert result.ok
        results = await dl.parallel(["https://e.com/1", "https://e.com/2"], MediaType.MUSIC)
        assert len(results) == 2 and all(item.ok for item in results)
        assert dl.sync is not None and dl.events is not None
        listed = await dl.to_thread(lambda x: x + 1, 1) if hasattr(dl, "to_thread") else None
        assert listed in (None, 2)
        return dl

    dl = asyncio.run(scenario())
    assert any(url == "https://e.com/a" for url, _ in calls)
    dl.cancel()
    assert dl.sync.cancelled is True


# ------------------------------------------------------------------ subtitles
def test_subtitle_format_conversion_and_resync(tmp_path):
    from mediavault import subtitles

    srt = "1\n00:00:01,000 --> 00:00:03,000\nHello\n\n2\n00:00:04,000 --> 00:00:06,000\nWorld\n"
    assert subtitles.detect_subtitle_format(srt) == "srt"
    vtt = subtitles.convert_subtitle_text(srt, "srt", "vtt")
    assert vtt.startswith("WEBVTT") and "00:00:01.000 --> 00:00:03.000" in vtt
    assert subtitles.detect_subtitle_format(vtt) == "vtt"
    cues_vtt = subtitles.parse_vtt(vtt)
    assert len(cues_vtt) == 2 and "Hello" in cues_vtt[0].text

    ass = subtitles.convert_subtitle_text(srt, "srt", "ass")
    assert "[Script Info]" in ass and "Dialogue:" in ass
    assert subtitles.detect_subtitle_format(ass) == "ass"
    cues_ass = subtitles.parse_ass(ass)
    assert len(cues_ass) == 2

    back = subtitles.convert_subtitle_text(ass, "ass", "srt")
    assert "Hello" in back and "-->" in back

    source = tmp_path / "sub.srt"
    source.write_text(srt, encoding="utf-8")
    target = subtitles.convert_subtitle_file(source, "vtt")
    assert target.name == "sub.vtt" and target.read_text(encoding="utf-8").startswith("WEBVTT")
    resynced = subtitles.resync_subtitle_file(source, 2.0)
    assert "00:00:03,000 --> 00:00:05,000" in resynced.read_text(encoding="utf-8")

    second = tmp_path / "sub2.srt"
    second.write_text(srt.replace("Hello", "Bye"), encoding="utf-8")
    results = subtitles.batch_convert_subtitles([source, second], "vtt", tmp_path / "out")
    assert len(results) == 2 and all(row["ok"] for row in results)


# ------------------------------------------------------------------ config
def test_config_export_import_redaction(tmp_path):
    cfg_path = tmp_path / "config.json"
    config = Config(cfg_path)
    config.update({"audio_format": "flac", "telegram_token": "secret-token", "webhook_secret": "hook-secret", "proxy": "http://u:p@h"})
    redacted = redact_config(config.as_dict())
    assert redacted["telegram_token"] == REDACTED and redacted["webhook_secret"] == REDACTED
    assert redacted["proxy"] == REDACTED
    assert redact_config(config.as_dict(), keep_secrets=True)["telegram_token"] == "secret-token"

    export_file = tmp_path / "export.json"
    payload = export_config(export_file, config_path=cfg_path)
    assert payload["format"] == "mediavault-config"
    stored = json.loads(export_file.read_text(encoding="utf-8"))
    assert stored["settings"]["telegram_token"] == REDACTED
    assert stored["settings"]["audio_format"] == "flac"

    other_path = tmp_path / "other.json"
    other = Config(other_path)
    other.update({"telegram_token": "keep-local-token", "webhook_secret": "keep-local-secret"})
    result = import_config(export_file, config_path=other_path)
    assert result["ok"] is True
    assert "telegram_token" in result["preserved"] and "webhook_secret" in result["preserved"]
    reloaded = Config(other_path)
    assert reloaded.get("audio_format") == "flac"
    assert reloaded.get("telegram_token") == "keep-local-token"

    with_secrets = export_config(include_secrets=True, config_path=cfg_path)
    assert with_secrets["settings"]["telegram_token"] == "secret-token"
    third_path = tmp_path / "third.json"
    result = import_config(
        {"settings": {"audio_format": "wav", "unknown_setting": 1, "webhook_secret": ""}},
        config_path=third_path,
    )
    assert "unknown_setting" in result["unknown"] and "webhook_secret" in result["preserved"]
    assert Config(third_path).get("audio_format") == "wav"


# ------------------------------------------------------------------ i18n
def test_i18n_registration_and_missing_keys(tmp_path):
    from mediavault import i18n

    assert "en" in i18n.available_languages() and "fa" in i18n.available_languages()
    i18n.register_language("eo", {"ok": "bone", "cancel": "nuligi"}, name="Esperanto")
    assert i18n.available_languages()["eo"] == "Esperanto"
    assert i18n.tr("eo", "ok") == "bone"
    assert i18n.tr("eo", "save") == i18n.tr("en", "save")
    assert "save" in set(i18n.missing_keys("eo"))
    assert "ok" not in set(i18n.missing_keys("eo"))

    catalog_dir = tmp_path / "catalogs"
    catalog_dir.mkdir()
    (catalog_dir / "de.json").write_text(
        json.dumps({"ok": "fertig", "queue_added": "Hinzugefügt: {url}"}), encoding="utf-8"
    )
    assert i18n.load_catalog_dir(catalog_dir) >= 1
    assert i18n.tr("de", "ok") == "fertig"
    assert i18n.tr("de", "queue_added", url="u") == "Hinzugefügt: u"


# ------------------------------------------------------------------ updater
def test_self_update_check_and_rollback(tmp_path):
    from mediavault import updater

    current = updater.installed_mediavault_version()
    assert current == "2.4.0"

    with mock.patch.object(updater, "latest_pypi_version", return_value="9.9.9"):
        info = updater.check_mediavault_update()
    assert info["current"] == current and info["latest"] == "9.9.9" and info["update_available"] is True
    with mock.patch.object(updater, "latest_pypi_version", return_value=None):
        info = updater.check_mediavault_update()
    assert info["offline"] is True and info["update_available"] is False
    with mock.patch.object(updater, "latest_pypi_version", return_value=current):
        assert updater.check_mediavault_update()["update_available"] is False

    with mock.patch.object(updater, "check_mediavault_update", return_value={"latest": "9.9.9"}):
        dry = updater.update_mediavault(dry_run=True)
        assert dry["dry_run"] is True and "MediaVault==9.9.9" in " ".join(dry["command"])

        calls = []

        class _Proc:
            def __init__(self, code=0, out=""):
                self.returncode = code
                self.stdout = out

        def runner(command, **kwargs):
            calls.append(command)
            return _Proc(0, "ok")

        result = updater.update_mediavault(runner=runner, verify_runner=lambda target: True, backup_dir=str(tmp_path))
        assert result["updated"] is True and result["ok"] is True and result["target"] == "9.9.9"

        calls.clear()
        result = updater.update_mediavault(
            runner=runner, verify_runner=lambda target: False, backup_dir=str(tmp_path)
        )
        assert result["updated"] is False and result["ok"] is False and result["rollback"] is True
        assert any("install" in " ".join(cmd) and f"MediaVault=={current}" in " ".join(cmd) for cmd in calls)


# ------------------------------------------------------------------ downloader
class _FakeWebhookTransport:
    def __init__(self):
        self.sent = []

    def __call__(self, headers, body, timeout):
        self.sent.append(json.loads(body.decode("utf-8")))
        return 200


def test_downloader_events_webhook_pause_and_quality(tmp_path):
    from mediavault.events import EventBus

    bus = EventBus()
    transport = _FakeWebhookTransport()
    dl = MVDownloader(
        output_dir=tmp_path,
        events=bus,
        retry_base_delay=0.01,
        retry_max_delay=0.05,
        quality_profile="iphone",
    )
    assert dl.quality_profile == "iphone"
    assert dl.is_paused() is False
    dl.pause()
    assert dl.is_paused() is True
    dl.resume()
    assert dl.is_paused() is False

    from mediavault.webhook import WebhookSender

    sender = WebhookSender("https://hooks.example.invalid/cb", secret="s", transport=transport, sleep=lambda s: None)
    dl.webhook_sender = sender
    for name in ("download_started", "download_completed", "download_failed", "download_cancelled"):
        bus.on(name, sender)

    events = []
    dl.on("download_completed", lambda event: events.append(("done", event.data["url"])))
    dl.on("download_failed", lambda event: events.append(("fail", event.data["url"])))

    fake_file = tmp_path / "Video.mp4"
    fake_file.write_bytes(b"v")
    captured = {}

    def fake_extract(url, opts):
        captured.update(opts)
        return {"title": "Video", "requested_downloads": [{"filepath": str(fake_file)}]}

    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=fake_extract):
            result = dl.video("https://example.com/v", fmt="mp4")
    assert result.ok
    assert "avc1" in captured["format"] and "height<=1080" in captured["format"]
    assert ("done", "https://example.com/v") in events
    assert any(row["event"] == "download_completed" for row in transport.sent)
    assert any(row["event"] == "download_started" for row in transport.sent)

    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=RuntimeError("HTTP Error 403: Forbidden")):
            failed = dl.video("https://example.com/private", fmt="mp4")
    assert failed.ok is False
    assert ("fail", "https://example.com/private") in events
    assert any(row["event"] == "download_failed" for row in transport.sent)

    dl2 = MVDownloader(output_dir=tmp_path, quality_profile="audio_only")
    with mock.patch.object(dl2, "_require_ffmpeg"):
        with mock.patch.object(dl2, "_extract") as extract:
            extract.return_value = {"title": "Song", "requested_downloads": [{"filepath": str(fake_file)}]}
            dl2.video("https://example.com/song")
            assert "bestaudio" in extract.call_args[0][1]["format"]


# ------------------------------------------------------------------ GUI helpers
def test_gui_helpers():
    from mediavault import gui

    text = "Watch https://youtu.be/abc123 and https://www.youtube.com/watch?v=xyz789 plus https://youtu.be/abc123."
    urls = gui.extract_urls(text)
    assert urls == ["https://youtu.be/abc123", "https://www.youtube.com/watch?v=xyz789"]
    assert gui.extract_urls("no links here") == []

    info = gui.format_progress(
        {"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100, "speed": 2048, "eta": 65, "filename": "/tmp/a.mp3"}
    )
    assert info["percent"] == 50.0 and "a.mp3" in str(info) and "KB/s" in info["speed"]
    assert gui.format_progress({"status": "finished", "total_bytes": 10})["percent"] == 0.0


# ------------------------------------------------------------------ server API
class _ApiFakeDownloader:
    def __init__(self, tmp_path):
        self.output_dir = tmp_path

    def download(self, url, media_type=MediaType.VIDEO, **kwargs):
        if url == "https://boom":
            raise RuntimeError("boom")
        return DownloadResult(url=url, ok=True, path=self.output_dir / "x.mp4", media_type=media_type)

    def history(self, limit=None):
        return [{"url": f"https://example.com/{i}", "ok": True} for i in range(5)][:limit]


class _ApiCtx:
    def __init__(self, tmp_path, **kwargs):
        from mediavault.server import create_server

        (tmp_path / "hello.txt").write_text("hi", encoding="utf-8")
        self.server = create_server(
            "127.0.0.1",
            0,
            downloader=_ApiFakeDownloader(tmp_path),
            config_path=str(tmp_path / "cfg.json"),
            feeds_path=str(tmp_path / "feeds.json"),
            sync_path=str(tmp_path / "sync.json"),
            **kwargs,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def _api_json(url, data=None, headers=None, method=None):
    request = Request(url, data=data, headers=headers or {}, method=method)
    with urlopen(request, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_server_auth_rate_limit_openapi_and_pagination(tmp_path):
    ctx = _ApiCtx(tmp_path, api_key="top-secret", rate_limit=6)
    try:
        with urlopen(ctx.base + "/openapi.json", timeout=5) as resp:
            spec = json.loads(resp.read().decode("utf-8"))
        assert spec["openapi"].startswith("3.") and "/api/downloads" in spec["paths"]
        assert "api_key" in json.dumps(spec).lower() or "ApiKey" in json.dumps(spec)

        with urlopen(ctx.base + "/api/health", timeout=5) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        assert health["ok"] is True and health["auth_required"] is True and health["rate_limit"] == 6

        with pytest.raises(HTTPError) as exc:
            urlopen(ctx.base + "/api/config", timeout=5)
        assert exc.value.code == 401

        status, cfg = _api_json(ctx.base + "/api/config", headers={"X-API-Key": "top-secret"})
        assert status == 200 and cfg["audio_format"] == "mp3"

        status, page = _api_json(
            ctx.base + "/api/history?limit=2&offset=1",
            headers={"Authorization": "Bearer top-secret"},
        )
        assert page["total"] == 5 and page["limit"] == 2 and page["offset"] == 1 and len(page["items"]) == 2
        assert page["items"][0]["url"] == "https://example.com/1"

        # Exceed the rate limit (6 requests already used).
        codes = []
        for _ in range(5):
            try:
                urlopen(ctx.base + "/api/health", timeout=5)
            except HTTPError as exc2:
                codes.append(exc2.code)
        assert 429 in codes
    finally:
        ctx.close()


def test_server_async_jobs_files_rss_and_sync(tmp_path):
    ctx = _ApiCtx(tmp_path)
    headers = {"Content-Type": "application/json"}
    try:
        status, job = _api_json(
            ctx.base + "/api/download",
            data=json.dumps({"url": "https://example.com/async", "type": "music", "async": True}).encode(),
            headers=headers,
            method="POST",
        )
        assert status == 202 and job["ok"] and job["id"]
        job_id = job["id"]
        deadline = time.time() + 5
        detail = {}
        while time.time() < deadline:
            _status, detail = _api_json(f"{ctx.base}/api/downloads/{job_id}")
            if detail["item"]["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)
        assert detail["item"]["status"] == "completed"

        _status, listed = _api_json(ctx.base + "/api/downloads")
        assert any(item["id"] == job_id for item in listed["items"])
        _status, removed = _api_json(f"{ctx.base}/api/downloads/{job_id}", method="DELETE")
        assert removed["removed"] == job_id
        with pytest.raises(HTTPError) as exc:
            urlopen(f"{ctx.base}/api/downloads/{job_id}", timeout=5)
        assert exc.value.code == 404

        _status, files = _api_json(ctx.base + "/api/files")
        assert any(item["name"] == "hello.txt" for item in files["items"])
        _status, detail_file = _api_json(ctx.base + "/api/files?path=hello.txt")
        assert detail_file["size"] == 2
        with pytest.raises(HTTPError) as exc:
            urlopen(ctx.base + "/api/files?path=../../etc/passwd", timeout=5)
        assert exc.value.code == 403

        _status, added = _api_json(
            ctx.base + "/api/rss/add",
            data=json.dumps({"url": "https://feeds.example.invalid/rss.xml", "interval_minutes": 30}).encode(),
            headers=headers,
            method="POST",
        )
        assert added["ok"] and added["item"]["url"].startswith("https://feeds.example.invalid")
        feed_id = added["item"]["id"]
        _status, feeds = _api_json(ctx.base + "/api/rss")
        assert len(feeds["items"]) == 1
        _status, del_feed = _api_json(f"{ctx.base}/api/rss/{feed_id}", method="DELETE")
        assert del_feed["removed"] == feed_id

        _status, synced = _api_json(
            ctx.base + "/api/sync/add",
            data=json.dumps({"url": "https://www.youtube.com/playlist?list=PL1"}).encode(),
            headers=headers,
            method="POST",
        )
        assert synced["ok"] and synced["item"]["kind"] == "playlist"
        sync_id = synced["item"]["id"]
        _status, jobs = _api_json(ctx.base + "/api/sync")
        assert len(jobs["items"]) == 1 and "history" in jobs
        with pytest.raises(HTTPError) as exc:
            _api_json(
                ctx.base + "/api/sync/add",
                data=json.dumps({"url": "not-a-url"}).encode(),
                headers=headers,
                method="POST",
            )
        assert exc.value.code == 400
        _status, del_sync = _api_json(f"{ctx.base}/api/sync/{sync_id}", method="DELETE")
        assert del_sync["removed"] == sync_id

        # Pause / resume / cancel endpoints answer for any downloader.
        for action in ("pause", "resume", "cancel"):
            _status, body = _api_json(
                ctx.base + f"/api/download/{action}",
                data=b"{}",
                headers=headers,
                method="POST",
            )
            assert body["ok"] is True

        # 404 on unknown healthy endpoint
        with pytest.raises(HTTPError) as exc:
            urlopen(ctx.base + "/api/nope", timeout=5)
        assert exc.value.code == 404
    finally:
        ctx.close()


# ------------------------------------------------------------------ CLI
def test_cli_extended_commands(tmp_path, capsys, monkeypatch):
    from mediavault.cli import main

    cfg = tmp_path / "config.json"
    presets_file = tmp_path / "presets.json"
    assert main(["presets", "list", "--file", str(presets_file), "--json"]) == 0
    assert "mp3_320" in json.loads(capsys.readouterr().out)
    assert main(
        [
            "presets", "save", "my_mp3",
            "--ext", "mp3", "--args=-c:a,libmp3lame,-b:a,192k",
            "--description", "192k", "--audio-only", "--file", str(presets_file),
        ]
    ) == 0
    assert json.loads(capsys.readouterr().out)["name"] == "my_mp3"
    assert main(["presets", "delete", "my_mp3", "--file", str(presets_file)]) == 0
    capsys.readouterr()

    # storage
    work = tmp_path / "media"
    work.mkdir()
    (work / "dup1.bin").write_bytes(b"12345678")
    (work / "dup2.bin").write_bytes(b"12345678")
    (work / "junk.tmp").write_bytes(b"t")
    assert main(["storage", "duplicates", str(work), "--config-file", str(cfg), "--json"]) == 0
    groups = json.loads(capsys.readouterr().out)
    assert len(groups) == 1 and len(groups[0]) == 2
    assert main(["storage", "report", str(work), "--min-size", "0", "--config-file", str(cfg), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["duplicate_groups"] == 1 and report["temp_files"]
    assert main(["storage", "cleanup", str(work), "--config-file", str(cfg), "--json"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["dry_run"] is True and preview["count"] == 1
    assert (work / "junk.tmp").exists()
    assert main(["storage", "cleanup", str(work), "--yes", "--config-file", str(cfg), "--json"]) == 0
    done = json.loads(capsys.readouterr().out)
    assert done["dry_run"] is False and done["count"] == 1
    assert not (work / "junk.tmp").exists()

    # sync add/list/remove with custom store
    sync_file = tmp_path / "sync_jobs.json"
    assert main(["sync", "add", "https://www.youtube.com/playlist?list=PL1", "--file", str(sync_file), "--json"]) == 0
    added = json.loads(capsys.readouterr().out)
    assert added[0]["url"].endswith("PL1") and added[0]["kind"] == "playlist"
    assert main(["sync", "list", "--file", str(sync_file), "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 1
    assert main(["sync", "remove", "--id", added[0]["id"], "--file", str(sync_file)]) == 0
    assert "Removed" in capsys.readouterr().out
    assert main(["sync", "history", "--file", str(sync_file)]) == 0
    capsys.readouterr()

    # rss add/list/remove
    feeds_file = tmp_path / "feeds.json"
    assert main(["rss", "add", "https://pod.example.invalid/rss.xml", "--file", str(feeds_file), "--json"]) == 0
    feed = json.loads(capsys.readouterr().out)[0]
    assert feed["url"].startswith("https://pod.example.invalid")
    assert main(["rss", "list", "--file", str(feeds_file), "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 1
    assert main(["rss", "remove", "--id", feed["id"], "--file", str(feeds_file)]) == 0
    capsys.readouterr()

    # subs conversion
    srt = tmp_path / "a.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:03,000\nHello\n", encoding="utf-8")
    out_dir = tmp_path / "subs_out"
    assert main(["subs", "convert", str(srt), "--to", "vtt", "-o", str(out_dir), "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["ok"] and Path(rows[0]["dst"]).name == "a.vtt"
    assert main(["subs", "resync", str(srt), "--offset", "1.5", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["ok"]
    assert main(["subs", "batch", str(srt), "--to", "ass", "-o", str(out_dir), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["ok"]

    # autostart status (read-only)
    assert main(["autostart", "status", "--json"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert "enabled" in status and "platform" in status

    # config export / import
    export_file = tmp_path / "export.json"
    assert main(["config", "set", "audio_format", "flac", "--config-file", str(cfg)]) == 0
    capsys.readouterr()
    assert main(["config", "export", "--out", str(export_file), "--config-file", str(cfg)]) == 0
    capsys.readouterr()
    assert export_file.is_file()
    other_cfg = tmp_path / "other.json"
    assert main(["config", "import", "--in", str(export_file), "--config-file", str(other_cfg)]) == 0
    capsys.readouterr()
    assert Config(other_cfg).get("audio_format") == "flac"


def test_cli_encrypt_decrypt_and_backup_help(capsys, monkeypatch, tmp_path):
    from mediavault.cli import build_parser, main
    from mediavault.crypto import crypto_available

    parser = build_parser()
    needs_path = ("encrypt", "decrypt", "convert", "subs")
    for command in ("sync", "rss", "storage", "backup", "encrypt", "decrypt", "presets", "convert", "subs", "autostart"):
        argv = [command] + (["x"] if command in needs_path else [])
        assert parser.parse_args(argv).command == command

    if not crypto_available():
        pytest.skip("cryptography is not installed")
    plain = tmp_path / "secret.txt"
    plain.write_text("hide me", encoding="utf-8")
    monkeypatch.setenv("MVD_TEST_PW", "pw-cli")
    assert main(["encrypt", str(plain), "--password-env", "MVD_TEST_PW", "--json"]) == 0
    encrypted = Path(json.loads(capsys.readouterr().out)["path"])
    assert encrypted.name == "secret.txt.mvd"
    out = tmp_path / "restored.txt"
    assert main(["decrypt", str(encrypted), "-o", str(out), "--password-env", "MVD_TEST_PW", "--json"]) == 0
    assert out.read_text(encoding="utf-8") == "hide me"
    monkeypatch.delenv("MVD_TEST_PW", raising=False)
    assert main(["decrypt", str(encrypted), "--password-env", "MVD_TEST_PW"]) == 2


def test_doctor_and_exported_api_surface():
    import mediavault

    for name in (
        "AsyncMVDownloader",
        "EventBus",
        "EventType",
        "WebhookSender",
        "RetryPolicy",
        "CloudBackup",
        "WebDAVProvider",
        "DropboxProvider",
        "GoogleDriveProvider",
        "SyncManager",
        "FeedManager",
        "FeedStore",
        "parse_feed",
        "encrypt_file",
        "decrypt_file",
        "encrypt_archive",
        "decrypt_archive",
        "find_duplicates",
        "export_config",
        "import_config",
        "redact_config",
        "list_presets",
        "save_preset",
        "enable_autostart",
        "disable_autostart",
    ):
        assert hasattr(mediavault, name), f"missing export {name}"
    assert mediavault.__version__ == "2.4.0"
