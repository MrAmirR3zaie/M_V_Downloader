"""Tests for version 2.3.0 features."""

from __future__ import annotations

import importlib
import io
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.request import Request, urlopen

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import mv_downloader  # noqa: E402
from mv_downloader import Config, CookieVault, DownloadQueue, MVDownloader, TranslationMemory  # noqa: E402
from mv_downloader import (  # noqa: E402
    chunks,
    completion,
    ffmpeg_tools,
    health,
    output,
    subtitles,
    suggest,
    summarize,
)
import importlib  # noqa: E402

vault_mod = importlib.import_module("mv_downloader.vault")
from mv_downloader.cli import main  # noqa: E402
from mv_downloader.exceptions import MVDError  # noqa: E402
from mv_downloader.models import DownloadResult, MediaType  # noqa: E402

SAMPLE_SRT = """1
00:00:01,000 --> 00:00:03,000
Hello world this is a test

2
00:00:04,000 --> 00:00:06,000
Second line about python code

3
00:01:10,000 --> 00:01:12,000
New chapter starts here now

4
00:01:15,000 --> 00:01:17,000
Last line of the file
"""


# ---------------------------------------------------------------- chunks
class _RangeHandler(BaseHTTPRequestHandler):
    payload = b"0123456789abcdef" * 1024
    support_ranges = True

    def do_GET(self):  # noqa: N802
        range_header = self.headers.get("Range")
        if not self.support_ranges or not range_header:
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.payload)))
            self.end_headers()
            self.wfile.write(self.payload)
            return
        start_text, end_text = range_header.split("=")[1].split("-", 1)
        start = int(start_text)
        end = min(int(end_text) if end_text else len(self.payload) - 1, len(self.payload) - 1)
        body = self.payload[start : end + 1]
        self.send_response(206)
        self.send_header("Content-Range", f"bytes {start}-{end}/{len(self.payload)}")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


class _NoRangeHandler(_RangeHandler):
    support_ranges = False


def _serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, server.server_address[1]


def test_chunks_download_and_progress(tmp_path):
    server, thread, port = _serve(_RangeHandler)
    try:
        seen = []
        target = tmp_path / "joined.bin"
        result = chunks.download_in_chunks(
            f"http://127.0.0.1:{port}/file.bin",
            target,
            parts=4,
            timeout=5,
            progress=lambda done, total: seen.append((done, total)),
        )
        assert result == target
        assert target.read_bytes() == _RangeHandler.payload
        assert seen and seen[-1][0] == len(_RangeHandler.payload)
        assert len(seen[-1]) == 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_chunks_uses_proxies_in_turn(monkeypatch, tmp_path):
    used = []
    payload = b"x" * 100

    class FakeResponse:
        def __init__(self, data, start):
            self.data = data
            self.status = 206
            self.headers = {"Content-Range": f"bytes {start}-{start + len(data) - 1}/{len(payload)}"}

        def read(self, size=-1):
            if not self.data:
                return b""
            if size is None or size < 0:
                chunk, self.data = self.data, b""
            else:
                chunk, self.data = self.data[:size], self.data[size:]
            return chunk

        def getcode(self):
            return self.status

        def close(self):
            return None

    def fake_open(url, start, end, proxy, headers, timeout, retries=2):
        used.append(proxy)
        return FakeResponse(payload[start : end + 1], start)

    monkeypatch.setattr(chunks, "_open_range", fake_open)
    target = tmp_path / "p.bin"
    chunks.download_in_chunks("http://e.com/f", target, parts=4, proxies=["http://p1", "http://p2"], timeout=1)
    assert target.read_bytes() == payload
    # probe + 4 parts rotate through the proxies
    assert used[0] == "http://p1"
    assert set(used[1:]) == {"http://p1", "http://p2"}


def test_chunks_errors(tmp_path):
    server, thread, port = _serve(_NoRangeHandler)
    try:
        with pytest.raises(MVDError, match="ranged"):
            chunks.download_in_chunks(f"http://127.0.0.1:{port}/f", tmp_path / "x.bin", parts=2, timeout=5)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    with pytest.raises(MVDError):
        chunks.download_in_chunks("http://127.0.0.1:1/f", tmp_path / "y", parts=0)


# ---------------------------------------------------------------- summarize and suggest
def test_summarize_text_and_chapters():
    text = SAMPLE_SRT
    summary = summarize.summarize_text(text, max_sentences=2)
    assert summary
    assert len(summarize.split_sentences(summary)) <= 2
    assert summarize.summarize_text("") == ""
    short = "One. Two."
    assert summarize.summarize_text(short, max_sentences=5) == "One. Two."

    chapters = summarize.build_chapters(text, interval_seconds=60)
    assert len(chapters) == 2
    assert chapters[0]["time"] == "00:01"
    assert chapters[1]["time"] == "01:10"
    assert "chapter" in chapters[1]["title"].lower()
    listing = summarize.chapters_to_text(chapters)
    assert "00:01" in listing and "01:10" in listing
    assert summarize.build_chapters("not a subtitle", 60) == []


def test_suggest_title_description():
    data = suggest.suggest_title_description(
        {
            "title": "Python Tutorial",
            "uploader": "Code Channel",
            "duration": 125,
            "tags": ["python", "Python", "code", "tutorial"],
        }
    )
    assert data["title"] == "Python Tutorial - Code Channel"
    assert "Code Channel" in data["description"]
    assert "02:05" in data["description"]
    assert "python" in data["tags"] and "code" in data["tags"]
    assert "MrAmirRezaie" in data["description"]
    plain = suggest.suggest_title_description({"title": "Only Title"})
    assert plain["title"] == "Only Title"
    assert len(plain["tags"]) <= 15


