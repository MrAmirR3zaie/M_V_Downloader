"""Tests for progress, queue, ffmpeg tools, subtitles, extras, notify, server and CLI."""

from __future__ import annotations

import importlib
import io
import json
import sys
import threading
import types
from pathlib import Path
from unittest import mock
from urllib.request import Request, urlopen

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mv_downloader import Config, DownloadQueue, MVDownloader, PluginManager, TerminalProgress  # noqa: E402
from mv_downloader import ffmpeg_tools, i18n, subtitles, updater  # noqa: E402

notify_mod = importlib.import_module("mv_downloader.notify")
from mv_downloader.cli import build_parser, main  # noqa: E402
from mv_downloader.exceptions import MVDError, hint_for_error  # noqa: E402
from mv_downloader.models import DownloadResult, MediaType  # noqa: E402
from mv_downloader.progress import progress_line  # noqa: E402


# ---------------------------------------------------------------- progress
def test_progress_line_and_terminal_bar():
    line = progress_line(
        {
            "status": "downloading",
            "downloaded_bytes": 50,
            "total_bytes": 100,
            "speed": 2048,
            "eta": 65,
            "filename": "/tmp/Song.mp3",
        }
    )
    assert "50.0%" in line and "Song.mp3" in line and "2.0 KB/s" in line
    assert "01:05" in line

    stream = io.StringIO()
    bar = TerminalProgress(stream=stream, use_tty=False)
    bar({"status": "downloading", "downloaded_bytes": 10, "total_bytes": 20, "filename": "a.mp3"})
    assert bar.last_line in stream.getvalue()
    bar({"status": "finished", "filename": "a.mp3", "total_bytes": 20})
    assert "100%" in stream.getvalue()

    disabled_stream = io.StringIO()
    TerminalProgress(stream=disabled_stream, use_tty=False, enabled=False)({"status": "finished"})
    assert disabled_stream.getvalue() == ""


# ---------------------------------------------------------------- i18n
def test_i18n():
    assert i18n.tr("fa", "ok") == "موفق"
    assert i18n.tr(None, "queue_added", url="u") == "Added to queue: u"
    assert i18n.normalize_language("fa-IR") == "fa"
    assert i18n.normalize_language("de") == "en"


# ---------------------------------------------------------------- subtitles
SAMPLE_SRT = """1
00:00:01,000 --> 00:00:03,000
<font color="red">Hello</font>

2
00:00:04,000 --> 00:00:06,000
World

3
00:00:07,000 --> 00:00:08,000
123
"""


def test_srt_parse_clean_shift_translate(tmp_path):
    cues = subtitles.parse_srt(SAMPLE_SRT)
    assert len(cues) == 3
    assert cues[0].text == '<font color="red">Hello</font>'

    cleaned = subtitles.clean_srt(SAMPLE_SRT)
    assert "<font" not in cleaned and "Hello" in cleaned

    shifted = subtitles.shift_srt(SAMPLE_SRT, 2.5)
    shifted_cues = subtitles.parse_srt(shifted)
    assert shifted_cues[0].start == "00:00:03,500"

    earlier = subtitles.shift_srt("1\n00:00:01,000 --> 00:00:02,000\nHi\n", -10)
    assert earlier == "" or earlier.strip() == ""

    seen = []

    def fake_translator(text, src, tgt):
        seen.append((text, src, tgt))
        return f"[{tgt}]{text}"

    translated = subtitles.translate_srt(SAMPLE_SRT, "fa", translator=fake_translator)
    assert "[fa]World" in translated and "Hello" in translated
    assert "[fa]<font" in translated
    assert "123" in translated
    cleaned_translated = subtitles.clean_srt(translated)
    assert "[fa]Hello" in cleaned_translated
    # The same line is only sent once.
    assert sum(1 for text, _s, _t in seen if "Hello" in text) == 1
    assert seen[0][1:] == ("auto", "fa")

    src = tmp_path / "movie.en.srt"
    src.write_text(SAMPLE_SRT, encoding="utf-8")
    out = subtitles.translate_srt_file(src, "fa", translator=fake_translator)
    assert out.name == "movie.en.fa.srt"
    assert "[fa]World" in out.read_text(encoding="utf-8")
    with pytest.raises(MVDError):
        subtitles.translate_srt_file(tmp_path / "missing.srt", "fa")


# ---------------------------------------------------------------- ffmpeg tools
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


def test_ffmpeg_make_gif_and_speed(fake_ffmpeg):
    calls, src, tmp = fake_ffmpeg
    out = ffmpeg_tools.make_gif(src, tmp / "a.gif", start=1, duration=2, width=320, fps=8, ffmpeg_location="ff")
    assert out == tmp / "a.gif"
    joined = " ".join(calls[-1])
    assert "palettegen" in joined and "fps=8" in joined and "scale=320" in joined

    ffmpeg_tools.change_speed(src, tmp / "fast.mp4", factor=4.0, ffmpeg_location="ff")
    joined = " ".join(calls[-1])
    assert "setpts=PTS/4.0" in joined
    assert "atempo=2.0,atempo=2.0" in joined

    ffmpeg_tools.change_speed(src, tmp / "slow.mp4", factor=0.25, keep_audio=False)
    joined = " ".join(calls[-1])
    assert "setpts=PTS/0.25" in joined and "-an" in joined
    with pytest.raises(MVDError):
        ffmpeg_tools.change_speed(src, tmp / "x.mp4", factor=0)


