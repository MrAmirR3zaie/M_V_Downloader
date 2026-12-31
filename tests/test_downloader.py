"""Unit tests for MVDownloader with yt_dlp mocked."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mv_downloader import Config, MVDownloader  # noqa: E402
from mv_downloader.models import DownloadResult, MediaType  # noqa: E402


def test_invalid_url_returns_error(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    result = dl.video("not-a-url")
    assert isinstance(result, DownloadResult)
    assert result.ok is False
    assert "Invalid URL" in result.error


def test_unsupported_format(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    assert not dl.music("https://example.com/v", fmt="zzz").ok
    assert not dl.video("https://example.com/v", fmt="avi").ok
    assert not dl.subtitles("https://example.com/v", fmt="txt").ok
    assert not dl.preview("https://example.com/v", duration=0).ok
    assert not dl.compressed_video("https://example.com/v", crf=99).ok
    assert not dl.clip("https://example.com/v", start="abc").ok
    assert not dl.clip("https://example.com/v", start="10", end="5").ok
    assert not dl.thumbnail("https://example.com/v", convert="gif").ok


def test_music_builds_options(tmp_path):
    dl = MVDownloader(output_dir=tmp_path, proxy="socks5://127.0.0.1:1080", quiet=True)
    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract") as extract:
            fake_file = tmp_path / "Song.mp3"
            fake_file.write_bytes(b"x")
            extract.return_value = {
                "title": "Song",
                "requested_downloads": [{"filepath": str(fake_file)}],
            }
            result = dl.music("https://example.com/v", fmt="mp3", metadata=False)
            assert result.ok and result.path == fake_file.resolve()
            opts = extract.call_args[0][1]
            assert opts["proxy"] == "socks5://127.0.0.1:1080"
            assert opts["postprocessors"][0]["preferredcodec"] == "mp3"
            assert opts["quiet"] is True


def test_video_opts_and_parallel(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    calls = []

    def fake_extract(url, opts):
        calls.append((url, opts))
        f = tmp_path / f"{len(calls)}.mp4"
        f.write_bytes(b"v")
        return {"title": f"v{len(calls)}", "requested_downloads": [{"filepath": str(f)}]}

    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=fake_extract):
            results = dl.parallel(
                ["https://example.com/1", "https://example.com/2"],
                MediaType.VIDEO,
                max_workers=2,
                quality="720",
                fmt="mp4",
            )
    assert len(results) == 2
    assert all(r.ok for r in results)
    assert any("[height<=720]" in opts["format"] for _, opts in calls)


def test_video_extra_options(tmp_path):
    dl = MVDownloader(
        output_dir=tmp_path,
        headers={"X-Token": "abc"},
        user_agent="MVD-Test",
        download_archive=tmp_path / "archive.txt",
        no_overwrites=True,
        restrict_filenames=True,
    )
    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract") as extract:
            f = tmp_path / "v.mp4"
            f.write_bytes(b"v")
            extract.return_value = {"title": "v", "requested_downloads": [{"filepath": str(f)}]}
            result = dl.video(
                "https://example.com/v",
                quality=720,
                fmt="mp4",
                embed_thumbnail=True,
                write_thumbnail=True,
                write_info_json=True,
                sponsorblock="sponsor,intro",
            )
    assert result.ok
    opts = extract.call_args[0][1]
    assert opts["http_headers"]["X-Token"] == "abc"
    assert opts["http_headers"]["User-Agent"] == "MVD-Test"
    assert opts["download_archive"] == str(tmp_path / "archive.txt")
    assert opts["overwrites"] is False
    assert opts["restrictfilenames"] is True
    assert opts["writeinfojson"] is True
    keys = [pp["key"] for pp in opts["postprocessors"]]
    assert "EmbedThumbnail" in keys
    assert "SponsorBlock" in keys and "ModifyChapters" in keys
    sponsor = next(pp for pp in opts["postprocessors"] if pp["key"] == "SponsorBlock")
    assert sponsor["categories"] == ["sponsor", "intro"]


def test_clip_builds_range(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract") as extract:
            f = tmp_path / "clip.mp4"
            f.write_bytes(b"c")
            extract.return_value = {"title": "clip", "requested_downloads": [{"filepath": str(f)}]}
            result = dl.clip("https://example.com/v", start="1:30", end="2:00", fmt="mp4")
    assert result.ok
    assert result.media_type == MediaType.CLIP
    opts = extract.call_args[0][1]
    assert opts["download_ranges"]({}, None) == [{"start_time": 90.0, "end_time": 120.0}]
    assert opts["force_keyframes_at_cuts"] is True


def test_thumbnail(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)

    def fake_extract(url, opts):
        (tmp_path / "Cover.jpg").write_bytes(b"img")
        return {"title": "Cover"}

    with mock.patch.object(dl, "_extract", side_effect=fake_extract):
        result = dl.thumbnail("https://example.com/v")
    assert result.ok and result.path == (tmp_path / "Cover.jpg").resolve()
    assert result.media_type == MediaType.THUMBNAIL


def test_search_and_formats(tmp_path):
    dl = MVDownloader(output_dir=tmp_path, quiet=True)
    fake_info = {
        "entries": [
            {"id": "abc", "title": "One", "duration": 10, "uploader": "U"},
            {"id": "def", "title": "Two", "webpage_url": "https://example.com/2"},
        ]
    }
    ydl = mock.MagicMock()
    ydl.__enter__.return_value.extract_info.return_value = fake_info
    with mock.patch("yt_dlp.YoutubeDL", return_value=ydl):
        results = dl.search("query", limit=2)
    assert [r["id"] for r in results] == ["abc", "def"]
    assert results[0]["url"] == "https://www.youtube.com/watch?v=abc"
    with pytest.raises(ValueError):
        dl.search("  ")

    with mock.patch.object(dl, "info", return_value={
        "formats": [
            {"format_id": "18", "ext": "mp4", "height": 360, "width": 640, "filesize": 1000},
            {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a"},
        ]
    }):
        rows = dl.formats("https://example.com/v")
    assert rows[0]["resolution"] == "640x360"
    assert rows[1]["resolution"] == "audio only"


def test_batch_and_history(tmp_path):
    history = tmp_path / "history.jsonl"
    dl = MVDownloader(output_dir=tmp_path, history_file=history)
    calls = []

    def fake_extract(url, opts):
        calls.append(url)
        f = tmp_path / f"{len(calls)}.mp4"
        f.write_bytes(b"v")
        return {"title": f"v{len(calls)}", "requested_downloads": [{"filepath": str(f)}]}

    urls_file = tmp_path / "urls.txt"
    urls_file.write_text("# list\nhttps://example.com/2\n", encoding="utf-8")
    with mock.patch.object(dl, "_require_ffmpeg"):
        with mock.patch.object(dl, "_extract", side_effect=fake_extract):
            results = dl.batch(
                ["https://example.com/1", "https://example.com/2"],
                urls_file=urls_file,
                media_type=MediaType.VIDEO,
                fmt="mp4",
            )
    assert len(results) == 2
    assert calls == ["https://example.com/1", "https://example.com/2"]
    entries = dl.history(limit=5)
    assert len(entries) == 2
    assert all(e["ok"] for e in entries)
    assert entries[0]["url"] == "https://example.com/2"

    dl_bad = MVDownloader(output_dir=tmp_path, history_file=history)
    dl_bad.video("not-a-url")
    assert dl_bad.history(limit=1)[0]["ok"] is False


def test_from_config(tmp_path):
    cfg = Config(tmp_path / "config.json")
    cfg.update({"output_dir": str(tmp_path / "out"), "retries": 4, "proxy": "http://p:1"})
    dl = MVDownloader.from_config(cfg, quiet=True)
    assert dl.retries == 4
    assert dl.proxy == "http://p:1"
    assert dl.output_dir == Path(tmp_path / "out")
    assert dl.quiet is True


def test_schedule_in_past_runs_now(tmp_path):
    dl = MVDownloader(output_dir=tmp_path)
    with mock.patch.object(dl, "download", return_value=DownloadResult(url="u", ok=True)):
        result = dl.schedule("https://example.com/v", "2000-01-01 00:00:00")
        assert result.ok