# ---------------------------------------------------------------- queue priority and schedule
def test_queue_priority_and_schedule(tmp_path):
    queue = DownloadQueue(tmp_path / "q.json")
    now = "2026-06-01 12:00:00"
    low = queue.add("https://e.ru/1", priority=1, scheduled_for="2026-06-01 11:00:00")
    high = queue.add("https://e.ru/2", priority=9, scheduled_for="2026-06-01 11:30:00")
    plain = queue.add("https://e.ru/3")
    future = queue.add("https://e.ru/4", priority=100, scheduled_for="2030-01-01 10:00:00")
    ordered = queue.ordered_pending(now=now)
    assert [item["id"] for item in ordered] == [low["id"], high["id"], plain["id"]]
    assert future["id"] not in [item["id"] for item in ordered]
    assert queue.next_scheduled() == "2030-01-01 10:00:00"

    with pytest.raises(ValueError):
        queue.add("https://e.ru/5", scheduled_for="tomorrow")
    with pytest.raises(ValueError):
        queue.add("  ")

    calls = []

    class FakeDownloader:
        def download(self, url, media_type=MediaType.VIDEO, **kwargs):
            calls.append(url)
            return DownloadResult(url=url, ok=True, media_type=media_type)

    results = queue.run(FakeDownloader())
    assert [r.url for r in results] == ["https://e.ru/1", "https://e.ru/2", "https://e.ru/3"]
    assert [r.url for r in results] == calls and "https://e.ru/4" not in calls
    assert queue.items()[3]["status"] == "pending"

    # Priority ordering also works with no schedules.
    queue.clear(include_pending=True)
    queue.add("https://e.ru/a", priority=1)
    queue.add("https://e.ru/b", priority=5)
    assert [item["url"] for item in queue.ordered_pending()] == ["https://e.ru/b", "https://e.ru/a"]


# ---------------------------------------------------------------- subtitles extras
def test_translate_text_fallback_and_errors(monkeypatch):
    def bad(*args, **kwargs):
        raise MVDError("down")

    def good(text, src, tgt, timeout=10.0):
        return f"[{tgt}]{text}"

    monkeypatch.setattr(subtitles, "SERVICES", {"bad": bad, "good": good})
    assert subtitles.translate_text("hi", "auto", "fa") == "[fa]hi"
    assert subtitles.translate_text("hi", "auto", "fa", service="good") == "[fa]hi"
    with pytest.raises(MVDError):
        subtitles.translate_text("hi", "auto", "fa", service="bad")
    with pytest.raises(MVDError):
        subtitles.translate_text("hi", "auto", "fa", service="nope")
    monkeypatch.setattr(subtitles, "SERVICES", {"bad": bad})
    with pytest.raises(MVDError, match="All translation services failed"):
        subtitles.translate_text("hi", "auto", "fa")


def test_translation_memory_and_file(tmp_path):
    memory_path = tmp_path / "memory.json"
    calls = []

    def fake_translator(text, src, tgt):
        calls.append(text)
        return f"[{tgt}]{text}"

    src = tmp_path / "sub.en.srt"
    src.write_text(SAMPLE_SRT, encoding="utf-8")
    out = subtitles.translate_srt_file(
        src, "fa", translator=fake_translator, memory=memory_path, source_lang="en"
    )
    assert out.name == "sub.en.fa.srt"
    assert any(text == "Hello world this is a test" for text in calls)
    saved = json.loads(memory_path.read_text(encoding="utf-8"))
    assert saved

    # A second run uses the memory and does not call the translator.
    calls.clear()
    again = subtitles.translate_srt_file(
        src, "fa", output=tmp_path / "again.srt", translator=fake_translator, memory=memory_path, source_lang="en"
    )
    assert again.read_text(encoding="utf-8") == out.read_text(encoding="utf-8")
    # The fake translator still gets called only for missing lines; all lines are cached.
    memory = TranslationMemory(memory_path)
    assert len(memory) == len(saved)
    assert memory.get("en", "fa", "Hello world this is a test") == "[fa]Hello world this is a test"
    assert memory.get("en", "fa", "not in memory") is None
    # Unknown source language: the cache key differs, so the translator is called again.
    calls.clear()
    subtitles.translate_srt_file(
        src, "fa", output=tmp_path / "auto.srt", translator=fake_translator, memory=memory_path
    )
    assert calls, "expected a miss for a different source language key"

    with pytest.raises(ValueError):
        subtitles.translate_srt(SAMPLE_SRT, "")
    with pytest.raises(MVDError):
        subtitles.translate_srt("no cues here", "fa", translator=fake_translator)


def test_detect_language_and_search_subtitles(tmp_path):
    assert subtitles.detect_language(SAMPLE_SRT) == "en"
    assert subtitles.detect_language("سلام دنیا چطور هستی") == "fa"
    assert subtitles.detect_language("مرحبا بالعالم") == "ar"
    assert subtitles.detect_language("Привет мир") == "ru"
    assert subtitles.detect_language("12345 ...") is None

    folder = tmp_path / "subs"
    folder.mkdir()
    (folder / "a.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHello Needle\n", encoding="utf-8")
    (folder / "b.vtt").write_text("WEBVTT\n\n00:00.000 --> 00:01.000\nnothing here\n", encoding="utf-8")
    rows = subtitles.search_subtitles(folder, "needle")
    assert len(rows) == 1 and "a.srt" in rows[0]["file"] and rows[0]["line"] == 3
    assert subtitles.search_subtitles(folder, "  ") == []
    assert subtitles.search_subtitles(folder, "needle", limit=1) == rows
    with pytest.raises(MVDError):
        subtitles.search_subtitles(tmp_path / "missing", "x")


# ---------------------------------------------------------------- ffmpeg extras
@pytest.fixture()
def fake_ffmpeg(monkeypatch, tmp_path):
    calls = []

    def fake_run(args, ffmpeg_location=None, timeout=None):
        calls.append([str(a) for a in args])
        return mock.MagicMock(returncode=0)

    monkeypatch.setattr(ffmpeg_tools, "run_ffmpeg", fake_run)
    src = tmp_path / "in.mp4"
    src.write_bytes(b"v")
    return calls, src, tmp_path


def test_escape_filter_path_windows_drive():
    assert ffmpeg_tools._escape_filter_path(Path("C:/tmp/s:1.srt")) == "C\\:/tmp/s\\:1.srt"