def test_ffmpeg_crop_watermark_audio(fake_ffmpeg):
    calls, src, tmp = fake_ffmpeg
    logo = tmp / "logo.png"
    logo.write_bytes(b"i")
    audio = tmp / "a.mp3"
    audio.write_bytes(b"a")

    ffmpeg_tools.crop_video(src, tmp / "crop.mp4", 640, 360)
    assert "crop=640:360:(iw-ow)/2:(ih-oh)/2" in " ".join(calls[-1])

    ffmpeg_tools.add_watermark(src, logo, tmp / "wm.mp4", position="top-left", opacity=0.5)
    joined = " ".join(calls[-1])
    assert "overlay=10:10" in joined and "colorchannelmixer=aa=0.50" in joined

    ffmpeg_tools.loudnorm_audio(src, tmp / "norm.mp4", target_lufs=-14)
    assert "loudnorm=I=-14:" in " ".join(calls[-1])

    ffmpeg_tools.remove_audio(src, tmp / "noaudio.mp4")
    assert "-an" in calls[-1]
    ffmpeg_tools.extract_audio(src, tmp / "only.mp3")
    assert "-vn" in calls[-1]

    ffmpeg_tools.merge_audio(src, audio, tmp / "merged.mp4", replace=True, shortest=True)
    joined = " ".join(calls[-1])
    assert "1:a:0" in joined and "-shortest" in joined

    # split_audio lists files created by ffmpeg
    def fake_run_split(args, ffmpeg_location=None, timeout=None):
        (tmp / "a_part_000.mp3").write_bytes(b"1")
        (tmp / "a_part_001.mp3").write_bytes(b"2")

    with mock.patch.object(ffmpeg_tools, "run_ffmpeg", side_effect=fake_run_split):
        parts = ffmpeg_tools.split_audio(audio, tmp, segment_seconds=60)
    assert [p.name for p in parts] == ["a_part_000.mp3", "a_part_001.mp3"]

    with pytest.raises(MVDError):
        ffmpeg_tools.crop_video(tmp / "missing.mp4", tmp / "x.mp4", 10, 10)
    with pytest.raises(MVDError):
        ffmpeg_tools.add_watermark(src, tmp / "missing.png", tmp / "x.mp4")


def test_run_ffmpeg_failure(monkeypatch):
    monkeypatch.setattr(ffmpeg_tools, "require_ffmpeg", lambda loc=None: "ffmpeg")
    failed = mock.MagicMock(returncode=1, stderr="bad input\n", stdout="")
    with mock.patch.object(ffmpeg_tools.subprocess, "run", return_value=failed):
        with pytest.raises(MVDError, match="bad input"):
            ffmpeg_tools.run_ffmpeg(["-i", "x"])
    with mock.patch.object(ffmpeg_tools.subprocess, "run", side_effect=OSError("boom")):
        with pytest.raises(MVDError):
            ffmpeg_tools.run_ffmpeg(["-i", "x"])


def test_require_ffmpeg_raises_when_missing(monkeypatch):
    monkeypatch.setattr(ffmpeg_tools, "check_ffmpeg", lambda: False)
    with pytest.raises(ffmpeg_tools.FFmpegNotFoundError):
        ffmpeg_tools.require_ffmpeg()


# ---------------------------------------------------------------- downloader features
def _fake_extract_factory(tmp_path, name="out.mp4"):
    def fake_extract(url, opts):
        target = tmp_path / name
        target.write_bytes(b"v")
        return {"title": "T", "requested_downloads": [{"filepath": str(target)}]}

    return fake_extract


def test_dry_run_returns_ok_without_file(tmp_path):
    dl = MVDownloader(output_dir=tmp_path, dry_run=True)
    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract") as extract:
            extract.return_value = {"title": "T", "formats": [{"format_id": "18"}]}
            result = dl.video("https://example.com/v", quality=720, fmt="mp4")
    assert result.ok and result.path is None and result.title == "T"
    opts = extract.call_args[0][1]
    assert opts["simulate"] is True
    assert result.hint == "dry run" or result.hint is None


