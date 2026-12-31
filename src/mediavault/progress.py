"""Terminal progress bar for downloads."""

from __future__ import annotations

import sys
import time
from typing import Any, Dict, Optional, TextIO

from .utils import format_bytes, format_duration


def progress_line(status: Dict[str, Any], width: int = 28) -> str:
    """Build one progress line from a yt-dlp progress dictionary."""
    if not isinstance(status, dict):
        return ""
    state = status.get("status")
    filename = status.get("filename") or status.get("info_dict", {}).get("title") or ""
    name = str(filename).replace("\\", "/").rsplit("/", 1)[-1]
    if state == "finished":
        total = status.get("total_bytes") or status.get("downloaded_bytes")
        return f"[100%] {name} - finished ({format_bytes(total)})"
    if state == "error":
        return f"[error] {name}"

    downloaded = status.get("downloaded_bytes") or 0
    total = status.get("total_bytes") or status.get("total_bytes_estimate")
    if total:
        percent = max(0.0, min(100.0, downloaded * 100.0 / float(total)))
        filled = int(width * percent / 100.0)
        bar = "#" * filled + "-" * (width - filled)
        size = f"{format_bytes(downloaded)}/{format_bytes(total)}"
    else:
        percent = 0.0
        bar = "?" * width
        size = format_bytes(downloaded)

    speed = status.get("speed")
    speed_text = f"{format_bytes(speed)}/s" if speed else "?/s"
    eta = status.get("eta")
    eta_text = format_duration(eta) if isinstance(eta, (int, float)) and eta >= 0 else "--:--"
    if len(name) > 36:
        name = name[:33] + "..."
    return f"[{bar}] {percent:5.1f}% {size:>18} {speed_text:>10} ETA {eta_text} {name}"


class TerminalProgress:
    """Progress hook that draws a live bar on a text stream.

    Example:
        >>> dl = MVDownloader(progress_hook=TerminalProgress())
    """

    def __init__(
        self,
        stream: Optional[TextIO] = None,
        width: int = 28,
        enabled: bool = True,
        use_tty: bool = True,
    ):
        self.stream = stream or sys.stderr
        self.width = max(10, int(width))
        self.enabled = enabled
        self.use_tty = use_tty
        self.last_line = ""
        self._last_draw = 0.0
        self._active_line = False

    def _is_enabled(self) -> bool:
        if not self.enabled:
            return False
        if not self.use_tty:
            return True
        isatty = getattr(self.stream, "isatty", None)
        try:
            return bool(isatty and isatty())
        except Exception:
            return False

    def __call__(self, status: Dict[str, Any]) -> None:
        if not self._is_enabled():
            return
        state = status.get("status") if isinstance(status, dict) else None
        now = time.monotonic()
        # Throttle drawing to about 8 updates per second.
        if state == "downloading" and now - self._last_draw < 0.12:
            return
        self._last_draw = now
        line = progress_line(status, self.width)
        if not line:
            return
        self.last_line = line
        pad = " " * max(0, len(self.last_line) - len(line)) if self._active_line else ""
        self.stream.write("\r" + line + pad)
        self._active_line = True
        if state in ("finished", "error"):
            self.stream.write("\n")
            self._active_line = False
        try:
            self.stream.flush()
        except Exception:
            pass
