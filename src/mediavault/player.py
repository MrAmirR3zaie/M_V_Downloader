"""Built-in media player control based on ffplay (ships with ffmpeg).

The player runs ffplay in its own window.  It supports play/pause, stop,
fullscreen, seek, speed, volume, subtitles and subtitle language files.
On systems without ffplay a clear error explains which package to install.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

from .exceptions import MVDError

SUPPORTED_VIDEO = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".m4v", ".ts", ".wmv", ".mpg", ".mpeg", ".3gp", ".ogv")
SUPPORTED_AUDIO = (".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma")
SPEEDS = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)


def player_available() -> Optional[str]:
    """Return the ffplay binary path or None."""
    return shutil.which("ffplay")


def _atempo_chain(factor: float) -> List[str]:
    """Build atempo filters for factors outside the 0.5-2.0 range."""
    filters: List[str] = []
    remaining = float(factor)
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    filters.append(f"atempo={remaining:.4f}")
    return filters


def build_play_command(
    path: Union[str, os.PathLike[str]],
    *,
    start: float = 0.0,
    speed: float = 1.0,
    volume: int = 80,
    fullscreen: bool = False,
    subtitle: Optional[Union[str, os.PathLike[str]]] = None,
    has_video: bool = True,
    ffplay: Optional[str] = None,
) -> List[str]:
    """Return the ffplay command line for one file."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise MVDError(f"File not found: {source}")
    binary = ffplay or player_available()
    if not binary:
        raise MVDError(
            "ffplay was not found. Install ffmpeg with ffplay (for example: brew install ffmpeg, "
            "apt install ffmpeg) or set FFMPEG_BINARY next to ffplay."
        )
    speed_value = float(speed or 1.0)
    if not 0.25 <= speed_value <= 4.0:
        raise MVDError("Playback speed must be between 0.25 and 4.")
    command: List[str] = [binary, "-autoexit", "-loglevel", "error", "-volume", str(max(0, min(100, int(volume))))]
    if start and float(start) > 0:
        command += ["-ss", f"{float(start):.2f}"]
    if fullscreen:
        command.append("-fs")
    video_filters: List[str] = []
    audio_filters: List[str] = []
    if abs(speed_value - 1.0) > 0.001:
        if has_video:
            video_filters.append(f"setpts=PTS/{speed_value:g}")
        audio_filters.extend(_atempo_chain(speed_value))
    if subtitle:
        sub_path = Path(subtitle).expanduser()
        if not sub_path.is_file():
            raise MVDError(f"Subtitle file not found: {sub_path}")
        escaped = str(sub_path).replace("\\", "/").replace(":", "\\:")
        if has_video:
            video_filters.append(f"subtitles='{escaped}'")
    if video_filters:
        command += ["-vf", ",".join(video_filters)]
    if audio_filters:
        command += ["-af", ",".join(audio_filters)]
    command.append(str(source))
    return command


class MediaPlayer:
    """Small controller around one ffplay process."""

    def __init__(self, on_state: Optional[Callable[[Dict[str, Any]], None]] = None):
        self.process: Optional[subprocess.Popen[Any]] = None
        self.current_file: Optional[str] = None
        self.on_state = on_state
        self.paused = False
        self.options: Dict[str, Any] = {"start": 0.0, "speed": 1.0, "volume": 80, "fullscreen": False, "subtitle": None}

    def _emit(self, **state: Any) -> None:
        payload = {"running": self.running, "paused": self.paused, "file": self.current_file, **state}
        if self.on_state:
            try:
                self.on_state(payload)
            except Exception:
                pass

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def play(
        self,
        path: Union[str, os.PathLike[str]],
        *,
        start: Optional[float] = None,
        speed: Optional[float] = None,
        volume: Optional[int] = None,
        fullscreen: Optional[bool] = None,
        subtitle: Optional[str] = None,
        has_video: bool = True,
    ) -> List[str]:
        if self.running:
            self.stop()
        source = Path(path).expanduser()
        if source.suffix.lower() in SUPPORTED_AUDIO:
            has_video = False
        opts = dict(self.options)
        if start is not None:
            opts["start"] = float(start)
        if speed is not None:
            opts["speed"] = float(speed)
        if volume is not None:
            opts["volume"] = int(volume)
        if fullscreen is not None:
            opts["fullscreen"] = bool(fullscreen)
        if subtitle is not None:
            opts["subtitle"] = subtitle
        command = build_play_command(
            source, start=opts["start"], speed=opts["speed"], volume=opts["volume"],
            fullscreen=opts["fullscreen"], subtitle=opts["subtitle"], has_video=has_video,
        )
        self.options = opts
        self.current_file = str(source)
        self.paused = False
        self.process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._emit(command=command)
        return command

    def pause(self) -> bool:
        """Pause or continue the player.  Uses SIGSTOP/SIGCONT on POSIX."""
        if not self.running or self.process is None:
            return False
        if os.name == "nt":
            self._emit(error="Pause is not available with ffplay on Windows; stop the player instead.")
            return False
        try:
            if self.paused:
                self.process.send_signal(signal.SIGCONT)
            else:
                self.process.send_signal(signal.SIGSTOP)
            self.paused = not self.paused
            self._emit()
            return True
        except (OSError, ProcessLookupError):
            return False

    def toggle_pause(self) -> bool:
        return self.pause()

    def stop(self) -> None:
        if self.process is not None:
            try:
                if os.name != "nt" and self.paused:
                    self.process.send_signal(signal.SIGCONT)
                self.process.terminate()
                self.process.wait(timeout=3)
            except Exception:
                try:
                    self.process.kill()
                except Exception:
                    pass
            self.process = None
        self.paused = False
        self._emit()

    def seek(self, seconds: float) -> bool:
        """Restart playback from *seconds* in the current file."""
        if not self.current_file or not Path(self.current_file).is_file():
            return False
        self.options["start"] = max(0.0, float(seconds))
        has_video = Path(self.current_file).suffix.lower() not in SUPPORTED_AUDIO
        self.play(self.current_file, start=self.options["start"], has_video=has_video)
        return True

    def set_speed(self, speed: float) -> bool:
        if not self.current_file:
            return False
        self.options["speed"] = float(speed)
        has_video = Path(str(self.current_file)).suffix.lower() not in SUPPORTED_AUDIO
        self.play(str(self.current_file), speed=self.options["speed"], has_video=has_video)
        return True

    def set_fullscreen(self, fullscreen: bool) -> bool:
        if not self.current_file:
            return False
        self.options["fullscreen"] = bool(fullscreen)
        has_video = Path(str(self.current_file)).suffix.lower() not in SUPPORTED_AUDIO
        self.play(str(self.current_file), fullscreen=self.options["fullscreen"], has_video=has_video)
        return True

    def set_volume(self, volume: int) -> bool:
        self.options["volume"] = max(0, min(100, int(volume)))
        return True

    def set_subtitle(self, subtitle: Optional[str]) -> bool:
        if not self.current_file:
            self.options["subtitle"] = subtitle
            return True
        return self.restart_with(subtitle=subtitle)

    def restart_with(self, **changes: Any) -> bool:
        if not self.current_file:
            return False
        has_video = Path(str(self.current_file)).suffix.lower() not in SUPPORTED_AUDIO
        self.play(str(self.current_file), has_video=has_video, **changes)
        return True


__all__ = [
    "MediaPlayer",
    "SPEEDS",
    "SUPPORTED_AUDIO",
    "SUPPORTED_VIDEO",
    "build_play_command",
    "player_available",
]