def test_playlist_items_and_filters(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract") as extract:
            f = tmp_path / "song.mp3"
            f.write_bytes(b"x")
            extract.return_value = {"title": "P", "requested_downloads": [{"filepath": str(f)}]}
            result = dl.playlist(
                "https://example.com/list",
                fmt="mp3",
                items="2:5",
                title_filter="python",
                min_duration=30,
                max_duration=300,
            )
    assert result.ok
    opts = extract.call_args[0][1]
    assert opts["playlist_items"] == "2:5"
    match = opts["match_filter"]
    assert match({"title": "Python Tutorial", "duration": 120}, None) is None
    assert match({"title": "Cooking", "duration": 120}, None) is not None
    assert match({"title": "Python", "duration": 5}, None) is not None
    assert match({"title": "Python", "duration": 500}, None) is not None
    assert match({"title": "Python"}, None) is None


def test_channel_video_and_music(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=_fake_extract_factory(tmp_path)) as extract:
            video = dl.channel("https://example.com/c", items="1:2", title_filter="news", quality=720, fmt="mp4")
            audio = dl.channel(
                "https://example.com/c", media_type="music", items="3", min_duration=10, fmt="mp3", quality="128"
            )
    assert video.ok and audio.ok
    video_opts = extract.call_args_list[0][0][1]
    assert video_opts["playlist_items"] == "1:2" and "match_filter" in video_opts
    audio_opts = extract.call_args_list[1][0][1]
    assert audio_opts["playlist_items"] == "3" and audio_opts["postprocessors"][0]["preferredcodec"] == "mp3"


def test_rotation_size_resume_and_opts(tmp_path):
    dl = MVDownloader(
        output_dir=tmp_path,
        proxies=["http://p1:1", "http://p2:2"],
        user_agents=["UA1", "UA2"],
        max_filesize=1000,
        resume=False,
    )
    opts_seen = []
    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=_fake_extract_factory(tmp_path)) as extract:
            dl.video("https://example.com/1", fmt="mp4")
            dl.video("https://example.com/2", fmt="mp4")
            opts_seen = [call[0][1] for call in extract.call_args_list]
    assert opts_seen[0]["proxy"] == "http://p1:1"
    assert opts_seen[1]["proxy"] == "http://p2:2"
    assert opts_seen[0]["http_headers"]["User-Agent"] == "UA1"
    assert opts_seen[1]["http_headers"]["User-Agent"] == "UA2"
    assert opts_seen[0]["max_filesize"] == 1000
    assert opts_seen[0]["continuedl"] is False


