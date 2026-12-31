"""Check versions and update yt-dlp. Optional ffmpeg helper."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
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
    request = Request(url, headers={"User-Agent": "mediavault (https://github.com/MrAmirR3zaie)"})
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
    "installed_mediavault_version",
    "check_mediavault_update",
    "update_mediavault",
]


APP_PACKAGE = "MediaVault"


def installed_mediavault_version() -> str:
    """Return the running MediaVault version."""
    from . import __version__

    return str(__version__)


def check_mediavault_update(timeout: float = 5.0) -> Dict[str, Any]:
    """Compare the installed MediaVault version with PyPI."""
    current = installed_mediavault_version()
    latest = latest_pypi_version(APP_PACKAGE, timeout=timeout)
    available = bool(latest and _version_key(latest) > _version_key(current))
    return {
        "package": APP_PACKAGE,
        "current": current,
        "latest": latest,
        "update_available": available,
        "offline": latest is None,
    }


def _run_pip(
    args: list[str],
    runner: Any,
    timeout: float,
) -> tuple[int, str]:
    import subprocess

    command = [sys.executable, "-m", "pip", *args]
    try:
        proc = runner(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return int(getattr(proc, "returncode", 1)), str(getattr(proc, "stdout", "") or "")


def update_mediavault(
    version: Optional[str] = None,
    *,
    backup_dir: Optional[str] = None,
    timeout: float = 600.0,
    runner: Any = None,
    verify_runner: Any = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Install a newer MediaVault from PyPI with a backup and rollback.

    The config and queue files are kept because they live outside the package.
    If the new version fails to import, the previous version is installed again.
    """
    import subprocess

    run = runner or subprocess.run
    current = installed_mediavault_version()
    info = check_mediavault_update(timeout=min(10.0, timeout))
    target = str(version or info.get("latest") or "").strip()
    if not target:
        return {
            "ok": False,
            "error": "PyPI is not reachable. Try again when you are online.",
            "current": current,
            "latest": None,
            "target": None,
            "updated": False,
            "offline": True,
        }
    if _version_key(target) <= _version_key(current):
        return {
            "ok": True,
            "current": current,
            "latest": info.get("latest"),
            "target": target,
            "updated": False,
            "message": "MediaVault is already up to date.",
        }
    if dry_run:
        return {
            "ok": True,
            "current": current,
            "latest": info.get("latest"),
            "target": target,
            "updated": False,
            "dry_run": True,
            "command": [sys.executable, "-m", "pip", "install", "-U", f"{APP_PACKAGE}=={target}"],
        }

    backup_path = Path(backup_dir).expanduser() if backup_dir else Path.home() / ".cache" / "mediavault" / "backups"
    backup_path.mkdir(parents=True, exist_ok=True)
    backup_code, backup_output = _run_pip(
        ["download", "--no-deps", "--dest", str(backup_path), f"{APP_PACKAGE}=={current}"],
        run,
        timeout,
    )
    backup_ok = backup_code == 0

    install_code, install_output = _run_pip(
        ["install", "-U", "--no-input", f"{APP_PACKAGE}=={target}"],
        run,
        timeout,
    )
    installed_ok = False
    verify_output = ""
    if install_code == 0:
        if verify_runner is not None:
            try:
                installed_ok = bool(verify_runner(target))
            except Exception as exc:
                verify_output = str(exc)
        else:
            verify_code, verify_output = _run_pip(
                ["show", APP_PACKAGE], run, timeout=60.0
            )
            installed_ok = verify_code == 0 and f"Version: {target}" in verify_output
    if install_code == 0 and installed_ok:
        return {
            "ok": True,
            "current": current,
            "latest": info.get("latest"),
            "target": target,
            "updated": True,
            "backup_dir": str(backup_path),
            "backup_ok": backup_ok,
            "output": install_output[-2000:],
        }

    # Roll back to the previous version.
    rollback_code, rollback_output = _run_pip(
        ["install", "--no-input", f"{APP_PACKAGE}=={current}"], run, timeout
    )
    return {
        "ok": False,
        "current": current,
        "latest": info.get("latest"),
        "target": target,
        "updated": False,
        "backup_dir": str(backup_path),
        "backup_ok": backup_ok,
        "error": "The new version was not installed correctly."
        if install_code == 0
        else (install_output.strip().splitlines()[-1:] or ["pip failed"])[0],
        "output": install_output[-2000:],
        "verify_output": verify_output[-500:],
        "rollback": rollback_code == 0,
        "rollback_output": rollback_output[-500:],
    }