def test_ffmpeg_burn_silence_image_text(fake_ffmpeg):
    calls, src, tmp = fake_ffmpeg
    name = "sub.srt" if os.name == "nt" else "s:1.srt"
    srt = tmp / name
    srt.write_text("x", encoding="utf-8")

    out = ffmpeg_tools.burn_subtitles(src, srt, tmp / "burn.mp4", force_style="FontSize=24")
    assert out == tmp / "burn.mp4"
    joined = " ".join(calls[-1])
    assert "subtitles=" in joined and "FontSize=24" in joined
    if os.name != "nt":
        assert "s\\:1.srt" in joined

    ffmpeg_tools.remove_silence(src, tmp / "clean.mp3", threshold_db=-40, min_duration=0.8)
    joined = " ".join(calls[-1])
    assert "silenceremove=start_periods=1" in joined and "-40dB" in joined
    with pytest.raises(MVDError):
        ffmpeg_tools.remove_silence(src, tmp / "x.mp3", min_duration=0)

    image = tmp / "pic.png"
    image.write_bytes(b"i")
    ffmpeg_tools.convert_image(image, tmp / "small.jpg", width=320, height=180, quality=85)
    joined = " ".join(calls[-1])
    assert "scale=320:180" in joined and "-q:v" in joined

    ffmpeg_tools.add_text(
        src, tmp / "titled.mp4", "Hello: 100% it's", position="top", size=28, color="yellow",
        start=5, end=10, font="/tmp/font.ttf",
    )
    joined = " ".join(calls[-1])
    assert "drawtext=" in joined and "expansion=none" in joined
    assert "Hello\\: 100\\% it\\'s" in joined
    assert "fontfile='/tmp/font.ttf'" in joined and "between(t,5,10)" in joined
    assert "alpha=" in joined and "fontcolor=yellow" in joined
    with pytest.raises(MVDError):
        ffmpeg_tools.add_text(src, tmp / "x.mp4", "  ")
    with pytest.raises(MVDError):
        ffmpeg_tools.add_text(src, tmp / "x.mp4", "hi", start=5, end=2)
    with pytest.raises(MVDError):
        ffmpeg_tools.add_text(src, tmp / "x.mp4", "hi", start=-1)


def test_add_text_falls_back_to_ass_when_drawtext_missing(tmp_path, monkeypatch):
    calls = []

    def fake_run(args, ffmpeg_location=None, timeout=None):
        calls.append([str(a) for a in args])
        if "drawtext=" in " ".join(str(a) for a in args):
            raise ffmpeg_tools.MVDError("ffmpeg failed: Error opening output files: Filter not found")
        return mock.MagicMock(returncode=0)

    monkeypatch.setattr(ffmpeg_tools, "run_ffmpeg", fake_run)
    src = tmp_path / "in.mp4"
    src.write_bytes(b"v")
    out = ffmpeg_tools.add_text(src, tmp_path / "titled.mp4", "Hello", size=30, start=1, end=3)
    assert out == tmp_path / "titled.mp4"
    assert len(calls) == 2
    joined = " ".join(calls[-1])
    assert "subtitles=" in joined and ".mvd_text_titled.ass" in joined
    assert not (tmp_path / ".mvd_text_titled.ass").exists()


def test_ffmpeg_resize_rotate_compress_concat_convert(fake_ffmpeg, monkeypatch):
    calls, src, tmp = fake_ffmpeg
    ffmpeg_tools.resize_video(src, tmp / "r1.mp4", width=1280, height=720)
    joined = " ".join(calls[-1])
    assert "scale=1280:720:force_original_aspect_ratio=decrease" in joined and "pad=1280:720" in joined

    ffmpeg_tools.resize_video(src, tmp / "r2.mp4", width=1280, height=720, keep_aspect=False)
    assert "scale=1280:720" in " ".join(calls[-1]) and "pad=" not in " ".join(calls[-1])

    ffmpeg_tools.resize_video(src, tmp / "r3.mp4", height=480)
    assert "scale=-2:480" in " ".join(calls[-1])
    with pytest.raises(MVDError):
        ffmpeg_tools.resize_video(src, tmp / "r4.mp4")

    ffmpeg_tools.rotate_video(src, tmp / "rot.mp4", 90)
    assert "transpose=1" in " ".join(calls[-1])
    ffmpeg_tools.rotate_video(src, tmp / "rot.mp4", 180)
    assert "hflip,vflip" in " ".join(calls[-1])
    ffmpeg_tools.rotate_video(src, tmp / "rot.mp4", 270)
    assert "transpose=2" in " ".join(calls[-1])
    with pytest.raises(MVDError):
        ffmpeg_tools.rotate_video(src, tmp / "rot.mp4", 45)

    ffmpeg_tools.compress_video(src, tmp / "c1.mp4", crf=30, preset="fast")
    joined = " ".join(calls[-1])
    assert "-c:v libx264" in joined and "-crf 30" in joined and "-preset fast" in joined

    monkeypatch.setattr(ffmpeg_tools, "detect_gpu_encoders", lambda loc=None: {"h264": "h264_videotoolbox", "hevc": "hevc_videotoolbox"})
    ffmpeg_tools.compress_video(src, tmp / "c2.mp4", crf=26, gpu=True)
    joined = " ".join(calls[-1])
    assert "h264_videotoolbox" in joined and "-q:v 26" in joined
    ffmpeg_tools.compress_video(src, tmp / "c3.mp4", crf=26, gpu="hevc")
    assert "hevc_videotoolbox" in " ".join(calls[-1])
    monkeypatch.setattr(ffmpeg_tools, "detect_gpu_encoders", lambda loc=None: {"h264": None, "hevc": None})
    with pytest.raises(MVDError):
        ffmpeg_tools.compress_video(src, tmp / "c4.mp4", gpu=True)
    with pytest.raises(MVDError):
        ffmpeg_tools.compress_video(src, tmp / "c5.mp4", crf=99)

    other = tmp / "in2.mp4"
    other.write_bytes(b"v2")
    out = ffmpeg_tools.concat_media([src, other], tmp / "joined.mp4")
    assert out == tmp / "joined.mp4"
    joined = " ".join(calls[-1])
    assert "-f concat" in joined and "-safe 0" in joined and "-c copy" in joined
    assert not (tmp / "joined.mp4.concat.txt").exists()
    with pytest.raises(MVDError):
        ffmpeg_tools.concat_media([src], tmp / "one.mp4")

    ffmpeg_tools.convert_media(src, tmp / "out.m4a")
    joined = " ".join(calls[-1])
    assert joined.startswith("-i ") and "out.m4a" in joined
    ffmpeg_tools.convert_media(src, tmp / "out.gif")
    assert "palettegen" in " ".join(calls[-1])


