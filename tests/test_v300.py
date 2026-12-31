"""Tests for MediaVault 3.0.0: database, auth, library, scheduler, direct, workers,
backup, analytics, extractors, OAuth, web dashboard, CLI and server API."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import threading
import time
import types
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from mediavault.analytics import Analytics
from mediavault.auth import AuthError, AuthManager, hash_password, verify_password
from mediavault.backup import BackupManager
from mediavault.db import Database, open_database
from mediavault.direct import DirectDownloader, DirectError, NetworkMonitor, RecoveryManager
from mediavault.extractors import BaseExtractor, ExtractorRegistry, MediaInfo, SpotifyExtractor
from mediavault.library import MediaLibrary, detect_site, probe_media
from mediavault.mediapro import ConversionQueue, SMART_PROFILES, keep_segments, smart_compress
from mediavault.models import DownloadResult, MediaType
from mediavault.oauth import OAuthError, OAuthManager, cloud_provider_for, pkce_pair
from mediavault.plugins import PLUGIN_API_VERSION, PluginManager
from mediavault.queue import DownloadQueue
from mediavault.scheduler import (
    DownloadScheduler,
    describe_windows,
    is_within,
    next_start,
    parse_days,
    parse_window,
    parse_windows,
)
from mediavault.server import create_server, is_safe_remote_url
from mediavault.torrent import TorrentEngine, TorrentUnavailableError, torrent_available
from mediavault.workers import WorkerClient, WorkerQueue, WorkerError, authenticate_worker, list_workers, register_worker, remove_worker


def _json_call(url, data=None, headers=None, method=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    request = Request(url, data=body, headers={"Content-Type": "application/json", **(headers or {})}, method=method)
    with urlopen(request, timeout=10) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


class _RangeHandler(BaseHTTPRequestHandler):
    payload = b"0123456789abcdef" * 1024
    etag = '"v1"'
    no_range = False
    fail_first = 0

    def log_message(self, format, *args):  # noqa: A002
        return

    def _headers(self, status, length, extra=None):
        self.send_response(status)
        self.send_header("Content-Length", str(length))
        self.send_header("ETag", self.etag)
        if not self.no_range:
            self.send_header("Accept-Ranges", "bytes")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def do_HEAD(self):  # noqa: N802
        self._headers(200, len(self.payload))

    def do_GET(self):  # noqa: N802
        if type(self).fail_first > 0:
            type(self).fail_first -= 1
            self._headers(500, 0)
            return
        header = self.headers.get("Range") or ""
        if header.startswith("bytes=") and not self.no_range:
            start_text, end_text = header[6:].split("-", 1)
            start = int(start_text) if start_text else 0
            end = int(end_text) if end_text else len(self.payload) - 1
            end = min(end, len(self.payload) - 1)
            chunk = self.payload[start : end + 1]
            self._headers(206, len(chunk), {"Content-Range": f"bytes {start}-{end}/{len(self.payload)}"})
            self.wfile.write(chunk)
            return
        self._headers(200, len(self.payload))
        self.wfile.write(self.payload)


def _serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, server.server_address[1]


def test_db_schema_settings_and_json_migration(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "config.json").write_text(json.dumps({"audio_format": "flac"}), encoding="utf-8")
    (data_dir / "queue.json").write_text(
        json.dumps({"items": [{"id": "q1", "url": "https://e.com/1", "media_type": "video", "priority": 2,
                               "status": "pending", "attempts": 0, "added_at": "2026-01-01 10:00:00"}]}),
        encoding="utf-8",
    )
    (data_dir / "history.jsonl").write_text(
        json.dumps({"url": "https://e.com/1", "ok": True, "title": "One", "path": "/media/one.mp4", "size": 10,
                    "timestamp": "2026-01-01T10:00:00"}) + "\n", encoding="utf-8",
    )
    (data_dir / "feeds.json").write_text(json.dumps({"feeds": [{"id": "f1", "url": "https://feed.example/rss"}]}), encoding="utf-8")
    (data_dir / "sync_jobs.json").write_text(json.dumps({"jobs": [{"id": "s1", "url": "https://youtube.com/playlist?list=1"}]}), encoding="utf-8")
    db = Database(data_dir / "mediavault.db")
    assert db.integrity_check() is True and db.schema_version() >= 1
    report = db.migrate_json(data_dir)
    assert report["ok"] is True
    assert report["imported"] == {"settings": 1, "queue": 1, "history": 1, "rss_feeds": 1, "sync_jobs": 1}
    assert report["backup_dir"] and Path(report["backup_dir"]).is_dir()
    for name in ("config.json", "queue.json", "history.jsonl", "feeds.json", "sync_jobs.json"):
        assert (data_dir / name).is_file()
    assert db.get_setting("audio_format") == "flac"
    assert db.query_one("SELECT * FROM download_queue WHERE id = 'q1'")["url"] == "https://e.com/1"
    again = db.migrate_json(data_dir)
    assert again["imported"]["queue"] == 0 and again["imported"]["history"] == 0
    assert db.scalar("SELECT COUNT(*) FROM download_history") == 1
    db.set_setting("theme", "dark")
    assert db.get_setting("theme") == "dark"
    backup = db.backup(tmp_path / "copy.db")
    db.set_setting("theme", "light")
    assert db.restore(backup)["ok"] is True and db.get_setting("theme") == "dark"
    other = tmp_path / "other"
    other.mkdir()
    (other / "config.json").write_text(json.dumps({"audio_format": "wav"}), encoding="utf-8")
    opened = open_database(other / "mvd.db", migrate=True)
    assert opened.get_setting("audio_format") == "wav"


def test_auth_passwords_sessions_lockout_tokens_and_roles(tmp_path):
    hashed = hash_password("Sup3rSecret!")
    assert hashed.startswith("pbkdf2_sha256$") and "Sup3rSecret!" not in hashed
    assert verify_password("Sup3rSecret!", hashed) and not verify_password("wrong", hashed)
    db = Database(tmp_path / "mvd.db")
    auth = AuthManager(db, max_failed_attempts=3, lockout_seconds=60)
    admin = auth.create_user("root", "RootPass1!", "admin")
    bob = auth.create_user("bob", "BobbyPass1!", "user")
    viewer = auth.create_user("view", "ViewerPass1!", "readonly")
    with pytest.raises(AuthError) as exc:
        auth.create_user("root", "AnotherPass1!", "admin")
    assert exc.value.status == 409
    with pytest.raises(AuthError):
        auth.create_user("bad name", "LongEnough1!", "user")
    with pytest.raises(AuthError):
        auth.create_user("bobby", "short", "user")
    with pytest.raises(AuthError):
        auth.create_user("bobby", "LongEnough1!", "superuser")
    assert AuthManager.can(viewer, "read") and not AuthManager.can(viewer, "settings")
    assert AuthManager.can(bob, "queue") and not AuthManager.can(bob, "users")
    assert AuthManager.can(admin, "users") and AuthManager.can({"permissions": ["*"]}, "anything")

    for _ in range(2):
        with pytest.raises(AuthError) as bad:
            auth.authenticate("bob", "WrongPass1!")
        assert bad.value.status == 401
    with pytest.raises(AuthError) as third:
        auth.authenticate("bob", "WrongPass1!")
    assert third.value.status == 401
    with pytest.raises(AuthError) as locked:
        auth.authenticate("bob", "BobbyPass1!")
    assert locked.value.status == 429
    db.execute("UPDATE users SET locked_until = 0 WHERE username = 'bob'")

    session = auth.login("bob", "BobbyPass1!", ip="127.0.0.1")
    assert auth.resolve_session(session["token"])["username"] == "bob"
    assert auth.authenticate_request({"Authorization": "Bearer " + session["token"]})["username"] == "bob"
    with pytest.raises(AuthError):
        auth.change_password("bob", "WrongOld1!", "NewPass12!", actor=bob)
    auth.change_password("bob", "BobbyPass1!", "NewPass12!", actor=bob)
    assert auth.resolve_session(session["token"]) is None
    assert auth.login("bob", "NewPass12!")["token"]

    issued = auth.issue_token(bob["id"], "laptop", actor=admin)
    assert issued["token"].startswith("mvd_") and auth.resolve_token(issued["token"])["username"] == "bob"
    assert auth.revoke_token(issued["id"]) is True and auth.resolve_token(issued["token"]) is None
    assert auth.resolve_token(auth.issue_token(bob["id"], "old", expires_days=-1)["token"]) is None

    with pytest.raises(AuthError):
        auth.delete_user("root")
    with pytest.raises(AuthError):
        auth.set_active("root", False)
    auth.set_role("bob", "admin")
    assert auth.set_active("root", False)["active"] is False
    with pytest.raises(AuthError):
        auth.authenticate("root", "RootPass1!")
    assert auth.audit_entries()
    generated = AuthManager(Database(tmp_path / "fresh.db")).ensure_admin()
    assert generated["initial_password"] and generated["role"] == "admin"


class _FakeDownloader:
    def __init__(self, tmp_path, calls=None):
        self.tmp_path = tmp_path
        self.output_dir = tmp_path
        self.calls = calls if calls is not None else []

    def download(self, url, media_type=MediaType.VIDEO, **kwargs):
        self.calls.append(url)
        time.sleep(0.01)
        return DownloadResult(url=url, ok=True, path=Path(self.tmp_path) / "x.mp4", media_type=media_type)

    def history(self, limit=None):
        return []


def test_sqlite_queue_run_parallel(tmp_path):
    db = Database(tmp_path / "mvd.db")
    queue = DownloadQueue(db=db)
    queue.add("https://e.com/1", priority=1)
    queue.add("https://e.com/2", priority=5)
    again = DownloadQueue(db=db)
    assert len(again.items()) == 2
    calls = []
    results = again.run_parallel(lambda: _FakeDownloader(tmp_path, calls), concurrency=2)
    assert len(results) == 2 and all(r.ok for r in results)
    assert sorted(calls) == ["https://e.com/1", "https://e.com/2"]
    assert len(again.items(status="ok")) == 2
    assert all(row["status"] == "ok" for row in db.query("SELECT status FROM download_queue"))


def test_schedule_parsing_windows_and_timezones():
    windows = parse_windows("mon-fri 02:00-06:00 UTC; sat,sun 00:00-23:00 UTC")
    assert len(windows) == 2 and windows[0]["days"] == [0, 1, 2, 3, 4] and windows[1]["days"] == [5, 6]
    assert windows[0]["tz"] == "UTC"
    assert parse_days("fri-mon") == [0, 4, 5, 6]
    assert parse_window({"start": "23:00", "end": "02:00", "days": "mon"})["days"] == [0]
    assert "mon-fri" in describe_windows(windows)
    for bad in ("25:00-26:00", "nonsense"):
        with pytest.raises(ValueError):
            parse_window(bad)
    with pytest.raises(ValueError):
        parse_days("funday")
    monday_3 = datetime(2026, 1, 5, 3, 0, tzinfo=timezone.utc)
    assert monday_3.weekday() == 0
    assert is_within(windows, monday_3) is True
    assert is_within(windows, datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)) is False
    assert is_within(windows, datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)) is True
    overnight = [{"start": "23:00", "end": "02:00", "days": ["mon"], "tz": "UTC"}]
    assert is_within(overnight, datetime(2026, 1, 5, 23, 30, tzinfo=timezone.utc)) is True
    assert is_within(overnight, datetime(2026, 1, 6, 1, 30, tzinfo=timezone.utc)) is True
    assert is_within(overnight, datetime(2026, 1, 6, 2, 30, tzinfo=timezone.utc)) is False
    assert is_within(overnight, datetime(2026, 1, 7, 1, 0, tzinfo=timezone.utc)) is False
    tehran = [{"start": "02:00", "end": "06:00", "days": [0], "tz": "Asia/Tehran"}]
    assert is_within(tehran, datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)) is True
    assert is_within(tehran, datetime(2026, 1, 5, 3, 0, tzinfo=timezone.utc)) is False
    assert next_start([], monday_3) is None
    upcoming = next_start(tehran, monday_3)
    assert upcoming is not None and upcoming > monday_3


def test_scheduler_runs_due_jobs_only_when_allowed(tmp_path):
    db = Database(tmp_path / "mvd.db")
    queue = DownloadQueue(db=db)
    queue.add("https://e.com/1")
    calls = []
    scheduler = DownloadScheduler(
        queue, lambda: _FakeDownloader(tmp_path, calls),
        windows=[{"start": "02:00", "end": "06:00", "days": "mon"}], poll_seconds=0.2, db=db,
    )
    scheduler.allow_now = lambda now=None: False  # type: ignore[method-assign]
    report = scheduler.run_once()
    assert report["waiting"] is True and report["ran"] == 0 and calls == []
    scheduler.allow_now = lambda now=None: True  # type: ignore[method-assign]
    report = scheduler.run_once()
    assert report["ok"] is True and report["ran"] == 1 and calls == ["https://e.com/1"]
    assert scheduler.status()["windows"]
    scheduler.start()
    assert scheduler.running
    scheduler.stop()
    assert not scheduler.running


def test_direct_parallel_download_checksum_resume_and_recovery(tmp_path):
    payload = b"0123456789abcdef" * 1024
    _RangeHandler.payload = payload
    _RangeHandler.no_range = False
    _RangeHandler.fail_first = 0
    _RangeHandler.etag = '"v1"'
    server, thread, port = _serve(_RangeHandler)
    url = f"http://127.0.0.1:{port}/file.bin"
    digest = hashlib.sha256(payload).hexdigest()
    try:
        downloader = DirectDownloader(tmp_path, parts=3, retries=2, chunk_size=2048)
        result = downloader.download(url, "file.bin", checksum=digest)
        target = Path(result["path"])
        assert result["ranges"] == 3 and target.read_bytes() == payload
        assert not target.with_name(target.name + ".part").exists()
        with pytest.raises(DirectError):
            DirectDownloader(tmp_path / "bad", parts=1, retries=1).download(url, "bad.bin", checksum="0" * 64)
        assert not (tmp_path / "bad" / "bad.bin").exists()

        resume_dir = tmp_path / "resume"
        resume_dir.mkdir()
        total = len(payload)
        (resume_dir / "res.bin.part").write_bytes(payload[:2000] + b"\x00" * (total - 2000))
        state = {"url": url, "etag": '"v1"', "last_modified": None, "total": total, "ranges": [[2000, total - 1]]}
        (resume_dir / "res.bin.part.json").write_text(json.dumps(state), encoding="utf-8")
        resumed = DirectDownloader(resume_dir, parts=1, retries=1).download(url, "res.bin", resume=True)
        assert Path(resumed["path"]).read_bytes() == payload

        changed = tmp_path / "changed"
        changed.mkdir()
        (changed / "res.bin.part").write_bytes(b"X" * total)
        state["etag"] = '"old"'
        (changed / "res.bin.part.json").write_text(json.dumps(state), encoding="utf-8")
        fresh = DirectDownloader(changed, parts=2, retries=1).download(url, "res.bin", resume=True)
        assert Path(fresh["path"]).read_bytes() == payload

        _RangeHandler.no_range = True
        single = DirectDownloader(tmp_path / "single", parts=4, retries=1).download(url, "one.bin")
        assert Path(single["path"]).read_bytes() == payload and single["ranges"] == 1
        _RangeHandler.no_range = False
        _RangeHandler.fail_first = 1
        retried = DirectDownloader(tmp_path / "retry", parts=1, retries=2, chunk_size=4096).download(url, "retry.bin")
        assert Path(retried["path"]).read_bytes() == payload
        with pytest.raises(DirectError):
            DirectDownloader(tmp_path / "x").download("ftp://example.com/file")

        class OfflineMonitor(NetworkMonitor):
            def is_online(self, force=False):
                return False

            def wait_until_online(self, stop=None, poll=1.0):
                return False

        manager = RecoveryManager(output_dir=tmp_path, monitor=OfflineMonitor(), retries=0, max_wait_cycles=0)
        with pytest.raises(DirectError):
            manager.download("http://127.0.0.1:1/x")
        assert manager.resume_interrupted() == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        _RangeHandler.fail_first = 0
        _RangeHandler.no_range = False


def test_ssrf_url_rules():
    for bad in ("http://127.0.0.1/x", "http://localhost:8765/x", "http://10.0.0.5/x", "http://192.168.1.2/x",
                "http://169.254.169.254/latest/meta-data", "http://metadata.google.internal/", "file:///etc/passwd"):
        assert is_safe_remote_url(bad)[0] is False, bad
    assert is_safe_remote_url("https://93.184.216.34/video.mp4")[0] is True


def test_media_library_scan_filter_rename_delete(tmp_path):
    db = Database(tmp_path / "mvd.db")
    folder = tmp_path / "media"
    (folder / "sub").mkdir(parents=True)
    (folder / "clip.mp4").write_bytes(b"not really an mp4")
    (folder / "song.mp3").write_bytes(b"audio data")
    (folder / "readme.txt").write_text("ignore", encoding="utf-8")
    (folder / "sub" / "nested.mkv").write_bytes(b"nested video")
    library = MediaLibrary(db, folder, thumbnails_dir=tmp_path / "thumbs")
    report = library.scan()
    assert report["added"] == 3 and report["errors"] == []
    assert library.scan()["unchanged"] == 3
    assert library.stats()["files"] == 3
    assert library.items(query="clip")["total"] == 1
    assert library.items(fmt="mkv")["items"][0]["name"] == "nested.mkv"
    assert library.items(sort="name", order="asc")["items"][0]["name"] == "clip.mp4"
    assert "mp4" in library.facets()["formats"]

    (folder / "song.mp3").unlink()
    assert library.scan()["missing"] == 1
    assert library.get_by_path(folder / "song.mp3")["status"] == "missing"
    (folder / "song.mp3").write_bytes(b"audio data")
    assert library.refresh() == 1
    clip = library.get_by_path(folder / "clip.mp4")
    renamed = library.rename(clip["id"], "renamed")
    assert Path(renamed["item"]["path"]).name == "renamed.mp4"
    with pytest.raises(Exception):
        library.delete(clip["id"])
    assert library.delete(clip["id"], confirm=True)["deleted"] is True
    assert detect_site("https://www.instagram.com/reel/x") == "instagram"
    assert detect_site("https://youtu.be/abc") == "youtube" and detect_site(None) == "local"
    assert probe_media(folder / "sub" / "nested.mkv")["size"] > 0


def test_smart_compress_profiles_and_conversion_queue(tmp_path):
    assert {"podcast", "lecture", "interview", "youtube", "music-safe"} <= set(SMART_PROFILES)
    assert keep_segments([{"start": 1.0, "end": 2.0}, {"start": 4.0, "end": 5.0}], 6.0) == [(0.0, 1.0), (2.0, 4.0), (5.0, 6.0)]
    sample = tmp_path / "talk.mp4"
    sample.write_bytes(b"x")
    with mock.patch(
        "mediavault.mediapro.analyze_silence",
        return_value={"ok": True, "src": str(sample), "duration": 10.0, "silences": [{"start": 2.0, "end": 4.0, "duration": 2.0}],
                      "keep": [(0.0, 2.0), (4.0, 10.0)], "removable_seconds": 2.0, "result_seconds": 8.0},
    ):
        assert smart_compress(sample, profile="podcast", preview=True)["preview"] is True
        assert smart_compress(sample, profile="music-safe")["needs_confirmation"] is True
        with mock.patch("mediavault.mediapro.ffmpeg_tools.cut_segments") as cut, mock.patch(
            "mediavault.mediapro.ffmpeg_tools.loudnorm_audio"
        ) as norm:
            cut.side_effect = lambda src, dst, keep, mode="keep", ffmpeg_location=None: Path(dst).write_bytes(b"cut")
            norm.side_effect = lambda src, dst, ffmpeg_location=None: Path(dst).write_bytes(b"norm")
            done = smart_compress(sample, tmp_path / "out.mp4", profile="podcast")
            assert Path(done["dst"]).is_file() and cut.called and norm.called
    with pytest.raises(Exception):
        smart_compress(sample, profile="unknown")

    db = Database(tmp_path / "mvd.db")
    queue = ConversionQueue(db)
    profiles = queue.list_profiles()
    for name in ("youtube_1080", "instagram_vertical", "telegram_mp4", "mp4_h264", "mp3_320"):
        assert name in profiles
    assert queue.save_profile("my_tiny", {"ext": "mp4", "args": ["-c:v", "mpeg4"]})["name"] == "my_tiny"
    with pytest.raises(Exception):
        queue.add([tmp_path / "a.mp4"], "does_not_exist")
    jobs = queue.add([tmp_path / "missing.mp4"], "mp4_h264")
    result = queue.run()
    assert result[0]["ok"] is False and queue.items()[0]["status"] == "failed"
    assert queue.retry_failed() == 1 and queue.clear() == 0 and queue.clear(include_pending=True) == 1


def test_extractors_and_spotify_metadata_only():
    registry = ExtractorRegistry()
    assert registry.get("https://www.instagram.com/p/abc/").name == "instagram"
    assert registry.get("https://vm.tiktok.com/xyz/").name == "tiktok"
    assert registry.get("https://x.com/user/status/1").name == "x"
    assert registry.get("https://www.youtube.com/watch?v=1").name == "youtube"
    assert registry.get("https://open.spotify.com/track/abc").name == "spotify"
    assert registry.get("https://vimeo.com/123").name == "ytdlp"

    class FakeSpotify(SpotifyExtractor):
        def _fetch_json(self, url, headers=None, data=None):
            return {"title": "A Song", "author_name": "An Artist", "thumbnail_url": "https://img/x.jpg",
                    "provider_name": "Spotify"}

        def _app_token(self):
            return None

    info = FakeSpotify().extract("https://open.spotify.com/track/abc123")
    assert info.title == "A Song" and info.downloadable is False and "DRM" in info.description
    playlist = FakeSpotify().extract("https://open.spotify.com/playlist/pl123")
    assert playlist.extra["kind"] == "playlist" and playlist.downloadable is False

    class DummyExtractor(BaseExtractor):
        name = "example"
        priority = 50
        patterns = (r"^https?://(www\.)?example\.com/",)

        def extract(self, url, **options):
            return MediaInfo(site="example", url=url, title="Example item")

    plugin = types.SimpleNamespace(register_extractors=lambda reg: reg.register(DummyExtractor()))
    manager = PluginManager(dirs=[], plugins=[plugin], load_entry_points=False)
    loaded = registry.load_plugins(manager)
    assert loaded and registry.extract("https://example.com/v/1").title == "Example item"


def test_plugin_types_trust_and_version_checks(tmp_path, monkeypatch):
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    (plugin_dir / "evil.py").write_text(
        "NAME = 'evil'\nplugin_type = 'notification_provider'\n"
        "def notify(*a, **k):\n    return 'sent'\n", encoding="utf-8",
    )
    monkeypatch.setattr("mediavault.plugins.default_plugin_dirs", lambda: [plugin_dir])
    untrusted = PluginManager(load_entry_points=False)
    assert untrusted.plugins == [] and any(row["name"] == "evil" for row in untrusted.skipped)
    trusted = PluginManager(load_entry_points=False, trusted_plugins=["evil"])
    assert len(trusted.plugins) == 1 and trusted.call("notification_provider", "notify") == ["sent"]
    assert trusted.describe()[0]["enabled"] is True
    trusted.disable("evil")
    assert trusted.of_type("notification_provider") == []
    future = types.SimpleNamespace(NAME="future", PLUGIN_API_VERSION=PLUGIN_API_VERSION + 5)
    assert trusted.add(future) is False
    assert len(PluginManager(dirs=[plugin_dir], load_entry_points=False).plugins) == 1


def test_worker_queue_leases_and_http_roundtrip(tmp_path):
    db = Database(tmp_path / "mvd.db")
    worker = register_worker(db, "node-1", "http://node-1")
    assert worker["token"].startswith("mvdw_") and authenticate_worker(db, worker["token"])["id"] == worker["id"]
    assert authenticate_worker(db, "wrong") is None and "token" not in list_workers(db)[0]
    queue = WorkerQueue(db, lease_seconds=0.2)
    job = queue.submit("https://e.com/a", priority=1)
    claimed = queue.claim(worker["id"])
    assert claimed["id"] == job["id"] and queue.claim(worker["id"]) is None
    time.sleep(0.3)
    assert queue.release_expired() == 1
    again = queue.claim(worker["id"])
    assert again["id"] == job["id"] and again["attempts"] == 2
    assert queue.complete(worker["id"], job["id"], True, {"ok": True})["status"] == "done"
    with pytest.raises(WorkerError):
        queue.complete(worker["id"], job["id"], True, {"ok": True})
    assert remove_worker(db, worker["id"]) is True

    server_db_path = tmp_path / "srv.db"
    server_db = Database(server_db_path)
    AuthManager(server_db).create_user("admin", "AdminPass1!", "admin")
    calls = []
    server = create_server(
        "127.0.0.1", 0, downloader=_FakeDownloader(tmp_path, calls), db_path=str(server_db_path),
        queue=DownloadQueue(db=server_db), config_path=str(tmp_path / "cfg.json"), library_dir=str(tmp_path),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        _status, login = _json_call(base + "/api/auth/login", {"username": "admin", "password": "AdminPass1!"})
        admin = {"Authorization": "Bearer " + login["token"]}
        _status, registered = _json_call(base + "/api/workers/register", {"name": "node-http"}, admin)
        _status, submitted = _json_call(base + "/api/workers/jobs", {"url": "https://93.184.216.34/v.mp4"}, admin)
        assert submitted["item"]["status"] == "pending"
        client = WorkerClient(base, registered["token"], downloader_factory=lambda: _FakeDownloader(tmp_path, calls))
        assert client.run(once=True, max_jobs=1) == 1 and client.completed == 1
        _status, jobs = _json_call(base + "/api/workers/jobs", headers=admin)
        assert jobs["items"][0]["status"] == "done" and calls == ["https://93.184.216.34/v.mp4"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_oauth_pkce_exchange_refresh_and_revoke(tmp_path, monkeypatch):
    verifier, challenge = pkce_pair()
    assert len(verifier) > 40 and len(challenge) > 20 and challenge != verifier
    db = Database(tmp_path / "mvd.db")
    manager = OAuthManager(db, "google")
    assert manager.configured() is False
    with pytest.raises(OAuthError):
        manager.auth_url("http://127.0.0.1:9/cb")
    manager.set_credentials("client-123", "secret-xyz")
    request = manager.auth_url("http://127.0.0.1:9/cb")
    assert "accounts.google.com" in request["url"] and "client_id=client-123" in request["url"]
    assert "code_challenge=" in request["url"] and "S256" in request["url"]
    tokens = []

    def fake_post(url, data, headers=None):
        tokens.append((url, dict(data)))
        if data.get("grant_type") == "refresh_token":
            return {"access_token": "fresh-token", "expires_in": 3600}
        return {"access_token": "first-token", "refresh_token": "refresh-1", "expires_in": 3600}

    monkeypatch.setattr(manager, "_post", fake_post)
    status = manager.exchange("auth-code", "http://127.0.0.1:9/cb", request["code_verifier"])
    assert status["authorized"] and status["refreshable"]
    assert tokens[0][1]["code_verifier"] == request["code_verifier"]
    token_file = Path(status["token_file"])
    if os.name == "posix":
        assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert manager.get_token() == "first-token"
    stored = manager.vault.load("google")
    stored["expires_at"] = time.time() - 10
    manager.vault.save("google", stored)
    assert manager.get_token() == "fresh-token"
    assert tokens[-1][1]["grant_type"] == "refresh_token"
    from mediavault.cloud import GoogleDriveProvider

    assert isinstance(cloud_provider_for(manager), GoogleDriveProvider)
    monkeypatch.setattr("mediavault.oauth.urllib.request.urlopen", mock.Mock(side_effect=OSError("offline")))
    assert manager.revoke()["removed"] is True and not token_file.exists()
    assert OAuthManager(db, "dropbox").status()["label"] == "Dropbox"


def test_analytics_reports_and_exports(tmp_path):
    db = Database(tmp_path / "mvd.db")
    today = datetime.now().strftime("%Y-%m-%d")
    for index, ok in enumerate((1, 1, 0)):
        db.execute(
            "INSERT INTO download_history(url, title, path, ok, error, timestamp, media_type, size) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (f"https://e.com/{index}", f"T{index}", f"/x/{index}.mp4", ok, None if ok else "boom",
             f"{today} 10:0{index}:00", "video", 1000),
        )
    db.execute("INSERT INTO conversion_jobs(id, source, preset, status, error, created_at) VALUES ('c1','/a.mp4','mp4_h264','failed','ff','%s 10:00:00')" % today)
    db.execute("INSERT INTO download_queue(id, url, status, added_at) VALUES ('q1','https://e.com/q','running','%s')" % today)
    analytics = Analytics(db, tmp_path)
    summary = analytics.summary()
    assert summary["downloads_total"] == 3 and summary["downloads_ok"] == 2
    assert summary["bandwidth_bytes"] == 2000 and summary["active_downloads"] == 1
    assert summary["conversions_total"] == 1 and summary["disk"]["total"] > 0
    daily = analytics.daily(7)
    assert len(daily) == 7 and daily[-1]["date"] == today and daily[-1]["ok"] == 2 and daily[-1]["failed"] == 1
    assert len(analytics.weekly(4)) == 4 and sum(day["downloads"] for day in analytics.weekly(4)) == 3
    assert analytics.monthly(3)[-1]["downloads"] == 3
    assert analytics.errors(5)[0]["count"] == 1 and analytics.conversions(3)[-1]["failed"] == 1
    exported = analytics.export("daily", "csv", target=tmp_path / "daily.csv", days=3)
    assert Path(exported["path"]).read_text(encoding="utf-8").startswith("date,ok,failed,downloads,bytes")
    assert json.loads(analytics.export("summary", "json")["content"])["downloads_ok"] == 2
    with pytest.raises(ValueError):
        analytics.export("daily", "xml")


def test_backup_create_verify_restore_retention(tmp_path):
    db = Database(tmp_path / "mvd.db")
    db.set_setting("theme", "light")
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"theme": "light"}), encoding="utf-8")
    manager = BackupManager(db, config_path=cfg, backup_dir=tmp_path / "backups", retention=2)
    created = manager.create("manual")
    assert created["ok"] and created["verified"] and Path(created["path"]).is_file()
    check = manager.verify(created["path"])
    assert check["ok"] and set(check["files"]) == {"mediavault.db", "config.json"}
    bad = tmp_path / "not-a-backup.zip"
    bad.write_text("garbage", encoding="utf-8")
    assert manager.verify(bad)["ok"] is False
    with pytest.raises(Exception):
        manager.restore(bad)
    db.set_setting("theme", "dark")
    cfg.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
    restored = manager.restore(created["path"])
    assert restored["ok"] and db.get_setting("theme") == "light"
    assert json.loads(cfg.read_text(encoding="utf-8"))["theme"] == "light"
    assert Path(restored["safety_copy"]).is_file()
    assert manager.run_scheduled("daily")["created"] is True
    assert manager.run_scheduled("daily")["created"] is False
    assert manager.run_scheduled("daily", force=True)["created"] is True
    assert len(manager.prune(keep=1)) >= 1
    assert len(list((tmp_path / "backups").glob("mediavault-backup-*.zip"))) == 1
    with pytest.raises(Exception):
        manager.run_scheduled("hourly")


class _ServerCtx:
    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.db_path = tmp_path / "mvd.db"
        self.db = Database(self.db_path)
        self.auth = AuthManager(self.db)
        self.auth.create_user("admin", "AdminPass1!", "admin")
        self.libdir = tmp_path / "library"
        self.libdir.mkdir()
        (self.libdir / "movie.mp4").write_bytes(b"video bytes")
        (self.libdir / "track.mp3").write_bytes(b"audio bytes")
        self.calls = []
        self.server = create_server(
            "127.0.0.1", 0, downloader=_FakeDownloader(tmp_path, self.calls),
            config_path=str(tmp_path / "cfg.json"), queue=DownloadQueue(db=self.db),
            db_path=str(self.db_path), library_dir=str(self.libdir),
        )
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def test_server_auth_users_roles_tokens_and_audit(tmp_path):
    ctx = _ServerCtx(tmp_path)
    base = ctx.base
    try:
        _status, info = _json_call(base + "/api/auth/status")
        assert info["auth_required"] is True and info["initialized"] is True
        with pytest.raises(HTTPError) as exc:
            urlopen(base + "/api/config", timeout=5)
        assert exc.value.code == 401
        _status, login = _json_call(base + "/api/auth/login", {"username": "admin", "password": "AdminPass1!"})
        admin = {"Authorization": "Bearer " + login["token"]}
        _status, me = _json_call(base + "/api/auth/me", headers=admin)
        assert me["user"]["username"] == "admin"
        with pytest.raises(HTTPError) as exc:
            _json_call(base + "/api/auth/login", {"username": "admin", "password": "bad-password"})
        assert exc.value.code == 401
        _status, created = _json_call(base + "/api/users", {"username": "viewer", "password": "ViewerPass1!", "role": "readonly"}, admin)
        assert created["user"]["role"] == "readonly"
        _status, viewer_login = _json_call(base + "/api/auth/login", {"username": "viewer", "password": "ViewerPass1!"})
        viewer = {"Authorization": "Bearer " + viewer_login["token"]}
        with pytest.raises(HTTPError) as exc:
            _json_call(base + "/api/config", {"audio_format": "flac"}, viewer)
        assert exc.value.code == 403
        _status, updated = _json_call(base + "/api/users/viewer", {"role": "user"}, admin, method="PATCH")
        assert updated["user"]["role"] == "user"
        _status, issued = _json_call(base + "/api/tokens", {"name": "ci"}, admin)
        token_headers = {"Authorization": "Bearer " + issued["token"]}
        _status, me = _json_call(base + "/api/auth/me", headers=token_headers)
        assert me["user"]["username"] == "admin"
        _status, revoked = _json_call(base + f"/api/tokens/{issued['id']}", headers=admin, method="DELETE")
        assert revoked["ok"] is True
        with pytest.raises(HTTPError) as exc:
            _json_call(base + "/api/auth/me", headers=token_headers)
        assert exc.value.code == 401
        _status, audit = _json_call(base + "/api/audit?limit=50", headers=admin)
        assert any(row["action"] == "auth.login" for row in audit["items"])
        _status, logout = _json_call(base + "/api/auth/logout", {}, viewer)
        assert logout["ok"] is True
        with pytest.raises(HTTPError):
            _json_call(base + "/api/auth/me", headers=viewer)
    finally:
        ctx.close()


def test_server_dashboard_devices_ssrf_and_remote_queue(tmp_path):
    ctx = _ServerCtx(tmp_path)
    base = ctx.base
    try:
        with urlopen(base + "/", timeout=5) as response:
            page = response.read().decode("utf-8")
        for text in ("MediaVault", "MrAmirRezaie", "Dashboard", "Downloads", "Media library", "Users", "Backups", "Workers", "Live progress"):
            assert text in page
        with urlopen(base + "/dashboard", timeout=5) as response:
            assert response.status == 200
        _status, login = _json_call(base + "/api/auth/login", {"username": "admin", "password": "AdminPass1!"})
        admin = {"Authorization": "Bearer " + login["token"]}
        _status, device = _json_call(base + "/api/devices", {"name": "phone"}, admin)
        assert device["token"].startswith("mvdv_")
        phone = {"Authorization": "Bearer " + device["token"]}
        with pytest.raises(HTTPError) as exc:
            _json_call(base + "/api/queue/add", {"url": "http://127.0.0.1/secret"}, phone)
        assert exc.value.code == 400 and "blocked_url" in exc.value.read().decode()
        with pytest.raises(HTTPError) as exc:
            _json_call(base + "/api/queue/add", {"url": "http://169.254.169.254/latest/meta-data/"}, phone)
        assert exc.value.code == 400
        _status, added = _json_call(base + "/api/queue/add", {"url": "https://93.184.216.34/v.mp4"}, phone)
        assert added["items"][0]["status"] == "pending"
        with pytest.raises(HTTPError) as exc:
            _json_call(base + "/api/config", {"audio_format": "flac"}, phone)
        assert exc.value.code == 403
        _status, revoked = _json_call(base + f"/api/devices/{device['id']}", headers=admin, method="DELETE")
        assert revoked["ok"] is True
        with pytest.raises(HTTPError) as exc:
            _json_call(base + "/api/queue", headers=phone)
        assert exc.value.code == 401
        _status, run = _json_call(base + "/api/queue/run", {}, admin)
        assert run["results"][0]["ok"] is True
    finally:
        ctx.close()


def test_server_library_analytics_backups_scheduler_conversions_and_oauth(tmp_path):
    ctx = _ServerCtx(tmp_path)
    base = ctx.base
    try:
        _status, login = _json_call(base + "/api/auth/login", {"username": "admin", "password": "AdminPass1!"})
        admin = {"Authorization": "Bearer " + login["token"]}
        _status, scan = _json_call(base + "/api/library/scan", {"directory": str(ctx.libdir)}, admin)
        assert scan["ok"] and scan["added"] == 2
        _status, listing = _json_call(base + "/api/library?query=movie", headers=admin)
        assert listing["total"] == 1 and listing["items"][0]["name"] == "movie.mp4"
        item = listing["items"][0]
        _status, renamed = _json_call(base + f"/api/library/{item['id']}/rename", {"name": "renamed"}, admin)
        assert Path(renamed["item"]["path"]).name == "renamed.mp4"
        with pytest.raises(HTTPError) as exc:
            _json_call(base + f"/api/library/{item['id']}", headers=admin, method="DELETE")
        assert exc.value.code == 400
        _status, deleted = _json_call(base + f"/api/library/{item['id']}?confirm=1", headers=admin, method="DELETE")
        assert deleted["deleted"] is True

        _status, summary = _json_call(base + "/api/analytics/summary", headers=admin)
        assert summary["ok"] is True and "downloads_total" in summary
        _status, daily = _json_call(base + "/api/analytics/daily?days=7", headers=admin)
        assert isinstance(daily, list) and len(daily) == 7
        with urlopen(base + f"/api/analytics/export?report=daily&format=csv&days=3&token={login['token']}", timeout=5) as response:
            assert response.read().decode("utf-8").startswith("date,ok,failed,downloads,bytes")

        _status, backup = _json_call(base + "/api/backups", {"kind": "manual"}, admin)
        assert backup["ok"] and backup["verified"]
        _status, listed = _json_call(base + "/api/backups", headers=admin)
        assert any(row["path"] == backup["path"] for row in listed["items"])
        _status, verified = _json_call(base + "/api/backups/verify", {"path": backup["path"]}, admin)
        assert verified["ok"] is True

        _status, sched = _json_call(base + "/api/scheduler", headers=admin)
        assert sched["ok"] and sched["windows"] == []
        _status, updated = _json_call(
            base + "/api/scheduler", {"windows": "mon-fri 02:00-06:00", "timezone": "Asia/Tehran", "enabled": True, "concurrency": 2}, admin
        )
        assert "mon-fri" in updated["description"] and updated["timezone"] == "Asia/Tehran"
        with pytest.raises(HTTPError) as exc:
            _json_call(base + "/api/scheduler", {"windows": "99:99-00:00"}, admin)
        assert exc.value.code == 400
        _status, cycle = _json_call(base + "/api/scheduler/run", {"force": True}, admin)
        assert cycle["ok"] is True

        _status, profiles = _json_call(base + "/api/conversions/profiles", headers=admin)
        assert "youtube_1080" in profiles["items"] and "instagram_reels" in profiles["items"]
        _status, saved = _json_call(
            base + "/api/conversions/profiles", {"name": "api_tiny", "definition": {"ext": "mp4", "args": ["-c:v", "mpeg4"]}}, admin
        )
        assert saved["item"]["name"] == "api_tiny"
        _status, jobs = _json_call(base + "/api/conversions/add", {"sources": [str(ctx.tmp_path / "nope.mp4")], "preset": "api_tiny"}, admin)
        assert len(jobs["items"]) == 1
        _status, conv_run = _json_call(base + "/api/conversions/run", {}, admin)
        assert conv_run["results"][0]["ok"] is False
        _status, retried = _json_call(base + "/api/conversions/retry", {}, admin)
        assert retried["reset"] == 1
        _status, cleared = _json_call(base + "/api/conversions/clear", {"all": True}, admin)
        assert cleared["removed"] == 1

        _status, extractors = _json_call(base + "/api/extractors", headers=admin)
        assert {"instagram", "tiktok", "x", "spotify", "ytdlp"} <= {row["name"] for row in extractors["items"]}
        _status, oauth = _json_call(base + "/api/oauth", headers=admin)
        assert {row["provider"] for row in oauth["items"]} == {"google", "dropbox"}
        _status, client = _json_call(base + "/api/oauth/google/client", {"client_id": "cid"}, admin)
        assert client["configured"] is True
        _status, url = _json_call(base + "/api/oauth/google/authorize", {"redirect_uri": "http://127.0.0.1:9/cb"}, admin)
        assert "accounts.google.com" in url["url"] and url["state"] and url["code_verifier"]
        with pytest.raises(HTTPError) as exc:
            _json_call(base + "/api/media/scenes", {"src": str(ctx.tmp_path / "missing.mp4")}, admin)
        assert exc.value.code == 400
    finally:
        ctx.close()


def test_dashboard_html_has_all_pages():
    from mediavault.webui import dashboard_html

    html = dashboard_html()
    for marker in (
        "page-dashboard", "page-downloads", "page-library", "page-history", "page-settings",
        "page-users", "page-devices", "page-backups", "page-workers", "/api/auth/login",
        "viewport", "prefers-color-scheme", "MrAmirRezaie",
    ):
        assert marker in html


def test_cli_phase2_commands(tmp_path, capsys):
    from mediavault.cli import main

    db = str(tmp_path / "cli.db")
    cfg = str(tmp_path / "cfg.json")
    libdir = tmp_path / "lib"
    libdir.mkdir()
    (libdir / "one.mp4").write_bytes(b"data")
    (libdir / "two.mp3").write_bytes(b"more data")
    assert main(["db", "init", "--db", db]) == 0 and main(["db", "check", "--db", db]) == 0
    assert "Integrity check: ok" in capsys.readouterr().out
    assert main(["users", "create", "alice", "--role", "admin", "--password", "AlicePass1!", "--db", db]) == 0
    assert "alice" in capsys.readouterr().out
    assert main(["users", "list", "--db", db]) == 0
    assert "alice" in capsys.readouterr().out
    assert main(["users", "token", "alice", "--name", "ci", "--db", db]) == 0
    assert "mvd_" in capsys.readouterr().out
    assert main(["library", "scan", "--dir", str(libdir), "--db", db]) == 0
    assert "Added 2" in capsys.readouterr().out
    assert main(["library", "list", "--db", db, "--dir", str(libdir)]) == 0
    out = capsys.readouterr().out
    assert "one.mp4" in out and "Total: 2" in out
    assert main(["analytics", "summary", "--db", db, "--dir", str(libdir)]) == 0
    assert "Downloads" in capsys.readouterr().out
    assert main(["analytics", "export", "--report", "daily", "--format", "csv", "--output", str(tmp_path / "r.csv"), "--db", db]) == 0
    assert "date," in (tmp_path / "r.csv").read_text(encoding="utf-8")
    assert main(["dbbackup", "create", "--db", db, "--dir", str(tmp_path / "bk"), "--config-file", cfg]) == 0
    assert "verified" in capsys.readouterr().out
    assert main(["schedule", "set", "--windows", "mon-fri 02:00-06:00", "--tz", "Asia/Tehran", "--enable", "--db", db, "--config-file", cfg]) == 0
    out = capsys.readouterr().out
    assert "mon-fri 02:00-06:00" in out and "Asia/Tehran" in out
    assert main(["conversions", "profiles", "--db", db]) == 0
    assert "youtube_1080" in capsys.readouterr().out
    assert main(["extractors"]) == 0 and "instagram" in capsys.readouterr().out
    assert main(["oauth", "status", "dropbox", "--db", db]) == 0
    assert "Dropbox" in capsys.readouterr().out


def test_torrent_module_reports_missing_dependency(tmp_path):
    if torrent_available():
        pytest.skip("libtorrent is installed")
    with pytest.raises(TorrentUnavailableError):
        TorrentEngine(tmp_path)
