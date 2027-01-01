"""Persistent user configuration for MediaVault."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from .exceptions import ConfigError

APP_NAME = "mediavault"

DEFAULTS: Dict[str, Any] = {
    "output_dir": ".",
    "proxy": None,
    "audio_format": "mp3",
    "audio_quality": "320",
    "video_format": "mp4",
    "video_quality": "best",
    "subtitle_languages": ["en"],
    "retries": 3,
    "rate_limit": None,
    "filename_template": None,
    "download_archive": None,
    "history_file": None,
    "embed_thumbnail": False,
    "write_thumbnail": False,
    "write_info_json": False,
    "sponsorblock": None,
    "no_overwrites": False,
    "restrict_filenames": False,
    "socket_timeout": 30,
    "progress": True,
    "queue_file": None,
    "language": "en",
    "proxies": [],
    "user_agents": [],
    "max_filesize": None,
    "notify_system": False,
    "telegram_token": None,
    "telegram_chat_id": None,
    "plugins_dir": None,
    "quality_profile": None,
    "webhook_url": None,
    "webhook_secret": None,
    "retry_base_delay": 0.5,
    "retry_max_delay": 8.0,
    "min_free_space_mb": 0,
    "rss_interval": 60,
    "sync_interval": 60,
    "backup_provider": None,
    "backup_url": None,
    "backup_user": None,
    "backup_remote_dir": "",
    "minimize_to_tray": False,
    "theme": "system",
    "font_size": 10,
    "font_family": None,
    "schedule_enabled": False,
    "schedule_windows": [],
    "schedule_timezone": None,
    "queue_concurrency": 1,
    "queue_window": None,
    "queue_max_attempts": 1,
    "backup_retention": 7,
    "backup_frequency": "daily",
    "allow_registration": False,
    "library_dir": None,
}

# Keys that must not be exported or written to logs in clear text.
SENSITIVE_KEYS = (
    "telegram_token",
    "webhook_secret",
    "proxy",
)
REDACTED = "***"


def default_config_path() -> Path:
    """Return the platform-specific path of the config file."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / APP_NAME / "config.json"


class Config:
    """Read and write user preferences as a JSON file."""

    def __init__(self, path: Optional[os.PathLike[str] | str] = None):
        self.path = Path(path).expanduser() if path else default_config_path()
        self._data: Dict[str, Any] = dict(DEFAULTS)
        self.load()

    def load(self) -> Dict[str, Any]:
        if self.path.exists():
            try:
                with self.path.open("r", encoding="utf-8") as fh:
                    stored = json.load(fh)
            except (OSError, json.JSONDecodeError) as exc:
                raise ConfigError(f"Cannot read config file {self.path}: {exc}") from exc
            if not isinstance(stored, dict):
                raise ConfigError(f"Config file {self.path} must contain a JSON object.")
            self._data.update(stored)
        return dict(self._data)

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(self._data, fh, indent=2, ensure_ascii=False)
            tmp.replace(self.path)
        except OSError as exc:
            raise ConfigError(f"Cannot write config file {self.path}: {exc}") from exc

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, DEFAULTS.get(key, default))

    def set(self, key: str, value: Any, save: bool = True) -> None:
        self._data[key] = value
        if save:
            self.save()

    def update(self, values: Dict[str, Any], save: bool = True) -> None:
        self._data.update(values)
        if save:
            self.save()

    def reset(self, save: bool = True) -> None:
        self._data = dict(DEFAULTS)
        if save:
            self.save()

    def as_dict(self) -> Dict[str, Any]:
        return dict(self._data)

    def __getitem__(self, key: str) -> Any:
        return self.get(key)

    def __setitem__(self, key: str, value: Any) -> None:
        self.set(key, value)

    # ------------------------------------------------------- backup and sync
def redact_config(values: Dict[str, Any], keep_secrets: bool = False) -> Dict[str, Any]:
    """Return a copy of *values* with sensitive settings removed or hidden."""
    result = dict(values)
    if keep_secrets:
        return result
    for key in SENSITIVE_KEYS:
        if key in result and result[key]:
            result[key] = REDACTED
    if result.get("telegram_chat_id"):
        result["telegram_chat_id"] = str(result["telegram_chat_id"])
    return result


def export_config(
    path: Optional[os.PathLike[str] | str] = None,
    *,
    include_secrets: bool = False,
    config_path: Optional[os.PathLike[str] | str] = None,
) -> Dict[str, Any]:
    """Write the settings to a JSON file for backup or moving to another device.

    Secrets are hidden unless *include_secrets* is True.
    """
    import time as _time

    config = Config(config_path)
    payload: Dict[str, Any] = {
        "format": "mediavault-config",
        "version": 1,
        "exported_at": _time.strftime("%Y-%m-%d %H:%M:%S"),
        "settings": redact_config(config.as_dict(), keep_secrets=include_secrets),
    }
    if path:
        target = Path(path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        payload["path"] = str(target)
    return payload


def import_config(
    source: Dict[str, Any] | os.PathLike[str] | str,
    *,
    merge: bool = True,
    config_path: Optional[os.PathLike[str] | str] = None,
) -> Dict[str, Any]:
    """Load settings from an export file or dict.

    With *merge* True only keys that exist in DEFAULTS are changed. Redacted
    secrets (``***``) and missing secrets keep their local value. Unknown keys
    are reported, not applied.
    """
    if isinstance(source, (str, os.PathLike)):
        file_path = Path(source).expanduser()
        try:
            data = json.loads(file_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"Cannot read config export {file_path}: {exc}") from exc
    else:
        data = dict(source)
    settings = data.get("settings") if isinstance(data.get("settings"), dict) else data
    if not isinstance(settings, dict):
        raise ConfigError("Config export must contain a settings object.")
    config = Config(config_path)
    current = config.as_dict()
    changed: Dict[str, Any] = {}
    skipped: Dict[str, str] = {}
    conflicts: Dict[str, Dict[str, Any]] = {}
    unknown: list[str] = []
    preserved: list[str] = []
    for key, value in settings.items():
        if key not in DEFAULTS:
            unknown.append(str(key))
            continue
        if value == REDACTED:
            preserved.append(key)
            continue
        if key in SENSITIVE_KEYS and value in (None, ""):
            preserved.append(key)
            continue
        if merge and current.get(key) not in (None, "", DEFAULTS.get(key)) and current.get(key) != value:
            conflicts[key] = {"local": current.get(key), "imported": value}
        changed[key] = value
    config.update(changed)
    return {
        "ok": True,
        "applied": sorted(changed),
        "skipped": skipped,
        "conflicts": conflicts,
        "unknown": unknown,
        "preserved": sorted(preserved),
        "path": str(config.path),
    }