def test_detect_gpu_encoders(monkeypatch):
    monkeypatch.setattr(ffmpeg_tools, "require_ffmpeg", lambda loc=None: "ffmpeg")
    listing = " V....D h264_nvenc NVIDIA\n V....D h264_videotoolbox VideoToolbox\n V....D hevc_qsv Intel\n"
    with mock.patch.object(ffmpeg_tools.subprocess, "run", return_value=mock.MagicMock(stdout=listing)):
        found = ffmpeg_tools.detect_gpu_encoders()
    assert found == {"h264": "h264_videotoolbox", "hevc": "hevc_qsv"}
    with mock.patch.object(ffmpeg_tools.subprocess, "run", return_value=mock.MagicMock(stdout="")):
        assert ffmpeg_tools.detect_gpu_encoders() == {"h264": None, "hevc": None}
    with mock.patch.object(ffmpeg_tools.subprocess, "run", side_effect=OSError("x")):
        assert ffmpeg_tools.detect_gpu_encoders() == {"h264": None, "hevc": None}


# ---------------------------------------------------------------- downloader extras
def _fake_extract(tmp_path, name="out.mp4"):
    def fake(url, opts):
        target = tmp_path / name
        target.write_bytes(b"v")
        return {"title": "T", "requested_downloads": [{"filepath": str(target)}]}

    return fake


def test_convert_to_option(tmp_path):
    dl = MVDownloader(output_dir=tmp_path, convert_to="mp3")
    converted_target = tmp_path / "out.mp3"

    def fake_convert(src, dst, ffmpeg_location=None):
        Path(dst).write_bytes(b"a")
        return Path(dst)

    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=_fake_extract(tmp_path)):
            with mock.patch("mv_downloader.ffmpeg_tools.convert_media", side_effect=fake_convert) as conv:
                result = dl.video("https://e.com/v", fmt="mp4")
    assert result.ok and result.path == converted_target.resolve()
    assert not (tmp_path / "out.mp4").exists()
    assert conv.call_args[0][0] == tmp_path / "out.mp4"

    # Same extension: no conversion.
    dl_same = MVDownloader(output_dir=tmp_path, convert_to="mp4")
    with mock.patch.object(dl_same, "_require_ffmpeg"):
        with mock.patch.object(dl_same, "_extract", side_effect=_fake_extract(tmp_path, "already.mp4")):
            same = dl_same.video("https://e.com/v", fmt="mp4")
    assert same.ok and same.path == (tmp_path / "already.mp4").resolve()

    dl_bad = MVDownloader(output_dir=tmp_path, convert_to="mp3")
    with mock.patch.object(dl_bad, "_require_ffmpeg"):
        with mock.patch.object(dl_bad, "_extract", side_effect=_fake_extract(tmp_path, "bad.mp4")):
            with mock.patch("mv_downloader.ffmpeg_tools.convert_media", side_effect=MVDError("ffmpeg broke")):
                failed = dl_bad.video("https://e.com/v", fmt="mp4")
    assert failed.ok is False and "Conversion to mp3 failed" in failed.error


def test_clip_modes_and_format_id(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=_fake_extract(tmp_path, "clip.mp3")) as extract:
            result = dl.clip("https://e.com/v", start=10, end=20, mode="audio", fmt="mp4")
    assert result.ok and result.media_type == MediaType.CLIP
    opts = extract.call_args[0][1]
    assert opts["format"] == "bestaudio/best"
    assert opts["postprocessors"][0]["preferredcodec"] == "mp3"
    assert opts["download_ranges"]({}, None) == [{"start_time": 10.0, "end_time": 20.0}]

    source = tmp_path / "mute_src.mp4"
    source.write_bytes(b"v")

    def fake_remove(src, dst, ffmpeg_location=None):
        Path(dst).write_bytes(b"muted")
        return Path(dst)

    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=_fake_extract(tmp_path, "mute_src.mp4")):
            with mock.patch("mv_downloader.ffmpeg_tools.remove_audio", side_effect=fake_remove) as rem:
                mute = dl.clip("https://e.com/v", start=1, end=2, mode="video", fmt="mp4")
    assert rem.called and mute.ok
    assert mute.path.read_bytes() == b"muted"

    assert dl.clip("https://e.com/v", mode="weird").ok is False

    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=_fake_extract(tmp_path, "fid.mp4")) as extract2:
            chosen = dl.video("https://e.com/v", fmt="mp4", format_id="137+140")
    assert chosen.ok and extract2.call_args[0][1]["format"] == "137+140"


