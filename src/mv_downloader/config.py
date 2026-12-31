"""Persistent user configuration for MV Downloader."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from .exceptions import ConfigError

APP_NAME = "mv-downloader"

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
}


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
