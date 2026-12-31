"""Check versions and update yt-dlp. Optional ffmpeg helper."""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any, Dict, Optional
from urllib.request import Request, urlopen

from .utils import find_ffmpeg


def installed_ytdlp_version() -> Optional[str]:
    """Return the installed yt-dlp version, or None when it is missing."""
    try:
        import yt_dlp.version as version  # type: ignore

        return str(getattr(version, "__version__", "")) or None
    except Exception:
        return None


def latest_pypi_version(package: str = "yt-dlp", timeout: float = 5.0) -> Optional[str]:
    """Ask PyPI for the newest version of *package*. Return None on network errors."""
    url = f"https://pypi.org/pypi/{package}/json"
    request = Request(url, headers={"User-Agent": "mv-downloader (https://github.com/MrAmirR3zaie)"})
    try:
        with urlopen(request, timeout=timeout) as response:
            data: Dict[str, Any] = json.loads(response.read().decode("utf-8"))
        return str((data.get("info") or {}).get("version") or "") or None
    except Exception:
        return None


def _version_key(value: str) -> tuple:
    parts = []
    for chunk in str(value).replace("-", ".").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def check_for_update(
    package: str = "yt-dlp", timeout: float = 5.0
) -> Dict[str, Any]:
    """Compare the installed version of *package* with PyPI."""
    current = installed_ytdlp_version() if package == "yt-dlp" else None
    latest = latest_pypi_version(package, timeout=timeout)
    available = False
    if current and latest:
        available = _version_key(latest) > _version_key(current)
    return {
        "package": package,
        "current": current,
        "latest": latest,
        "update_available": available,
        "offline": latest is None,
    }


def update_ytdlp(timeout: float = 300.0) -> Dict[str, Any]:
    """Run ``pip install -U yt-dlp`` with the current Python interpreter."""
    command = [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"]
    try:
        proc = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "output": str(exc), "command": command}
    return {"ok": proc.returncode == 0, "output": proc.stdout or "", "command": command}


def ensure_ffmpeg(timeout: float = 300.0) -> Dict[str, Any]:
    """Return an ffmpeg binary path, installing ``imageio-ffmpeg`` if needed."""
    existing = find_ffmpeg()
    if existing:
        return {"ok": True, "path": existing, "installed": False}
    try:
        import imageio_ffmpeg  # type: ignore

        path = imageio_ffmpeg.get_ffmpeg_exe()
        return {"ok": True, "path": path, "installed": False}
    except Exception:
        pass
    command = [sys.executable, "-m", "pip", "install", "imageio-ffmpeg"]
    try:
        proc = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "path": None, "installed": False, "error": str(exc)}
    if proc.returncode != 0:
        return {
            "ok": False,
            "path": None,
            "installed": False,
            "error": (proc.stdout or "").strip().splitlines()[-1:] or "pip failed",
        }
    try:
        import imageio_ffmpeg  # type: ignore

        path = imageio_ffmpeg.get_ffmpeg_exe()
        return {"ok": True, "path": path, "installed": True}
    except Exception as exc:
        return {"ok": False, "path": None, "installed": True, "error": str(exc)}


__all__ = [
    "installed_ytdlp_version",
    "latest_pypi_version",
    "check_for_update",
    "update_ytdlp",
    "ensure_ffmpeg",
]