def test_summary_suggest_history_and_chunked(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    srt = tmp_path / "sub.en.srt"
    srt.write_text(SAMPLE_SRT, encoding="utf-8")

    class _SubDownloader(MVDownloader):
        def subtitles(self, url, **kwargs):
            return DownloadResult(url=url, ok=True, path=srt, title="V", media_type=MediaType.SUBTITLES)

    sub_dl = _SubDownloader(output_dir=tmp_path)
    result = sub_dl.summary("https://e.com/v", max_sentences=2, chapter_interval=60)
    assert result.ok and result.path == tmp_path / "sub.en.summary.txt"
    assert result.path.read_text(encoding="utf-8").strip()
    chapters_file = tmp_path / "sub.en.chapters.txt"
    assert chapters_file.is_file() and "01:10" in chapters_file.read_text(encoding="utf-8")
    assert len(result.info["chapters"]) == 2

    class _BadSub(MVDownloader):
        def subtitles(self, url, **kwargs):
            return DownloadResult(url=url, ok=False, error="no subs")

    assert _BadSub(output_dir=tmp_path).summary("https://e.com/v").ok is False

    with mock.patch.object(dl, "info", return_value={"title": "Song", "uploader": "Singer", "duration": 60}):
        data = dl.suggest("https://e.com/v")
    assert data["title"] == "Song - Singer"

    history_file = tmp_path / "hist.jsonl"
    dl_hist = MVDownloader(output_dir=tmp_path, history_file=history_file)
    dl_hist._append_history(DownloadResult(url="https://e.com/song", ok=True, title="My Song", path=tmp_path / "s.mp3"))
    dl_hist._append_history(DownloadResult(url="https://e.com/other", ok=False, error="Song not found"))
    assert len(dl_hist.search_history("song")) == 2
    assert len(dl_hist.search_history("SONG", limit=1)) == 1
    assert dl_hist.search_history("zzz") == []

    def fake_chunks(url, target, **kwargs):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_bytes(b"joined")
        return Path(target)

    dl_chunks = MVDownloader(output_dir=tmp_path, proxies=["http://p1", "http://p2"])
    with mock.patch("mv_downloader.downloader.download_in_chunks", side_effect=fake_chunks) as chunk_mock:
        ok = dl_chunks.chunked("https://e.com/file.mp4", parts=3)
    assert ok.ok and ok.path == (tmp_path / "file.mp4").resolve()
    assert chunk_mock.call_args.kwargs["parts"] == 3
    assert chunk_mock.call_args.kwargs["proxies"] == ["http://p1", "http://p2"]
    with mock.patch("mv_downloader.downloader.download_in_chunks", side_effect=MVDError("no range")):
        bad = dl_chunks.chunked("https://e.com/file.mp4", output=tmp_path / "x.bin")
    assert bad.ok is False and "no range" in bad.error


def test_vault_cookiefile_and_partial_files(tmp_path, monkeypatch):
    vault_path = tmp_path / "vault.json"
    monkeypatch.setenv("MVD_VAULT_PATH", str(vault_path))
    monkeypatch.setenv("MVD_VAULT_PASSWORD", "secret-pass")
    vault = CookieVault()
    cookie_text = "# Netscape HTTP Cookie File\n.example.com\tTRUE\t/\tFALSE\t0\tsid\tabc\n"
    vault.save_cookies("browser", cookie_text.encode("utf-8"))
    assert vault.names() == ["browser"]
    assert "secret-pass" not in vault_path.read_text(encoding="utf-8")

    dl = MVDownloader(output_dir=tmp_path, cookiefile="vault://browser")
    captured = {}

    def fake_extract(url, opts):
        path = Path(opts["cookiefile"])
        captured["path"] = path
        captured["content"] = path.read_text(encoding="utf-8")
        target = tmp_path / "v.mp4"
        target.write_bytes(b"v")
        return {"title": "V", "requested_downloads": [{"filepath": str(target)}]}

    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=fake_extract):
            result = dl.video("https://e.com/v", fmt="mp4")
    assert result.ok
    assert captured["content"] == cookie_text
    assert captured["path"].exists()
    dl._cleanup_temp_cookies()
    assert not captured["path"].exists()

    from mv_downloader.utils import scan_partial_files

    (tmp_path / "a.mp4.part").write_bytes(b"1")
    (tmp_path / "b.part").write_bytes(b"22")
    (tmp_path / "c.mp4").write_bytes(b"333")
    partials = scan_partial_files(tmp_path)
    assert len(partials) == 2
    assert scan_partial_files(tmp_path / "missing") == []


# ---------------------------------------------------------------- vault
def test_vault_encrypt_decrypt_and_crud(tmp_path):
    record = vault_mod.encrypt_bytes(b"hello cookies", "pw")
    assert "hello cookies" not in json.dumps(record)
    assert vault_mod.decrypt_bytes(record, "pw") == b"hello cookies"
    with pytest.raises(MVDError):
        vault_mod.decrypt_bytes(record, "wrong")
    with pytest.raises(MVDError):
        vault_mod.decrypt_bytes({"salt": "x"}, "pw")
    with pytest.raises(MVDError):
        vault_mod.encrypt_bytes(b"x", "")

    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("cookie-data", encoding="utf-8")
    vault = CookieVault(tmp_path / "vault.json", password="pw")
    vault.save_cookies("first", cookie_file)
    vault.save_cookies("second", "plain text")
    assert vault.names() == ["first", "second"]
    assert "first" in vault and "third" not in vault
    assert vault.load_cookies("first") == b"cookie-data"
    assert vault.load_cookies("second") == b"plain text"
    exported = vault.export_cookies("first", tmp_path / "out.txt")
    assert exported.read_text(encoding="utf-8") == "cookie-data"
    assert vault.remove("second") is True
    assert vault.remove("second") is False
    with pytest.raises(MVDError):
        vault.load_cookies("missing")
    with pytest.raises(MVDError):
        vault.save_cookies("", "x")
    with pytest.raises(MVDError):
        CookieVault(tmp_path / "vault.json").load_cookies("first")  # no password
    broken = tmp_path / "bad.json"
    broken.write_text("{broken", encoding="utf-8")
    with pytest.raises(MVDError):
        CookieVault(broken)


# ---------------------------------------------------------------- output and completion
def test_output_colors_table_and_multi_progress():
    assert output.colorize("x", "green", force=True) == "\033[32mx\033[0m"
    assert output.colorize("x", "green", force=False, stream=io.StringIO()) == "x"
    assert output.colorize("x", "unknown", force=True) == "x"

    table = output.render_table(["id", "name"], [["1", "a"], ["22", "longer"]], use_color=False)
    lines = table.splitlines()
    assert lines[0].startswith("id") and "name" in lines[0]
    assert lines[1].split() == ["1", "a"] and lines[2].split() == ["22", "longer"]

    stream = io.StringIO()
    multi = output.MultiTerminalProgress(stream=stream, use_tty=False)
    hook = multi.auto_hook()
    hook({"status": "downloading", "filename": "a.mp3", "downloaded_bytes": 1, "total_bytes": 2})
    hook({"status": "downloading", "filename": "b.mp3", "downloaded_bytes": 2, "total_bytes": 4})
    assert len(multi.lines) == 2
    assert "a.mp3" in stream.getvalue() and "b.mp3" in stream.getvalue()
    multi.finish()
    assert multi._drawn == 0
    named = output.MultiTerminalProgress(stream=io.StringIO(), use_tty=False)
    named.hook_for("job")({"status": "finished", "filename": "x.mp3", "total_bytes": 5})
    assert "job" in named.lines
    disabled = output.MultiTerminalProgress(stream=io.StringIO(), use_tty=False, enabled=False)
    disabled.update("k", {"status": "finished", "filename": "x"})
    assert disabled.lines["k"]
    assert output.supports_color(io.StringIO()) is False
    assert output.status_color(True) == "green"


def test_completion_scripts():
    bash = completion.completion_script("bash")
    assert bash.startswith("# bash completion") and "complete -F" in bash and "vault" in bash
    zsh = completion.completion_script("zsh")
    assert "#compdef" in zsh and "compdef" in zsh
    fish = completion.completion_script("fish")
    assert "complete -c mv-downloader" in fish and "-a queue" in fish
    with pytest.raises(ValueError):
        completion.completion_script("powershell")


