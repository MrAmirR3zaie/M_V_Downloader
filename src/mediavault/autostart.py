"""Start MediaVault when the user signs in (Linux, macOS, Windows)."""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .exceptions import MVDError

APP_ID = "mediavault"
MAC_LABEL = "com.mediavault.app"
WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WINDOWS_VALUE = "MediaVault"


def current_platform(platform: Optional[str] = None) -> str:
    value = str(platform or sys.platform).lower()
    if value.startswith("win"):
        return "win32"
    if value == "darwin" or value.startswith("darwin"):
        return "darwin"
    return "linux"


def launcher_command(args: Optional[List[str]] = None) -> List[str]:
    """Return the command that starts the desktop app."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *(args or ["gui"])]
    return [sys.executable, "-m", "mediavault", *(args or ["gui"])]


def autostart_path(platform: Optional[str] = None, home: Optional[Path] = None) -> Optional[Path]:
    """Return the file used for autostart (Windows uses the registry)."""
    system = current_platform(platform)
    base_home = Path(home).expanduser() if home else Path.home()
    if system == "win32":
        return None
    if system == "darwin":
        return base_home / "Library" / "LaunchAgents" / f"{MAC_LABEL}.plist"
    config_home = (
        Path(home).expanduser() / ".config"
        if home is not None
        else Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    )
    return config_home / "autostart" / f"{APP_ID}.desktop"


def _plist(command: List[str]) -> str:
    from xml.sax.saxutils import escape

    args = "\n".join(f"        <string>{escape(part)}</string>" for part in command)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{MAC_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
{args}
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>ProcessType</key>
    <string>Interactive</string>
</dict>
</plist>
"""


def _desktop_entry(command: List[str]) -> str:
    escaped = " ".join(shlex.quote(part) for part in command)
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_ID}\n"
        "Comment=MediaVault downloader\n"
        f"Exec={escaped}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
        "Hidden=false\n"
    )


def enable_autostart(
    args: Optional[List[str]] = None,
    *,
    platform: Optional[str] = None,
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Turn autostart on. Return where it was written."""
    system = current_platform(platform)
    command = launcher_command(args)
    if system == "win32":
        try:
            import winreg  # type: ignore
        except Exception as exc:  # pragma: no cover - non-Windows
            raise MVDError("Windows registry is not available on this system.") from exc
        quoted = " ".join(f'"{part}"' if " " in part else part for part in command)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY) as key:
            winreg.SetValueEx(key, WINDOWS_VALUE, 0, winreg.REG_SZ, quoted)
        return {"ok": True, "platform": system, "location": f"HKCU\\{WINDOWS_RUN_KEY}", "command": command}
    path = autostart_path(system, home)
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    content = _plist(command) if system == "darwin" else _desktop_entry(command)
    path.write_text(content, encoding="utf-8")
    return {"ok": True, "platform": system, "location": str(path), "command": command}


def disable_autostart(
    *, platform: Optional[str] = None, home: Optional[Path] = None
) -> Dict[str, Any]:
    """Turn autostart off."""
    system = current_platform(platform)
    if system == "win32":
        try:
            import winreg  # type: ignore
        except Exception as exc:  # pragma: no cover - non-Windows
            raise MVDError("Windows registry is not available on this system.") from exc
        removed = False
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, WINDOWS_VALUE)
                removed = True
        except FileNotFoundError:
            removed = False
        return {"ok": True, "platform": system, "removed": removed}
    path = autostart_path(system, home)
    assert path is not None
    if path.is_file():
        path.unlink()
        return {"ok": True, "platform": system, "removed": True, "location": str(path)}
    return {"ok": True, "platform": system, "removed": False, "location": str(path)}


def is_autostart_enabled(
    *, platform: Optional[str] = None, home: Optional[Path] = None
) -> bool:
    """Return True when autostart is turned on."""
    system = current_platform(platform)
    if system == "win32":
        try:
            import winreg  # type: ignore
        except Exception:  # pragma: no cover - non-Windows
            return False
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY) as key:
                value, _kind = winreg.QueryValueEx(key, WINDOWS_VALUE)
                return bool(value)
        except FileNotFoundError:
            return False
    path = autostart_path(system, home)
    if path is None or not path.is_file():
        return False
    text = path.read_text(encoding="utf-8", errors="replace")
    if system == "darwin":
        return MAC_LABEL in text
    return "Hidden=false" not in text.replace(" ", "") or "X-GNOME-Autostart-enabled=true" in text


def autostart_status(
    *, platform: Optional[str] = None, home: Optional[Path] = None
) -> Dict[str, Any]:
    """Return platform, location and enabled state."""
    system = current_platform(platform)
    path = autostart_path(system, home)
    return {
        "platform": system,
        "location": str(path) if path else f"HKCU\\{WINDOWS_RUN_KEY}",
        "enabled": is_autostart_enabled(platform=system, home=home),
        "command": launcher_command(),
    }


__all__ = [
    "autostart_path",
    "autostart_status",
    "current_platform",
    "disable_autostart",
    "enable_autostart",
    "is_autostart_enabled",
    "launcher_command",
]
