"""Tests for the encoded author record and the CLI parser."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import mv_downloader  # noqa: E402
from mv_downloader import _branding  # noqa: E402
from mv_downloader.cli import build_parser, main  # noqa: E402


def test_branding_record():
    assert mv_downloader.AUTHOR == "MrAmirRezaie"
    assert mv_downloader.GITHUB_URL == "https://github.com/MrAmirR3zaie"
    assert mv_downloader.LICENSE_NAME == "MV Downloader Attribution License"
    assert mv_downloader.verify_branding() is True
    assert _branding.__file__.endswith("_branding.py")


def test_branding_detects_change():
    original = _branding.AUTHOR
    try:
        _branding.AUTHOR = "SomeoneElse"
        assert _branding.verify_branding() is False
        with pytest.raises(mv_downloader.BrandingError):
            _branding.verify_branding(raise_on_error=True)
    finally:
        _branding.AUTHOR = original


def test_parser_has_all_commands():
    parser = build_parser()
    no_args = ("menu", "doctor", "history", "config")
    for command in (
        "music", "video", "playlist", "subtitles", "preview", "clip", "chapters",
        "thumbnail", "search", "formats", "batch", "history", "info", "config",
        "doctor", "menu",
    ):
        argv = [command] if command in no_args else [command, "x"]
        args = parser.parse_args(argv)
        assert args.command == command


def test_version_output(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert mv_downloader.__version__ in out
    assert "MrAmirRezaie" in out
    assert "https://github.com/MrAmirR3zaie" in out


def test_config_command(tmp_path, capsys):
    cfg_path = tmp_path / "config.json"
    assert main(["config", "set", "audio_format", "flac", "--config-file", str(cfg_path)]) == 0
    capsys.readouterr()
    assert main(["config", "show", "--config-file", str(cfg_path)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["audio_format"] == "flac"


def test_doctor_command(capsys):
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "MrAmirRezaie" in out
    assert "ffmpeg" in out