# ---------------------------------------------------------------- health
def test_health_check_and_report(monkeypatch, tmp_path):
    cfg_path = tmp_path / "cfg" / "config.json"
    monkeypatch.setattr(health, "default_config_path", lambda: cfg_path)
    monkeypatch.setattr(health, "find_ffmpeg", lambda: "/usr/bin/ffmpeg")
    monkeypatch.setattr(health, "check_ffmpeg", lambda: True)
    monkeypatch.setattr(health, "installed_ytdlp_version", lambda: "2025.01.01")
    report = health.health_check()
    assert report["ok"] is True
    assert report["checks"]["yt_dlp"]["detail"] == "2025.01.01"
    assert report["checks"]["ffmpeg"]["ok"] is True
    assert report["warnings"] == []

    monkeypatch.setattr(health, "check_ffmpeg", lambda: False)
    report2 = health.health_check()
    assert report2["ok"] is True and report2["warnings"] == ["ffmpeg"]

    monkeypatch.setattr(health, "installed_ytdlp_version", lambda: None)
    assert health.health_check()["ok"] is False

    body = health.collect_issue_body("boom", {"command": "mvdl video x"})
    assert "boom" in body and "MrAmirRezaie" in body and "command: mvdl video x" in body
    assert "What happened" in health.collect_issue_body()
    url = health.report_issue_url("My Bug", "line1\nline2", base_url="https://example.com/issues/new")
    assert url.startswith("https://example.com/issues/new?title=%5BBug%5D+My+Bug&body=")


# ---------------------------------------------------------------- server extras
class _FakeServerDownloader:
    def __init__(self, tmp_path):
        self.tmp_path = tmp_path

    def download(self, url, media_type=MediaType.VIDEO, **kwargs):
        if url == "https://boom":
            raise RuntimeError("boom")
        return DownloadResult(url=url, ok=True, path=self.tmp_path / "x.mp4", media_type=media_type)

    def history(self, limit=None):
        return [{"url": "https://example.com/1", "ok": True}][:limit]


