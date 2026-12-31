"""Health checks and GitHub issue report links."""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlencode

from .config import Config, default_config_path
from .updater import installed_ytdlp_version
from .utils import check_ffmpeg, find_ffmpeg

DEFAULT_ISSUE_BASE = "https://github.com/MrAmirR3zaie/issues/new"


def health_check(include_network: bool = False) -> Dict[str, Any]:
    """Run local checks and return a report with an overall ``ok`` flag."""
    checks: Dict[str, Dict[str, Any]] = {}
    checks["python"] = {
        "ok": sys.version_info >= (3, 9),
        "detail": sys.version.split()[0],
    }
    ytdlp = installed_ytdlp_version()
    checks["yt_dlp"] = {"ok": bool(ytdlp), "detail": ytdlp or "missing"}
    ffmpeg_bin = find_ffmpeg()
    ffmpeg_ok = check_ffmpeg() if ffmpeg_bin else False
    checks["ffmpeg"] = {
        "ok": ffmpeg_ok,
        "detail": ffmpeg_bin or "not found",
        "warning": bool(ffmpeg_bin and not ffmpeg_ok),
    }
    config_path = default_config_path()
    writable = False
    config_ok = True
    detail = str(config_path)
    try:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        probe = config_path.parent / ".mvd-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable = True
        Config(config_path).as_dict()
    except Exception as exc:
        config_ok = "Cannot read config" not in str(exc)
        detail = f"{config_path} ({exc})"
    checks["config"] = {"ok": bool(writable and config_ok), "detail": detail}
    checks["whisper"] = {
        "ok": True,
        "optional": True,
        "detail": "installed" if importlib.util.find_spec("faster_whisper") else "not installed (optional)",
    }
    checks["tkinter"] = {
        "ok": True,
        "optional": True,
        "detail": "available" if importlib.util.find_spec("tkinter") else "not installed (optional)",
    }
    try:
        usage = shutil.disk_usage(Path.cwd())
        free_mb = usage.free // (1024 * 1024)
        checks["disk"] = {"ok": free_mb > 100, "detail": f"{free_mb} MB free"}
    except OSError as exc:
        checks["disk"] = {"ok": False, "detail": str(exc)}
    if include_network:
        from .updater import check_for_update

        info = check_for_update()
        checks["network"] = {
            "ok": not info.get("offline", False),
            "detail": f"latest yt-dlp {info.get('latest')}" if info.get("latest") else "offline",
        }
    ok = all(
        item.get("ok", True)
        for name, item in checks.items()
        if name != "ffmpeg" and not item.get("optional")
    )
    # ffmpeg is needed for many features; report it as a warning, not a hard failure here.
    warnings = [name for name, item in checks.items() if name == "ffmpeg" and not item.get("ok")]
    return {"ok": ok, "checks": checks, "warnings": warnings}


def environment_text() -> str:
    """Return a short text block with useful details for a bug report."""
    from . import __version__

    return "\n".join(
        [
            f"mv-downloader: {__version__}",
            f"author: MrAmirRezaie (https://github.com/MrAmirR3zaie)",
            f"python: {sys.version.split()[0]}",
            f"platform: {sys.platform}",
            f"yt-dlp: {installed_ytdlp_version() or 'missing'}",
            f"ffmpeg: {find_ffmpeg() or 'not found'}",
        ]
    )


def collect_issue_body(error: Optional[str] = None, extra: Optional[Dict[str, Any]] = None) -> str:
    """Build the markdown body for a GitHub issue."""
    parts = ["## What happened", str(error or "Describe the problem here."), "", "## Environment"]
    parts.append("```text\n" + environment_text() + "\n```")
    if extra:
        parts.append("")
        parts.append("## Details")
        for key, value in extra.items():
            parts.append(f"- {key}: {value}")
    return "\n".join(parts)


def report_issue_url(
    title: str,
    body: str,
    base_url: Optional[str] = None,
) -> str:
    """Return a prefilled GitHub new-issue link."""
    base = base_url or os.environ.get("MVD_ISSUE_URL") or DEFAULT_ISSUE_BASE
    query = urlencode({"title": f"[Bug] {title}".strip(), "body": body})
    return f"{base}?{query}"


__all__ = [
    "health_check",
    "environment_text",
    "collect_issue_body",
    "report_issue_url",
    "DEFAULT_ISSUE_BASE",
]
