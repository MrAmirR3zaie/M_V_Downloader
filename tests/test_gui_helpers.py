"""Tests for GUI helpers and the ffplay-based player (no display needed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from mediavault.exceptions import MVDError
from mediavault.gui_ext import PALETTES, palette_for, resolve_theme
from mediavault.player import MediaPlayer, build_play_command
from mediavault.tray import TrayApp


def test_themes_and_palettes():
    assert resolve_theme("light") == "light"
    assert resolve_theme("dark") == "dark"
    assert resolve_theme("unknown") == "light"
    assert resolve_theme("system") in ("light", "dark")
    dark = palette_for("dark")
    assert dark["bg"] != PALETTES["light"]["bg"]
    dark["bg"] = "#000000"
    assert PALETTES["dark"]["bg"] != "#000000"  # returns a copy


def test_player_command_building(tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"data")
    subtitle = tmp_path / "sub.srt"
    subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    command = build_play_command(media, start=12.5, speed=1.5, volume=65, fullscreen=True, subtitle=subtitle, has_video=True, ffplay="/usr/bin/ffplay")
    assert command[0] == "/usr/bin/ffplay"
    assert "12.50" in command and "-fs" in command and "65" in command
    vf = command[command.index("-vf") + 1]
    assert "setpts=PTS/1.5" in vf and "subtitles=" in vf
    af = command[command.index("-af") + 1]
    assert af.startswith("atempo=")
    assert command[-1] == str(media)
    audio = tmp_path / "song.mp3"
    audio.write_bytes(b"data")
    audio_cmd = build_play_command(audio, speed=0.25, has_video=False, ffplay="/usr/bin/ffplay")
    assert "-vf" not in audio_cmd
    af_audio = audio_cmd[audio_cmd.index("-af") + 1].split(",")
    assert len(af_audio) == 2 and all(part.startswith("atempo=0.5") for part in af_audio)
    with pytest.raises(MVDError):
        build_play_command(tmp_path / "missing.mp4", ffplay="/usr/bin/ffplay")
    with pytest.raises(MVDError):
        build_play_command(media, speed=9, ffplay="/usr/bin/ffplay")
    with pytest.raises(MVDError):
        build_play_command(media, subtitle=tmp_path / "nope.srt", ffplay="/usr/bin/ffplay")


def test_ffplay_missing_message(tmp_path, monkeypatch):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"data")
    import mediavault.player as player_module

    monkeypatch.setattr(player_module, "player_available", lambda: None)
    with pytest.raises(MVDError, match="ffplay was not found"):
        build_play_command(media)


def test_media_player_state_and_stop(tmp_path):
    events = []
    player = MediaPlayer(on_state=lambda state: events.append(state))
    assert player.running is False and player.pause() is False and player.stop() is None
    assert player.seek(5) is False and player.set_speed(2) is False
    assert player.set_volume(250) is True and player.options["volume"] == 100
    assert events and events[-1]["running"] is False


def test_tray_progress_without_start():
    class FakeIcon:
        title = ""

    app = object.__new__(TrayApp)
    app.title = "MediaVault"
    app._progress = None
    app._paused = False
    app._active = 0
    fake = FakeIcon()
    app._icon = fake
    try:
        app.set_progress(42.5, speed="1.2 MB/s", active=2)
    except Exception:
        # Pillow is optional; title must still be updated before icon drawing.
        pass
    assert "42%" in fake.title and "1.2 MB/s" in fake.title and "2 active" in fake.title
    app.set_progress(10, paused=True, active=1)
    assert "Paused" in fake.title and "1 active" in fake.title