def test_websocket_helpers():
    from mv_downloader.server import ProgressHub, websocket_accept, websocket_frame

    assert websocket_accept("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
    short = websocket_frame(b"hi")
    assert short == bytes([0x81, 2]) + b"hi"
    medium = websocket_frame(b"x" * 200)
    assert medium[0] == 0x81 and medium[1] == 126 and len(medium) == 4 + 200
    large = websocket_frame(b"x" * 70000)
    assert large[1] == 127 and len(large) == 10 + 70000

    hub = ProgressHub()
    hub.update("a", {"status": "downloading", "downloaded_bytes": 5})
    hub.hook_for("b")({"status": "finished"})
    snapshot = hub.snapshot()
    assert snapshot["a"]["downloaded_bytes"] == 5 and "b" in snapshot
    hub.update("a", "not a dict")
    assert hub.snapshot()["a"]["downloaded_bytes"] == 5
    hub.clear("a")
    assert "a" not in hub.snapshot()
    hub.clear()
    assert hub.snapshot() == {}


def test_web_server_queue_config_progress_ws(tmp_path):
    from mv_downloader.server import create_server

    queue = DownloadQueue(tmp_path / "q.json")
    cfg_path = tmp_path / "cfg.json"
    server = create_server(
        "127.0.0.1",
        0,
        downloader=_FakeServerDownloader(tmp_path),
        queue=queue,
        config_path=str(cfg_path),
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with urlopen(base + "/api/config", timeout=5) as resp:
            cfg_data = json.loads(resp.read().decode("utf-8"))
        assert cfg_data["audio_format"] == "mp3"

        req = Request(
            base + "/api/config",
            data=json.dumps({"audio_format": "flac"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=5) as resp:
            assert json.loads(resp.read().decode("utf-8"))["config"]["audio_format"] == "flac"
        assert Config(cfg_path).get("audio_format") == "flac"

        bad_cfg = Request(
            base + "/api/config",
            data=json.dumps({"not_a_setting": 1}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(Exception) as exc:
            urlopen(bad_cfg, timeout=5)
        assert "400" in str(exc.value)

        add_req = Request(
            base + "/api/queue/add",
            data=json.dumps(
                {"urls": ["https://e.com/1", "https://e.com/2"], "format": "mp4", "priority": 3,
                 "scheduled_for": "2030-01-01 00:00:00"}
            ).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(add_req, timeout=5) as resp:
            added = json.loads(resp.read().decode("utf-8"))
        assert added["ok"] and len(added["items"]) == 2
        assert added["items"][0]["priority"] == 3
        assert added["items"][0]["scheduled_for"] == "2030-01-01 00:00:00"

        with urlopen(base + "/api/queue", timeout=5) as resp:
            listed = json.loads(resp.read().decode("utf-8"))
        assert len(listed["items"]) == 2

        empty_req = Request(
            base + "/api/queue/add",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(Exception):
            urlopen(empty_req, timeout=5)

        # Move the schedule to the past so the jobs are due now.
        raw = json.loads((tmp_path / "q.json").read_text(encoding="utf-8"))
        for item in raw["items"]:
            item["scheduled_for"] = None
        (tmp_path / "q.json").write_text(json.dumps(raw), encoding="utf-8")
        queue.load()

        run_req = Request(
            base + "/api/queue/run",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(run_req, timeout=5) as resp:
            ran = json.loads(resp.read().decode("utf-8"))
        assert ran["ok"] and len(ran["results"]) == 2 and all(r["ok"] for r in ran["results"])

        clear_req = Request(
            base + "/api/queue/clear",
            data=json.dumps({"all": True}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(clear_req, timeout=5) as resp:
            assert json.loads(resp.read().decode("utf-8"))["removed"] == 2

        hub = server.mvd_state["hub"]
        hub.update("u1", {"status": "downloading", "downloaded_bytes": 5, "total_bytes": 10, "filename": "f.mp4"})
        with urlopen(base + "/api/progress", timeout=5) as resp:
            progress = json.loads(resp.read().decode("utf-8"))
        assert progress["files"]["u1"]["downloaded_bytes"] == 5

        with urlopen(base + "/", timeout=5) as resp:
            page = resp.read().decode("utf-8")
        assert "Live progress" in page and "Settings" in page and "WebSocket" in page

        # Raw WebSocket handshake and first frame.
        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        try:
            key = "dGhlIHNhbXBsZSBub25jZQ=="
            request = (
                "GET /ws HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            )
            sock.sendall(request.encode("ascii"))
            buffer = b""
            while b"\r\n\r\n" not in buffer:
                block = sock.recv(4096)
                assert block
                buffer += block
            head, rest = buffer.split(b"\r\n\r\n", 1)
            head_text = head.decode("latin-1")
            assert "101" in head_text
            assert "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=" in head_text
            while len(rest) < 2:
                rest += sock.recv(4096)
            length = rest[1] & 0x7F
            offset = 2
            if length == 126:
                while len(rest) < 4:
                    rest += sock.recv(4096)
                length = int.from_bytes(rest[2:4], "big")
                offset = 4
            while len(rest) < offset + length:
                rest += sock.recv(4096)
            payload = json.loads(rest[offset : offset + length].decode("utf-8"))
            assert payload["type"] == "progress"
            assert payload["files"]["u1"]["downloaded_bytes"] == 5
        finally:
            sock.close()

        with pytest.raises(Exception):
            urlopen(base + "/ws", timeout=5)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ---------------------------------------------------------------- CLI new commands
def test_cli_new_commands_basic(tmp_path, capsys, monkeypatch):
    # completion
    assert main(["completion", "bash"]) == 0
    assert "# bash completion" in capsys.readouterr().out
    assert main(["completion", "fish"]) == 0
    assert "complete -c" in capsys.readouterr().out

    # report-issue
    assert main(["report-issue", "Bug Title", "--error", "boom", "--base-url", "https://e.com/new"]) == 0
    url = capsys.readouterr().out.strip()
    assert url.startswith("https://e.com/new?") and "Bug" in url
    assert main(["report-issue", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert "url" in payload and "python" in payload["body"]

    # health
    report = {"ok": True, "checks": {"python": {"ok": True, "detail": "3.9"}, "yt_dlp": {"ok": True, "detail": "1"}}, "warnings": []}
    with mock.patch("mv_downloader.health.health_check", return_value=report):
        assert main(["health"]) == 0
    out = capsys.readouterr().out
    assert "python" in out and "ok" in out
    with mock.patch("mv_downloader.health.health_check", return_value={"ok": False, "checks": {"yt_dlp": {"ok": False, "detail": "missing"}}, "warnings": ["ffmpeg"]}):
        assert main(["health", "--network", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    # vault CLI
    vault_file = tmp_path / "vault.json"
    cookie = tmp_path / "cookies.txt"
    cookie.write_text("secret-cookie", encoding="utf-8")
    monkeypatch.setenv("MVD_VAULT_PASSWORD", "pw123")
    base = ["--vault-file", str(vault_file)]
    assert main(["vault", "save", "me", str(cookie), *base]) == 0
    assert "Saved" in capsys.readouterr().out
    assert main(["vault", "list", *base]) == 0
    assert "me" in capsys.readouterr().out
    exported = tmp_path / "out.txt"
    assert main(["vault", "export", "me", "--out", str(exported), *base]) == 0
    assert exported.read_text(encoding="utf-8") == "secret-cookie"
    capsys.readouterr()
    assert main(["vault", "remove", "me", *base]) == 0
    assert main(["vault", "list", *base]) == 0
    assert "empty" in capsys.readouterr().out
    assert main(["vault", "save", "x", *base]) == 2  # missing file


def test_cli_summarize_suggest_search_subs_chunks_concat(tmp_path, capsys):
    cfg = tmp_path / "config.json"
    srt = tmp_path / "s.en.srt"
    srt.write_text(SAMPLE_SRT, encoding="utf-8")

    result = DownloadResult(
        url="https://e.com/v",
        ok=True,
        path=tmp_path / "s.en.summary.txt",
        info={"summary": "Short summary.", "chapters": [{"time": "00:00", "title": "Intro"}]},
    )
    with mock.patch.object(MVDownloader, "summary", return_value=result):
        assert main(["summarize", "https://e.com/v", "--max-sentences", "2", "--config-file", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert "Short summary." in out and "Chapters:" in out and "00:00 Intro" in out
    with mock.patch.object(MVDownloader, "summary", return_value=result):
        assert main(["summarize", "https://e.com/v", "--json", "--no-config"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["summary"] == "Short summary." and data["chapters"]
    with mock.patch.object(MVDownloader, "summary", return_value=DownloadResult(url="u", ok=False, error="no subs")):
        assert main(["summarize", "https://e.com/v", "--no-config"]) == 1
    assert "no subs" in capsys.readouterr().err

    with mock.patch.object(
        MVDownloader,
        "suggest",
        return_value={"title": "Song - Singer", "description": "By: Singer", "tags": ["song", "music"]},
    ):
        assert main(["suggest", "https://e.com/v", "--no-config"]) == 0
    out = capsys.readouterr().out
    assert "Song - Singer" in out and "Tags: song, music" in out

    assert main(["search-subs", "new chapter", "-d", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "s.en.srt" in out and "New chapter" in out
    assert main(["search-subs", "zzzz", "-d", str(tmp_path)]) == 1
    assert "No matches" in capsys.readouterr().out
    with mock.patch("mv_downloader.subtitles.search_subtitles", return_value=[{"file": "f", "line": 1, "text": "x"}]):
        assert main(["search-subs", "x", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["file"] == "f"

    ok_result = DownloadResult(url="https://e.com/f.mp4", ok=True, path=tmp_path / "f.mp4")
    with mock.patch.object(MVDownloader, "chunked", return_value=ok_result) as chunk_mock:
        assert main(["chunks", "https://e.com/f.mp4", "--parts", "2", "--no-config"]) == 0
    assert chunk_mock.call_args.kwargs["parts"] == 2
    assert "OK" in capsys.readouterr().out

    a = tmp_path / "a.mp4"
    b = tmp_path / "b.mp4"
    a.write_bytes(b"a")
    b.write_bytes(b"b")
    with mock.patch.object(ffmpeg_tools, "concat_media", return_value=tmp_path / "all.mp4") as cat:
        assert main(["concat", str(tmp_path / "all.mp4"), str(a), str(b)]) == 0
    assert cat.call_args[0][0] == [str(a), str(b)]
    assert "OK" in capsys.readouterr().out


def test_cli_pick_history_search_queue_schedule_partial(tmp_path, capsys, monkeypatch):
    cfg = tmp_path / "config.json"
    rows = [
        {"format_id": "18", "ext": "mp4", "resolution": "640x360", "vcodec": "avc1", "filesize": 1000, "note": "360p"},
        {"format_id": "140", "ext": "m4a", "resolution": "audio only", "vcodec": "none", "filesize": None, "note": ""},
    ]
    ok_result = DownloadResult(url="https://e.com/v", ok=True, path=tmp_path / "out.mp4")
    with mock.patch.object(MVDownloader, "formats", return_value=rows):
        with mock.patch.object(MVDownloader, "video", return_value=ok_result) as video_mock:
            monkeypatch.setattr("builtins.input", lambda prompt="": "18")
            assert main(["pick", "https://e.com/v", "--no-config"]) == 0
    assert video_mock.call_args.kwargs["format_id"] == "18"
    out = capsys.readouterr().out
    assert "18" in out and "OK" in out
    with mock.patch.object(MVDownloader, "formats", return_value=rows):
        monkeypatch.setattr("builtins.input", lambda prompt="": "999")
        assert main(["pick", "https://e.com/v", "--no-config"]) == 2
    assert "Unknown format id" in capsys.readouterr().err
    with mock.patch.object(MVDownloader, "formats", return_value=rows):
        monkeypatch.setattr("builtins.input", lambda prompt="": "")
        assert main(["pick", "https://e.com/v", "--no-config"]) == 1
    with mock.patch.object(MVDownloader, "formats", return_value=[]):
        assert main(["pick", "https://e.com/v", "--no-config"]) == 1

    history_file = tmp_path / "hist.jsonl"
    dl_hist = MVDownloader(history_file=history_file)
    dl_hist._append_history(DownloadResult(url="https://e.com/song", ok=True, title="Song One"))
    dl_hist._append_history(DownloadResult(url="https://e.com/doc", ok=False, error="failed doc"))
    assert main(["history", "--file", str(history_file), "--search", "song"]) == 0
    out = capsys.readouterr().out
    assert "Song One" in out or "song" in out
    assert "doc" not in out

    qfile = tmp_path / "q.json"
    assert main(["queue", "add", "https://e.com/1", "--priority", "7", "--at", "2030-01-01 00:00:00",
                 "--file", str(qfile), "--no-config"]) == 0
    capsys.readouterr()
    assert main(["queue", "list", "--json", "--file", str(qfile), "--no-config"]) == 0
    item = json.loads(capsys.readouterr().out)[0]
    assert item["priority"] == 7 and item["scheduled_for"] == "2030-01-01 00:00:00"
    assert main(["queue", "run", "--file", str(qfile), "--no-config"]) == 0
    assert "No jobs are due now" in capsys.readouterr().out

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "movie.mp4.part").write_bytes(b"12345")
    assert main(["queue", "partial", "-o", str(out_dir), "--no-config"]) == 0
    out = capsys.readouterr().out
    assert "movie.mp4.part" in out and "5 B" in out
    assert main(["queue", "partial", "-o", str(out_dir), "--json", "--no-config"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["bytes"] == 5


def test_cli_edit_new_actions(tmp_path, capsys, monkeypatch):
    src = tmp_path / "in.mp4"
    src.write_bytes(b"v")
    srt = tmp_path / "s.srt"
    srt.write_text("x", encoding="utf-8")
    target = tmp_path / "out.file"
    calls = []

    def make_fake(name):
        def fake(*args, **kwargs):
            calls.append((name, args, kwargs))
            return target

        return fake

    for name in (
        "burn_subtitles", "remove_silence", "convert_image", "add_text", "resize_video",
        "rotate_video", "compress_video", "crop_video", "make_gif",
    ):
        monkeypatch.setattr(ffmpeg_tools, name, make_fake(name))

    assert main(["edit", "burn-subs", str(src), "--subs", str(srt), "--style", "FontSize=20", "--no-config"]) == 0
    assert main(["edit", "remove-silence", str(src), "--threshold", "-30", "--min-silence", "0.4", "--no-config"]) == 0
    assert main(["edit", "resize-image", str(src), "--width", "200", "--height", "100", "--quality", "70", "--no-config"]) == 0
    assert main(["edit", "add-text", str(src), "--text", "Hello", "--font-size", "24", "--start", "1", "--end", "3", "--no-config"]) == 0
    assert main(["edit", "resize-video", str(src), "--width", "800", "--no-config"]) == 0
    assert main(["edit", "rotate-video", str(src), "--angle", "180", "--no-config"]) == 0
    assert main(["edit", "compress", str(src), "--crf", "30", "--preset", "fast", "--gpu", "--no-config"]) == 0
    assert main(["edit", "crop", str(src), "--no-config"]) == 0
    assert main(["edit", "gif", str(src), "--no-config"]) == 0

    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 9 and all(line.startswith("OK:") for line in lines)
    names = [entry[0] for entry in calls]
    assert names == [
        "burn_subtitles", "remove_silence", "convert_image", "add_text", "resize_video",
        "rotate_video", "compress_video", "crop_video", "make_gif",
    ]
    assert calls[0][1][1] == str(srt) and calls[0][1][3] == "FontSize=20"
    assert calls[1][1][2] == -30.0 and calls[1][1][3] == 0.4
    assert calls[2][1][2] == 200 and calls[2][1][3] == 100 and calls[2][1][4] == 70
    assert calls[3][2]["size"] == 24 and calls[3][2]["start"] == 1.0 and calls[3][2]["end"] == 3.0
    assert calls[4][2]["keep_aspect"] is True
    assert calls[5][1][2] == 180
    assert calls[6][1][2] == 30 and calls[6][1][3] == "fast" and calls[6][2]["gpu"] == "auto"
    assert calls[7][1][2] == 640 and calls[7][1][3] == 360
    assert calls[8][2]["width"] == 480

    # missing required arguments become clean errors
    assert main(["edit", "burn-subs", str(src), "--no-config"]) == 2
    assert main(["edit", "add-text", str(src), "--no-config"]) == 2
    assert "Error" in capsys.readouterr().err


def test_package_exports_and_version():
    assert mv_downloader.__version__ == "2.3.0"
    for name in (
        "CookieVault", "TranslationMemory", "download_in_chunks", "summarize_text", "build_chapters",
        "detect_language", "search_subtitles", "health_check", "report_issue_url", "completion_script",
        "render_table", "colorize", "MultiTerminalProgress", "suggest_title_description",
    ):
        assert hasattr(mv_downloader, name), name
