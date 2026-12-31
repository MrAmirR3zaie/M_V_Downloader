"""Helper functions for MV Downloader."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Union
from urllib.parse import urlparse

_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)
_INVALID_FS_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def is_supported_url(url: str) -> bool:
    """Return True when *url* looks like an http(s) URL."""
    if not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    return bool(parsed.scheme in ("http", "https") and parsed.netloc and _URL_RE.match(url.strip()))


def sanitize_filename(name: str, replacement: str = "_") -> str:
    """Remove characters that are invalid in file names on common systems."""
    cleaned = _INVALID_FS_CHARS.sub(replacement, name).strip(" .")
    return cleaned or "download"


def parse_time(value: Union[str, int, float]) -> float:
    """Convert a time value to seconds.

    Accepted forms: ``90``, ``1:30``, ``01:02:03`` and ``01:02:03.5``.
    Raises ValueError for negative or malformed values.
    """
    if isinstance(value, bool):
        raise ValueError(f"Invalid time value: {value!r}")
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        text = str(value).strip()
        if not text:
            raise ValueError("Empty time value")
        if text.startswith("-"):
            raise ValueError(f"Time cannot be negative: {value!r}")
        parts = text.split(":")
        if len(parts) > 3:
            raise ValueError(f"Invalid time value: {value!r}")
        try:
            numbers = [float(part) for part in parts]
        except ValueError as exc:
            raise ValueError(f"Invalid time value: {value!r}") from exc
        seconds = 0.0
        for number in numbers:
            seconds = seconds * 60 + number
    if seconds < 0:
        raise ValueError(f"Time cannot be negative: {value!r}")
    return seconds


def format_duration(seconds: Union[int, float]) -> str:
    """Format seconds as ``MM:SS`` or ``HH:MM:SS``."""
    total = int(max(0, round(float(seconds))))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_bytes(size: Optional[Union[int, float]]) -> str:
    """Format a byte count with a short unit, e.g. ``4.2 MB``."""
    if not size or size < 0:
        return "?"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


def parse_languages(value: Union[str, Sequence[str]]) -> List[str]:
    """Normalize a comma separated string or a sequence of languages."""
    if isinstance(value, str):
        items: Iterable[str] = value.split(",")
    else:
        items = value
    result: List[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in result:
            result.append(text)
    return result


def read_urls_file(path: Union[str, os.PathLike[str]]) -> List[str]:
    """Read URLs from a text file (one per line, ``#`` starts a comment)."""
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise ValueError(f"URL file not found: {file_path}")
    urls: List[str] = []
    for raw_line in file_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        urls.append(line)
    return urls


def parse_headers(values: Optional[Iterable[str]]) -> Dict[str, str]:
    """Parse ``Key: Value`` header strings into a dictionary."""
    headers: Dict[str, str] = {}
    for item in values or []:
        if ":" not in str(item):
            raise ValueError(f"Invalid header {item!r}. Use 'Key: Value'.")
        key, value = str(item).split(":", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"Invalid header {item!r}. Header name is empty.")
        headers[key] = value.strip()
    return headers


def find_ffmpeg() -> Optional[str]:
    """Return the path of the ffmpeg binary, or None when it is not found."""
    path = shutil.which("ffmpeg")
    if path:
        return path
    env_path = os.environ.get("FFMPEG_BINARY")
    if env_path and Path(env_path).is_file():
        return env_path
    return None


def check_ffmpeg() -> bool:
    """Return True when ffmpeg can be run."""
    binary = find_ffmpeg()
    if not binary:
        return False
    try:
        proc = subprocess.run(
            [binary, "-version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def ensure_dir(path: os.PathLike[str] | str) -> Path:
    """Create *path* if needed and return it as an absolute Path."""
    directory = Path(path).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def scan_partial_files(directory: Union[str, os.PathLike[str]]) -> List[Path]:
    """Return partial download files (``*.part``) in *directory*, newest first."""
    root = Path(directory).expanduser()
    if not root.is_dir():
        return []
    found: List[Path] = []
    for path in root.glob("*.part"):
        if path.is_file():
            found.append(path)
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return found


def video_format_selector(
    quality: str | int = "best",
    codec: Optional[str] = None,
    framerate: Optional[str | int] = None,
) -> str:
    """Build a yt-dlp format selector for video + audio."""
    filters = []
    if str(quality).lower() not in ("best", "", "0", "none"):
        q = str(quality).lower().replace("p", "")
        if not q.isdigit():
            raise ValueError(f"Invalid video quality: {quality!r}")
        filters.append(f"[height<={q}]")
    if codec:
        filters.append(f"[vcodec^={codec}]")
    if framerate:
        fps = str(framerate).replace("fps", "")
        if not fps.isdigit():
            raise ValueError(f"Invalid framerate: {framerate!r}")
        filters.append(f"[fps<={fps}]")

    video_filter = "".join(filters)
    return (
        f"bestvideo{video_filter}+bestaudio/best{video_filter}/"
        f"bestvideo[vcodec^=avc1]+bestaudio/best"
    )
