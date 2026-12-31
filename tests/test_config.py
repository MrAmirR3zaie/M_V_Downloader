"""Unit tests for Config and models."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mv_downloader.config import Config  # noqa: E402
from mv_downloader.exceptions import ConfigError  # noqa: E402
from mv_downloader.models import DownloadResult, MediaType  # noqa: E402


def test_config_roundtrip(tmp_path):
    path = tmp_path / "config.json"
    cfg = Config(path)
    assert cfg.get("audio_format") == "mp3"
    cfg.set("audio_format", "flac")
    cfg.set("retries", 5)

    again = Config(path)
    assert again.get("audio_format") == "flac"
    assert again.get("retries") == 5

    again.reset()
    assert Config(path).get("audio_format") == "mp3"


def test_config_invalid_json(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError):
        Config(path)


def test_download_result():
    r = DownloadResult(url="https://x.test/v", ok=True, path=Path("/tmp/a.mp3"), media_type=MediaType.MUSIC)
    assert bool(r) is True
    data = r.as_dict()
    assert data["ok"] and data["media_type"] == "music"
    assert not DownloadResult(url="u", ok=False, error="boom")
