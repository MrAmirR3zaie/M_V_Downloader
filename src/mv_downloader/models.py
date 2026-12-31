"""Data models for MV Downloader."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional


class MediaType(str, Enum):
    """Kind of media to download."""

    MUSIC = "music"
    VIDEO = "video"
    AUDIO = "audio"
    SUBTITLES = "subtitles"
    PLAYLIST = "playlist"
    PREVIEW = "preview"
    CLIP = "clip"
    CHAPTERS = "chapters"
    THUMBNAIL = "thumbnail"
    LIVE = "live"
    GIF = "gif"


@dataclass
class DownloadResult:
    """Result of one download operation."""

    url: str
    ok: bool
    path: Optional[Path] = None
    title: Optional[str] = None
    error: Optional[str] = None
    media_type: Optional[MediaType] = None
    info: Dict[str, Any] = field(default_factory=dict)
    hint: Optional[str] = None

    def __bool__(self) -> bool:
        return self.ok

    def as_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "ok": self.ok,
            "path": str(self.path) if self.path else None,
            "title": self.title,
            "error": self.error,
            "hint": self.hint,
            "media_type": self.media_type.value if self.media_type else None,
        }
