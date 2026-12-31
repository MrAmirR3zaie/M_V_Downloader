"""Unit tests for helper functions (no network needed)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mv_downloader.utils import (  # noqa: E402
    format_bytes,
    format_duration,
    is_supported_url,
    parse_headers,
    parse_languages,
    parse_time,
    read_urls_file,
    sanitize_filename,
    video_format_selector,
)


def test_is_supported_url():
    assert is_supported_url("https://www.youtube.com/watch?v=abc")
    assert is_supported_url("http://example.com/video.mp4")
    assert not is_supported_url("ftp://example.com/file")
    assert not is_supported_url("not a url")
    assert not is_supported_url("")


def test_sanitize_filename():
    assert sanitize_filename('a/b:c*d?"e<f>g|h') == "a_b_c_d__e_f_g_h"
    assert sanitize_filename("   ") == "download"


def test_parse_time():
    assert parse_time(90) == 90.0
    assert parse_time("90") == 90.0
    assert parse_time("1:30") == 90.0
    assert parse_time("01:02:03.5") == 3723.5
    for bad in ("", "-5", "abc", "1:2:3:4", True):
        with pytest.raises(ValueError):
            parse_time(bad)


def test_format_helpers():
    assert format_duration(90) == "01:30"
    assert format_duration(3725) == "01:02:05"
    assert format_bytes(512) == "512 B"
    assert format_bytes(2048) == "2.0 KB"
    assert format_bytes(None) == "?"


def test_parse_languages():
    assert parse_languages("en, fa ,en,") == ["en", "fa"]
    assert parse_languages(["en", "fa", "en"]) == ["en", "fa"]


def test_read_urls_file(tmp_path):
    path = tmp_path / "urls.txt"
    path.write_text(
        "# comment\nhttps://example.com/1\n\n  https://example.com/2  \n", encoding="utf-8"
    )
    assert read_urls_file(path) == ["https://example.com/1", "https://example.com/2"]
    with pytest.raises(ValueError):
        read_urls_file(tmp_path / "missing.txt")


def test_parse_headers():
    assert parse_headers(["X-Test: 1", "Accept: */*"]) == {"X-Test": "1", "Accept": "*/*"}
    assert parse_headers(None) == {}
    with pytest.raises(ValueError):
        parse_headers(["broken"])
    with pytest.raises(ValueError):
        parse_headers([": value"])


def test_video_format_selector():
    assert video_format_selector("best").startswith("bestvideo+bestaudio")
    assert "[height<=720]" in video_format_selector(720)
    sel = video_format_selector("1080", codec="h264", framerate=30)
    assert "[height<=1080][vcodec^=h264][fps<=30]" in sel
    with pytest.raises(ValueError):
        video_format_selector("abc")
    with pytest.raises(ValueError):
        video_format_selector("720", framerate="fast")