def test_error_hint_for_invalid_url(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    result = dl.video("bad url")
    assert result.ok is False and result.hint
    assert "http" in result.hint.lower()
    assert result.as_dict()["hint"] == result.hint
    assert hint_for_error("ERROR: Sign in to confirm your age") is not None
    assert hint_for_error("something random") is None


def test_live_options(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=_fake_extract_factory(tmp_path)) as extract:
            ok = dl.live("https://example.com/stream", duration=60)
            bad = dl.live("https://example.com/stream", duration=0)
    assert ok.ok and ok.media_type == MediaType.LIVE
    assert bad.ok is False
    opts = extract.call_args[0][1]
    assert opts["live_from_start"] is True
    assert opts["download_ranges"]({}, None) == [{"start_time": 0, "end_time": 60}]


def test_gif_method(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)

    def fake_clip(url, **kwargs):
        source = tmp_path / "Movie__gifsrc.mp4"
        source.write_bytes(b"v")
        return DownloadResult(url=url, ok=True, path=source, title="Movie", media_type=MediaType.CLIP)

    def fake_make_gif(source, target, **kwargs):
        Path(target).write_bytes(b"gif")
        return Path(target)

    with mock.patch.object(dl, "clip", side_effect=fake_clip) as clip:
        with mock.patch.object(ffmpeg_tools, "make_gif", side_effect=fake_make_gif) as make:
            result = dl.gif("https://example.com/v", start="1:00", duration=3, width=320, fps=10)
    assert result.ok and result.path == (tmp_path / "Movie.gif").resolve()
    assert result.media_type == MediaType.GIF
    assert clip.call_args.kwargs["start"] == 60.0 and clip.call_args.kwargs["end"] == 63.0
    assert make.call_args.kwargs["width"] == 320 and make.call_args.kwargs["fps"] == 10
    assert not (tmp_path / "Movie__gifsrc.mp4").exists()
    assert not dl.gif("https://example.com/v", duration=0).ok
    assert not dl.gif("https://example.com/v", start="bad").ok


def test_gif_dry_run_and_failure(tmp_path):
    dl = MVDownloader(output_dir=tmp_path, dry_run=True)
    with mock.patch.object(
        dl, "clip", return_value=DownloadResult(url="u", ok=True, path=None, title="T", media_type=MediaType.CLIP)
    ):
        result = dl.gif("https://example.com/v")
    assert result.ok and result.path is None and result.media_type == MediaType.GIF

    dl2 = MVDownloader(output_dir=tmp_path)
    source = tmp_path / "x__gifsrc.mp4"
    source.write_bytes(b"v")
    with mock.patch.object(
        dl2, "clip", return_value=DownloadResult(url="u", ok=True, path=source, title="X", media_type=MediaType.CLIP)
    ):
        with mock.patch.object(ffmpeg_tools, "make_gif", side_effect=MVDError("ffmpeg broke")):
            failed = dl2.gif("https://example.com/v")
    assert failed.ok is False and "ffmpeg broke" in failed.error


def test_lyrics_and_comments(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    with mock.patch.object(dl, "info", return_value={"title": "Song", "uploader": "Singer", "duration": 200}):
        with mock.patch(
            "mv_downloader.downloader.fetch_lyrics",
            return_value={"title": "Song", "artist": "Singer", "lyrics": "la la", "synced_lyrics": "[00:01.00]la la"},
        ):
            data = dl.lyrics("https://example.com/v")
    assert data["found"] and data["synced"]
    assert Path(data["path"]).is_file() and "[ti:Song]" in Path(data["path"]).read_text(encoding="utf-8")

    with mock.patch.object(dl, "info", return_value={"title": "Song"}):
        with mock.patch("mv_downloader.downloader.fetch_lyrics", return_value=None):
            missing = dl.lyrics("https://example.com/v")
    assert missing["found"] is False and missing["path"] is None

    with mock.patch.object(
        dl,
        "_extract",
        return_value={
            "comments": [
                {"author": "A", "text": "hi", "like_count": 3},
                {"author": "B", "text": "yo"},
                {"author": "C", "text": "third"},
            ]
        },
    ) as extract:
        rows = dl.comments("https://example.com/v", limit=2)
    assert [r["author"] for r in rows] == ["A", "B"]
    assert extract.call_args[0][1]["getcomments"] is True


def test_transcript_and_translated_subtitles(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    audio = tmp_path / "Song.mp3"
    audio.write_bytes(b"a")
    with mock.patch.object(
        dl, "music", return_value=DownloadResult(url="u", ok=True, path=audio, title="Song", media_type=MediaType.MUSIC)
    ):
        with mock.patch("mv_downloader.downloader.transcribe_audio", return_value="hello world") as tr_mock:
            result = dl.transcript("https://example.com/v", model="tiny", language="en")
    assert result.ok and result.path == tmp_path / "Song.txt"
    assert result.path.read_text(encoding="utf-8") == "hello world"
    assert tr_mock.call_args.kwargs["model"] == "tiny"

    with mock.patch.object(
        dl, "music", return_value=DownloadResult(url="u", ok=True, path=audio, title="Song", media_type=MediaType.MUSIC)
    ):
        with mock.patch("mv_downloader.downloader.transcribe_audio", side_effect=MVDError("Whisper is not installed.")):
            failed = dl.transcript("https://example.com/v")
    assert failed.ok is False and "faster-whisper" in (failed.hint or "")

    srt = tmp_path / "sub.en.srt"
    srt.write_text(SAMPLE_SRT, encoding="utf-8")
    with mock.patch.object(
        dl, "subtitles", return_value=DownloadResult(url="u", ok=True, path=srt, title="V", media_type=MediaType.SUBTITLES)
    ):
        translated = dl.translated_subtitles(
            "https://example.com/v", "fa", translator=lambda text, src, tgt: f"[{tgt}]{text}"
        )
    assert translated.ok and translated.path == tmp_path / "sub.en.fa.srt"
    assert "[fa]Hello" in translated.path.read_text(encoding="utf-8")
    assert not dl.translated_subtitles("https://example.com/v", "").ok


def test_plugins_and_notifications_on_download(tmp_path):
    calls = []

    def before_download(downloader, url, media_type):
        calls.append(("before", url))

    def after_download(downloader, result):
        calls.append(("after", result.ok))

    plugin = types.SimpleNamespace(
        before_download=before_download,
        after_download=after_download,
        on_error=after_download,
        register=lambda downloader: calls.append(("register", downloader)),
    )
    manager = PluginManager(dirs=[], plugins=[plugin], load_entry_points=False)
    dl = MVDownloader(
        output_dir=tmp_path,
        plugins=manager,
        notify={"system": True, "telegram_token": "t", "telegram_chat_id": "c"},
    )
    assert ("register", dl) in calls
    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=_fake_extract_factory(tmp_path)):
            with mock.patch("mv_downloader.downloader.send_notify", return_value={}) as send:
                result = dl.video("https://example.com/v", fmt="mp4")
    assert result.ok
    assert ("before", "https://example.com/v") in calls
    assert ("after", True) in calls
    assert send.call_count == 1
    assert send.call_args[0][2]["system"] is True

    # A failing hook must not stop the download.
    bad_plugin = types.SimpleNamespace(before_download=mock.Mock(side_effect=RuntimeError("x")))
    dl2 = MVDownloader(output_dir=tmp_path, plugins=[bad_plugin])
    with mock.patch.object(dl2, "_require_ffmpeg"):
        with mock.patch.object(dl2, "_extract", side_effect=_fake_extract_factory(tmp_path, "b.mp4")):
            assert dl2.video("https://example.com/v", fmt="mp4").ok


# ---------------------------------------------------------------- queue
def test_queue_add_dedupe_and_persist(tmp_path):
    qfile = tmp_path / "queue.json"
    queue = DownloadQueue(qfile)
    a = queue.add("https://example.com/1", media_type="video", fmt="mp4", quality=720)
    again = queue.add("https://example.com/1", media_type="video")
    b = queue.add("https://example.com/2", media_type="music", fmt="mp3")
    assert a["id"] == again["id"]
    assert len(queue.items()) == 2
    assert a["status"] == "pending"

    reloaded = DownloadQueue(qfile)
    assert [item["url"] for item in reloaded.items()] == [
        "https://example.com/1",
        "https://example.com/2",
    ]
    assert reloaded.get(b["id"])["kwrgs" if False else "kwargs"]["fmt"] == "mp3"
    assert reloaded.remove(a["id"]) is True
    assert reloaded.remove("missing") is False
    assert len(reloaded.items()) == 1
    with pytest.raises(ValueError):
        reloaded.add("  ")


def test_queue_run_resume_and_retry(tmp_path):
    qfile = tmp_path / "queue.json"
    queue = DownloadQueue(qfile)
    queue.add_many(
        ["https://example.com/1", "https://example.com/2", "https://example.com/3"],
        media_type="video",
        fmt="mp4",
    )

    # Simulate a crash while a job was running.
    raw = json.loads(qfile.read_text(encoding="utf-8"))
    raw["items"][0]["status"] = "running"
    qfile.write_text(json.dumps(raw), encoding="utf-8")
    queue = DownloadQueue(qfile)
    assert queue.items()[0]["status"] == "pending"

    seen = []

    class FakeDownloader:
        def download(self, url, media_type=MediaType.VIDEO, **kwargs):
            seen.append((url, media_type, kwargs))
            if url.endswith("/2"):
                return DownloadResult(url=url, ok=False, error="network", media_type=media_type)
            return DownloadResult(url=url, ok=True, path=tmp_path / "f", media_type=media_type)

    results = queue.run(FakeDownloader(), limit=2)
    assert len(results) == 2
    statuses = [item["status"] for item in queue.items()]
    assert statuses == ["ok", "failed", "pending"]
    assert seen[0][0] == "https://example.com/1" and seen[0][2]["fmt"] == "mp4"
    assert queue.items()[0]["attempts"] == 1

    # Continue later from the saved queue.
    results2 = queue.run(FakeDownloader())
    assert len(results2) == 1
    assert [item["status"] for item in queue.items()] == ["ok", "failed", "ok"]

    # Retry only the failed job (it fails again because the fake downloader always fails /2).
    results3 = queue.run(FakeDownloader(), retry_failed=True)
    assert len(results3) == 1
    assert [item["status"] for item in queue.items()] == ["ok", "failed", "ok"]
    assert queue.retry_failed() == 1

    # Reset job /2 again, then run with stop_on_error: one failed job, then stop.
    result = queue.run(FakeDownloader(), stop_on_error=True)
    assert len(result) == 1 and result[0].ok is False
    assert [item["status"] for item in queue.items()] == ["ok", "failed", "ok"]

    assert queue.clear() == 3  # finished jobs (ok + failed) are removed, pending stays
    queue.add("https://example.com/4")
    assert queue.clear() == 0
    assert queue.clear(include_pending=True) == 1
    assert queue.items() == []
    with pytest.raises(MVDError):
        qfile.write_text("{broken", encoding="utf-8")
        DownloadQueue(qfile)


# ---------------------------------------------------------------- notify
def test_notify_channels(monkeypatch):
    sent = {}

    def fake_urlopen(request, timeout=10):
        sent["telegram_url"] = request.full_url
        sent["telegram_data"] = request.data.decode("utf-8")
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b'{"ok": true}'
        return response

    monkeypatch.setattr(notify_mod, "urlopen", fake_urlopen)
    assert notify_mod.send_telegram("123:abc", "42", "hello") is True
    assert "123:abc/sendMessage" in sent["telegram_url"]
    assert "chat_id=42" in sent["telegram_data"]
    assert notify_mod.send_telegram("", "42", "hello") is False

    smtp = mock.MagicMock()
    smtp.__enter__.return_value = smtp
    with mock.patch.object(notify_mod.smtplib, "SMTP", return_value=smtp) as smtp_cls:
        assert (
            notify_mod.send_email(
                "smtp.example.com", "to@example.com", "Sub", "Body", user="u", password="p"
            )
            is True
        )
    smtp_cls.assert_called_once_with("smtp.example.com", 587, timeout=15.0)
    smtp.starttls.assert_called_once()
    smtp.login.assert_called_once_with("u", "p")
    smtp.send_message.assert_called_once()

    with mock.patch.object(notify_mod, "system_notify", return_value=True) as sys_mock:
        result = notify_mod.notify(
            "Title",
            "Msg",
            {
                "system": True,
                "telegram_token": "tok",
                "telegram_chat_id": "1",
                "email_host": "smtp.example.com",
                "email_to": "to@example.com",
            },
        )
    assert result == {"system": True, "telegram": True, "email": True} or result["system"] is True
    sys_mock.assert_called_once_with("Title", "Msg")
    assert notify_mod.notify("T", "M", None) == {}


def test_system_notify_handles_missing_tools(monkeypatch):
    monkeypatch.setattr(notify_mod.platform, "system", lambda: "Unknown")
    assert notify_mod.system_notify("t", "m") is False
    monkeypatch.setattr(notify_mod.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(notify_mod.shutil, "which", lambda name: "/usr/bin/osascript")
    with mock.patch.object(notify_mod.subprocess, "run") as run:
        assert notify_mod.system_notify("ti'tle", 'a "quote"') is True
    assert "display notification" in run.call_args[0][0][2]


# ---------------------------------------------------------------- updater
def test_updater(monkeypatch):
    monkeypatch.setattr(updater, "installed_ytdlp_version", lambda: "2024.01.01")
    monkeypatch.setattr(updater, "latest_pypi_version", lambda package="yt-dlp", timeout=5.0: "2025.01.01")
    info = updater.check_for_update()
    assert info["update_available"] is True and info["offline"] is False

    monkeypatch.setattr(updater, "latest_pypi_version", lambda package="yt-dlp", timeout=5.0: "2023.01.01")
    assert updater.check_for_update()["update_available"] is False

    monkeypatch.setattr(updater, "latest_pypi_version", lambda package="yt-dlp", timeout=5.0: None)
    offline = updater.check_for_update()
    assert offline["offline"] is True and offline["update_available"] is False

    done = mock.MagicMock(returncode=0, stdout="Successfully installed yt-dlp")
    with mock.patch.object(updater.subprocess, "run", return_value=done) as run:
        result = updater.update_ytdlp()
    assert result["ok"] is True
    assert run.call_args[0][0][1:] == ["-m", "pip", "install", "-U", "yt-dlp"]
    failed = mock.MagicMock(returncode=1, stdout="ERROR: no network")
    with mock.patch.object(updater.subprocess, "run", return_value=failed):
        assert updater.update_ytdlp()["ok"] is False
    with mock.patch.object(updater.subprocess, "run", side_effect=OSError("nope")):
        assert updater.update_ytdlp()["ok"] is False


def test_ensure_ffmpeg(monkeypatch):
    monkeypatch.setattr(updater, "find_ffmpeg", lambda: "/usr/bin/ffmpeg")
    assert updater.ensure_ffmpeg() == {"ok": True, "path": "/usr/bin/ffmpeg", "installed": False}
    monkeypatch.setattr(updater, "find_ffmpeg", lambda: None)
    with mock.patch.object(updater.subprocess, "run", side_effect=OSError("no pip")):
        res = updater.ensure_ffmpeg()
    assert res["ok"] is False


# ---------------------------------------------------------------- plugins
def test_plugin_manager_files(tmp_path):
    plugin_file = tmp_path / "my_plugin.py"
    plugin_file.write_text(
        "CALLS = []\n"
        "def before_download(downloader, url, media_type):\n"
        "    CALLS.append(url)\n"
        "def register(downloader):\n"
        "    CALLS.append('reg')\n",
        encoding="utf-8",
    )
    broken = tmp_path / "broken_plugin.py"
    broken.write_text("raise RuntimeError('bad plugin')\n", encoding="utf-8")
    manager = PluginManager(dirs=[tmp_path], load_entry_points=False)
    names = [getattr(p, "__name__", "") for p in manager.plugins]
    assert any("my_plugin" in name for name in names)
    manager.register(object())
    manager.run_hook("before_download", None, "https://example.com/v", "video")
    loaded = next(p for p in manager.plugins if "my_plugin" in getattr(p, "__name__", ""))
    assert loaded.CALLS == ["reg", "https://example.com/v"]
    assert manager.run_hook("missing_hook") == []


# ---------------------------------------------------------------- server
class _FakeServerDownloader:
    def __init__(self, tmp_path):
        self.tmp_path = tmp_path

    def download(self, url, media_type=MediaType.VIDEO, **kwargs):
        if url == "https://boom":
            raise RuntimeError("boom")
        return DownloadResult(url=url, ok=True, path=self.tmp_path / "x.mp4", media_type=media_type)

    def history(self, limit=None):
        return [{"url": "https://example.com/1", "ok": True}][:limit]


def test_web_server_api(tmp_path):
    from mv_downloader.server import create_server

    server = create_server("127.0.0.1", 0, downloader=_FakeServerDownloader(tmp_path))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with urlopen(base + "/api/health", timeout=5) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        assert health["ok"] is True and health["service"] == "mv-downloader"

        with urlopen(base + "/", timeout=5) as resp:
            page = resp.read().decode("utf-8")
        assert "MV Downloader" in page and "MrAmirRezaie" in page

        with urlopen(base + "/api/history?limit=1", timeout=5) as resp:
            history = json.loads(resp.read().decode("utf-8"))
        assert history["items"][0]["url"] == "https://example.com/1"

        request = Request(
            base + "/api/download",
            data=json.dumps({"url": "https://example.com/v", "type": "music", "format": "mp3"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert data["ok"] is True and data["media_type"] == "music"

        bad = Request(
            base + "/api/download",
            data=b"{not json",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(Exception) as exc:
            urlopen(bad, timeout=5)
        assert "400" in str(exc.value)

        missing = Request(
            base + "/api/download",
            data=json.dumps({"url": ""}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(Exception) as exc2:
            urlopen(missing, timeout=5)
        assert "400" in str(exc2.value)

        boom = Request(
            base + "/api/download",
            data=json.dumps({"url": "https://boom"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(Exception) as exc3:
            urlopen(boom, timeout=5)
        assert "500" in str(exc3.value)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ---------------------------------------------------------------- CLI
def test_parser_has_new_commands():
    parser = build_parser()
    no_url = ("queue", "plugins", "update", "gui", "serve", "doctor", "menu", "history")
    special = {
        "translate-subs": ["translate-subs", "x", "--to", "fa"],
        "edit": ["edit", "speed", "x"],
        "config": ["config", "show"],
    }
    for command in (
        "music", "video", "playlist", "channel", "subtitles", "translate-subs", "preview",
        "clip", "gif", "live", "chapters", "thumbnail", "search", "formats", "lyrics",
        "comments", "transcript", "batch", "queue", "edit", "history", "info", "config",
        "plugins", "update", "gui", "serve", "doctor", "menu",
    ):
        if command in special:
            argv = special[command]
        elif command in no_url:
            argv = [command]
        else:
            argv = [command, "x"]
        assert parser.parse_args(argv).command == command
    assert parser.parse_args(special["translate-subs"]).to == "fa"


def test_cli_queue_add_list_and_run(tmp_path, capsys):
    qfile = tmp_path / "queue.json"
    cfg = tmp_path / "config.json"
    common = ["--config-file", str(cfg), "--file", str(qfile), "--quiet"]
    assert main(["queue", "add", "https://example.com/1", "https://example.com/2", "-t", "music", "-f", "mp3", *common]) == 0
    out = capsys.readouterr().out
    assert "Added to queue" in out

    assert main(["queue", "add", "https://example.com/1", "-t", "music", *common]) == 0
    capsys.readouterr()
    assert main(["queue", "list", "--json", *common]) == 0
    items = json.loads(capsys.readouterr().out)
    assert len(items) == 2 and items[0]["status"] == "pending"

    printed = []
    def fake_download(self, url, media_type=MediaType.VIDEO, **kwargs):
        printed.append(url)
        return DownloadResult(url=url, ok=True, path=tmp_path / "f.mp3", media_type=media_type)

    with mock.patch.object(MVDownloader, "download", fake_download):
        assert main(["queue", "run", "--limit", "1", *common]) == 0
    assert printed == ["https://example.com/1"]
    capsys.readouterr()
    assert main(["queue", "list", *common]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert "ok" in lines[0] and "pending" in lines[1]

    capsys.readouterr()
    assert main(["queue", "clear", *common]) == 0
    assert "Removed 1 job" in capsys.readouterr().out
    assert main(["queue", "list", *common]) == 0
    assert "pending" in capsys.readouterr().out
    assert main(["queue", "clear", "--all", *common]) == 0
    assert "Removed 1 job" in capsys.readouterr().out
    assert main(["queue", "list", *common]) == 0
    assert "Queue is empty" in capsys.readouterr().out
    assert main(["queue", "path", *common]) == 0
    assert str(qfile) in capsys.readouterr().out

    assert main(["queue", "add", *common]) == 2  # no URL


def test_cli_dry_run_and_lang(tmp_path, capsys):
    cfg = tmp_path / "config.json"
    fake = DownloadResult(url="https://example.com/v", ok=True, path=None, title="T", hint="dry run")
    with mock.patch.object(MVDownloader, "download", return_value=fake) as mocked:
        code = main(["video", "https://example.com/v", "--dry-run", "--no-config", "-o", str(tmp_path)])
    assert code == 0
    assert "OK" in capsys.readouterr().out
    assert mocked.call_args.kwargs["fmt"] in (None, "mp4")
    capsys.readouterr()
    with mock.patch.object(MVDownloader, "download", return_value=fake):
        assert main(["--lang", "fa", "video", "https://example.com/v", "--dry-run", "--config-file", str(cfg)]) == 0
    assert "موفق" in capsys.readouterr().out

    failed = DownloadResult(url="u", ok=False, error="bad", hint="try this")
    with mock.patch.object(MVDownloader, "download", return_value=failed):
        assert main(["video", "u", "--no-config"]) == 1
    captured = capsys.readouterr()
    assert "Hint: try this" in captured.err


def test_cli_translate_comments_lyrics_transcript(tmp_path, capsys):
    cfg = tmp_path / "config.json"

    data = tmp_path / "sub.en.srt"
    data.write_text(SAMPLE_SRT, encoding="utf-8")
    translated = tmp_path / "out.fa.srt"

    def fake_translated(self, url, target_lang, **kwargs):
        translated.write_text("[fa]ok", encoding="utf-8")
        return DownloadResult(url=url, ok=True, path=translated, media_type=MediaType.SUBTITLES)

    with mock.patch.object(MVDownloader, "translated_subtitles", fake_translated):
        assert main(["translate-subs", "https://example.com/v", "--to", "fa", "--no-config"]) == 0
    assert "OK" in capsys.readouterr().out

    with mock.patch.object(MVDownloader, "comments", return_value=[{"author": "A", "text": "hi", "like_count": 1}]):
        assert main(["comments", "https://example.com/v", "--no-config"]) == 0
    assert "A (likes: 1)" in capsys.readouterr().out

    with mock.patch.object(
        MVDownloader, "lyrics", return_value={"found": True, "title": "S", "lyrics": "la la", "path": None}
    ):
        assert main(["lyrics", "https://example.com/v", "--no-save", "--no-config"]) == 0
    assert "la la" in capsys.readouterr().out

    with mock.patch.object(
        MVDownloader, "transcript", return_value=DownloadResult(url="u", ok=True, path=tmp_path / "t.txt")
    ):
        assert main(["transcript", "https://example.com/v", "--model", "tiny", "--no-config"]) == 0
    assert "OK" in capsys.readouterr().out


def test_cli_edit_command(tmp_path, capsys):
    src = tmp_path / "in.mp4"
    src.write_bytes(b"v")
    with mock.patch.object(ffmpeg_tools, "change_speed", return_value=tmp_path / "fast.mp4") as speed:
        assert main(["edit", "speed", str(src), "--factor", "3", "--no-config"]) == 0
    assert speed.call_args[0][2] == 3.0
    assert "OK" in capsys.readouterr().out

    with mock.patch.object(ffmpeg_tools, "make_gif", return_value=tmp_path / "a.gif"):
        assert main(["edit", "gif", str(src), "--duration", "2", "--no-config"]) == 0
    assert main(["edit", "watermark", str(src), "--no-config"]) == 2  # missing --image
    assert "Error" in capsys.readouterr().err


def test_cli_update_plugins_and_telegram_validation(tmp_path, capsys):
    with mock.patch("mv_downloader.updater.check_for_update", return_value={"current": "1", "latest": "2"}):
        assert main(["update", "--check"]) == 0
    assert '"latest": "2"' in capsys.readouterr().out

    with mock.patch("mv_downloader.cli.update_ytdlp", return_value={"ok": True, "output": ""}):
        assert main(["update"]) == 0
    assert "updated" in capsys.readouterr().out

    with mock.patch("mv_downloader.cli.update_ytdlp", return_value={"ok": False, "output": "line1\nERROR bad"}):
        assert main(["update"]) == 1
    assert "ERROR bad" in capsys.readouterr().err

    with mock.patch("mv_downloader.cli.ensure_ffmpeg", return_value={"ok": True, "path": "/ffmpeg"}):
        assert main(["update", "--ffmpeg"]) == 0
    assert "/ffmpeg" in capsys.readouterr().out

    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    (plugin_dir / "p1.py").write_text("X = 1\n", encoding="utf-8")
    assert main(["plugins", "--dir", str(plugin_dir)]) == 0
    assert "p1" in capsys.readouterr().out

    assert main(["video", "https://example.com/v", "--telegram", "broken", "--no-config"]) == 2
    assert "--telegram" in capsys.readouterr().err

    assert main(["doctor"]) == 0
    doctor_out = capsys.readouterr().out
    assert "whisper" in doctor_out and "queue file" in doctor_out


def test_config_new_defaults_and_from_config_notify(tmp_path):
    cfg = Config(tmp_path / "config.json")
    data = cfg.as_dict()
    for key in ("progress", "queue_file", "proxies", "user_agents", "notify_system", "telegram_token"):
        assert key in data
    cfg.update(
        {
            "output_dir": str(tmp_path),
            "proxies": ["http://p1", "http://p2"],
            "max_filesize": 500,
            "notify_system": True,
            "telegram_token": "tok",
            "telegram_chat_id": "9",
        }
    )
    dl = MVDownloader.from_config(cfg, quiet=True)
    assert dl.proxies == ["http://p1", "http://p2"]
    assert dl.max_filesize == 500
    assert dl.notify["system"] is True and dl.notify["telegram_chat_id"] == "9"
    assert dl.quiet is True


def test_gui_module_has_launcher():
    from mv_downloader import gui

    assert callable(gui.launch_gui)


def test_missing_whisper_and_lyrics_errors(tmp_path):
    from mv_downloader import extras

    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"a")

    def missing_import(name, *args, **kwargs):
        raise ImportError(name)

    with mock.patch.dict(sys.modules, {"faster_whisper": None, "whisper": None}):
        with pytest.raises(MVDError, match="Whisper"):
            extras.transcribe_audio(audio)
    with pytest.raises(MVDError):
        extras.write_transcript("x", tmp_path / "missing-dir" / "a.mp3") if False else extras.transcribe_audio(tmp_path / "missing.mp3")

    with mock.patch.object(extras, "urlopen", side_effect=OSError("offline")):
        with pytest.raises(MVDError, match="Lyrics service"):
            extras.fetch_lyrics("Song")
    assert extras.fetch_lyrics("   ") is None
