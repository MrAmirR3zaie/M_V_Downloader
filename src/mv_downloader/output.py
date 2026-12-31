"""Colored terminal output, tables and a multi-file progress display."""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, TextIO

from .progress import progress_line

CODES = {
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "cyan": "36",
    "bold": "1",
    "dim": "2",
}


def supports_color(stream: Optional[TextIO] = None) -> bool:
    """Return True when ANSI colors can be used on *stream*."""
    if os.environ.get("NO_COLOR"):
        return False
    target = stream or sys.stdout
    isatty = getattr(target, "isatty", None)
    try:
        return bool(isatty and isatty()) and os.environ.get("TERM") != "dumb"
    except Exception:
        return False


def colorize(text: str, color: str, stream: Optional[TextIO] = None, force: bool = False) -> str:
    """Wrap *text* in an ANSI color code when the stream supports color."""
    if not force and not supports_color(stream):
        return str(text)
    code = CODES.get(color.lower())
    if not code:
        return str(text)
    return f"\033[{code}m{text}\033[0m"


def render_table(
    headers: Sequence[str],
    rows: Iterable[Sequence[Any]],
    stream: Optional[TextIO] = None,
    use_color: Optional[bool] = None,
) -> str:
    """Format rows as an aligned plain text table (colors only for the header)."""
    row_list = [[("" if cell is None else str(cell)) for cell in row] for row in rows]
    widths = [len(str(h)) for h in headers]
    for row in row_list:
        for index, cell in enumerate(row[: len(widths)]):
            widths[index] = max(widths[index], len(cell))
    color = supports_color(stream) if use_color is None else use_color
    header_line = "  ".join(str(h).ljust(widths[i]) for i, h in enumerate(headers)).rstrip()
    if color:
        header_line = colorize(header_line, "bold", stream, force=True)
    lines = [header_line]
    for row in row_list:
        lines.append(
            "  ".join(
                (row[i] if i < len(row) else "").ljust(widths[i]) for i in range(len(widths))
            ).rstrip()
        )
    return "\n".join(lines)


def status_color(ok: bool) -> str:
    return "green" if ok else "red"


class MultiTerminalProgress:
    """Show one progress line per file at the same time."""

    def __init__(
        self,
        stream: Optional[TextIO] = None,
        width: int = 20,
        enabled: bool = True,
        use_tty: bool = True,
    ):
        self.stream = stream or sys.stderr
        self.width = max(10, int(width))
        self.enabled = enabled
        self.use_tty = use_tty
        self.lines: Dict[str, str] = {}
        self._drawn = 0
        self._last = 0.0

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

    def hook_for(self, name: str):
        """Return a progress hook that updates the line of *name*."""

        def hook(status: Dict[str, Any]) -> None:
            if not isinstance(status, dict):
                return
            data = dict(status)
            data.setdefault("filename", name)
            self.update(name, data)

        return hook

    def auto_hook(self):
        """Return a hook that uses the file name of each status as its line key."""

        def hook(status: Dict[str, Any]) -> None:
            if not isinstance(status, dict):
                return
            key = status.get("filename") or status.get("info_dict", {}).get("title") or "download"
            self.update(str(key), status)

        return hook

    def update(self, name: str, status: Dict[str, Any]) -> None:
        line = progress_line(status, self.width)
        if not line:
            return
        is_new = str(name) not in self.lines
        self.lines[str(name)] = line
        self._render(force=is_new or status.get("status") in ("finished", "error"))

    def _render(self, force: bool = False) -> None:
        if not self._is_enabled():
            return
        now = time.monotonic()
        if not force and now - self._last < 0.12:
            return
        self._last = now
        if self._drawn:
            self.stream.write(f"\r\033[{self._drawn}A")
        ordered = list(self.lines.values())
        for line in ordered:
            self.stream.write("\r\033[K" + line + "\n")
        self._drawn = len(ordered)
        try:
            self.stream.flush()
        except Exception:
            pass

    def finish(self) -> None:
        """Write a final newline after the last progress block."""
        if self._is_enabled() and self._drawn:
            self.stream.write("\n")
            self.stream.flush()
            self._drawn = 0


__all__ = [
    "supports_color",
    "colorize",
    "render_table",
    "status_color",
    "MultiTerminalProgress",
]
