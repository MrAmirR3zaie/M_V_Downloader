"""Smart quality selection profiles and saved presets."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .config import default_config_path
from .exceptions import ConfigError

# Each profile describes limits and preferences. ``selector`` is a yt-dlp
# format string used directly by the downloader. ``pick`` is used with the
# format list returned by ``MVDownloader.formats()``.
PROFILES: Dict[str, Dict[str, Any]] = {
    "best": {
        "description": "Best video and audio available.",
        "audio_only": False,
        "max_height": None,
        "max_fps": None,
        "container": None,
        "codec": None,
        "prefer_codec": None,
        "pick": "best",
        "selector": "bestvideo+bestaudio/best",
    },
    "compatible": {
        "description": "Widest device support: MP4 container and H.264 video.",
        "audio_only": False,
        "max_height": 1080,
        "max_fps": 30,
        "container": "mp4",
        "codec": "avc1",
        "prefer_codec": "avc1",
        "pick": "compatible",
        "selector": (
            "bestvideo[vcodec^=avc1][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[vcodec^=avc1]+bestaudio/best[ext=mp4]/best"
        ),
    },
    "smallest": {
        "description": "Smallest file that is still watchable.",
        "audio_only": False,
        "max_height": 480,
        "max_fps": 30,
        "container": None,
        "codec": None,
        "prefer_codec": None,
        "pick": "smallest",
        "selector": (
            "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=480]+bestaudio/best[height<=480]/worst"
        ),
    },
    "iphone": {
        "description": "iPhone and iPad friendly: H.264 MP4 up to 1080p.",
        "audio_only": False,
        "max_height": 1080,
        "max_fps": 60,
        "container": "mp4",
        "codec": "avc1",
        "prefer_codec": "avc1",
        "pick": "compatible",
        "selector": (
            "bestvideo[vcodec^=avc1][height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[vcodec^=avc1][height<=1080]+bestaudio/best[height<=1080][ext=mp4]/best"
        ),
    },
    "android": {
        "description": "Android phone friendly: MP4 up to 1080p.",
        "audio_only": False,
        "max_height": 1080,
        "max_fps": 60,
        "container": "mp4",
        "codec": None,
        "prefer_codec": None,
        "pick": "compatible",
        "selector": (
            "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"
        ),
    },
    "tablet": {
        "description": "Tablet friendly: MP4 up to 1440p.",
        "audio_only": False,
        "max_height": 1440,
        "max_fps": 60,
        "container": "mp4",
        "codec": None,
        "prefer_codec": None,
        "pick": "best",
        "selector": (
            "bestvideo[height<=1440][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=1440]+bestaudio/best[height<=1440]/best"
        ),
    },
    "desktop": {
        "description": "Desktop and TV: best quality.",
        "audio_only": False,
        "max_height": None,
        "max_fps": None,
        "container": None,
        "codec": None,
        "prefer_codec": None,
        "pick": "best",
        "selector": "bestvideo+bestaudio/best",
    },
    "audio_only": {
        "description": "Audio track only.",
        "audio_only": True,
        "max_height": 0,
        "max_fps": None,
        "container": None,
        "codec": None,
        "prefer_codec": None,
        "pick": "audio",
        "selector": "bestaudio/best",
    },
    "custom": {
        "description": "Your own limits saved as a preset.",
        "audio_only": False,
        "max_height": None,
        "max_fps": None,
        "container": None,
        "codec": None,
        "prefer_codec": None,
        "pick": "best",
        "selector": "bestvideo+bestaudio/best",
    },
}

CUSTOM_PRESET_KEYS = (
    "max_height",
    "max_fps",
    "container",
    "codec",
    "audio_only",
    "audio_format",
    "audio_quality",
    "note",
)


def profile_names() -> List[str]:
    """Return all built-in profile names."""
    return list(PROFILES)


def get_profile(name: str = "best", overrides: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Return a copy of a built-in profile with optional overrides."""
    key = str(name or "best").strip().lower()
    if key not in PROFILES:
        raise ValueError(
            f"Unknown quality profile {name!r}. Use one of {', '.join(PROFILES)}."
        )
    profile = dict(PROFILES[key])
    profile["name"] = key
    for field in CUSTOM_PRESET_KEYS:
        value = (overrides or {}).get(field)
        if value not in (None, ""):
            profile[field] = value
    profile["selector"] = _build_selector(profile)
    return profile


def _build_selector(profile: Mapping[str, Any]) -> str:
    """Build a yt-dlp selector from profile fields."""
    if profile.get("audio_only"):
        return "bestaudio/best"
    if profile.get("name") in PROFILES and not profile.get("_custom"):
        base = str(PROFILES[profile["name"]].get("selector") or "bestvideo+bestaudio/best")
        if not any(
            profile.get(field) not in (None, "", PROFILES[profile["name"]].get(field))
            for field in ("max_height", "max_fps", "codec", "container")
        ):
            return base
    filters: List[str] = []
    if profile.get("max_height"):
        filters.append(f"[height<={int(profile['max_height'])}]")
    if profile.get("max_fps"):
        filters.append(f"[fps<={int(profile['max_fps'])}]")
    codec = profile.get("codec")
    if codec:
        token = _codec_token(str(codec))
        filters.append(f"[vcodec^={token}]")
    suffix = "".join(filters)
    container = profile.get("container")
    ext_filter = f"[ext={container}]" if container else ""
    parts = []
    if codec:
        token = _codec_token(str(codec))
        parts.append(f"bestvideo{vcodec_filter(token)}{suffix}{ext_filter}+bestaudio[ext=m4a]/")
    parts.append(f"bestvideo{suffix}+bestaudio/best{suffix}{ext_filter}/")
    parts.append(f"bestvideo{suffix}+bestaudio/best{suffix}/best")
    return "".join(parts)


def _codec_token(codec: str) -> str:
    text = codec.strip().lower()
    aliases = {
        "h264": "avc1",
        "avc": "avc1",
        "h265": "hev1",
        "hevc": "hev1",
        "vp9": "vp9",
        "av1": "av01",
    }
    return aliases.get(text, text)


def vcodec_filter(token: str) -> str:
    return f"[vcodec^={token}]"


def select_format(
    formats: Sequence[Mapping[str, Any]],
    profile: str = "best",
    overrides: Optional[Mapping[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Pick the best matching format dict from a list of yt-dlp formats."""
    options = get_profile(profile, overrides)
    rows = [dict(row) for row in formats if isinstance(row, Mapping)]
    if not rows:
        return None

    def height_of(row: Mapping[str, Any]) -> int:
        try:
            return int(row.get("height") or 0)
        except (TypeError, ValueError):
            return 0

    def fps_of(row: Mapping[str, Any]) -> float:
        try:
            return float(row.get("fps") or 0)
        except (TypeError, ValueError):
            return 0.0

    def size_of(row: Mapping[str, Any]) -> float:
        try:
            return float(row.get("filesize") or row.get("filesize_approx") or 0)
        except (TypeError, ValueError):
            return 0.0

    def is_audio(row: Mapping[str, Any]) -> bool:
        vcodec = str(row.get("vcodec") or "none").lower()
        return vcodec in ("none", "", "null")

    def is_video(row: Mapping[str, Any]) -> bool:
        return not is_audio(row)

    if options.get("audio_only"):
        audio_rows = [row for row in rows if is_audio(row)]
        pool = audio_rows or rows
        return max(pool, key=lambda row: (size_of(row), str(row.get("format_id") or "")))

    video_rows = [row for row in rows if is_video(row)]
    if not video_rows:
        video_rows = rows
    max_height = options.get("max_height")
    max_fps = options.get("max_fps")
    codec = options.get("codec") or options.get("prefer_codec")
    container = options.get("container")

    def keep(row: Mapping[str, Any]) -> bool:
        if max_height and height_of(row) > int(max_height):
            return False
        if max_fps and fps_of(row) and fps_of(row) > float(max_fps):
            return False
        return True

    pool = [row for row in video_rows if keep(row)] or video_rows

    if container:
        wanted = str(container).strip().lower()
        by_ext = [row for row in pool if str(row.get("ext") or "").lower() == wanted]
        if by_ext:
            pool = by_ext

    if codec:
        token = _codec_token(str(codec))
        by_codec = [
            row
            for row in pool
            if str(row.get("vcodec") or "").lower().startswith(token)
            or str(row.get("vcodec") or "").lower().startswith(str(codec).lower())
        ]
        if by_codec:
            pool = by_codec

    mode = options.get("pick")
    if mode == "smallest":
        non_zero = [row for row in pool if size_of(row) > 0]
        if non_zero:
            return min(non_zero, key=size_of)
        return min(pool, key=lambda row: (height_of(row), fps_of(row)))

    return max(
        pool,
        key=lambda row: (
            height_of(row),
            fps_of(row),
            1 if str(row.get("vcodec") or "").lower().startswith("avc1") else 0,
            size_of(row),
        ),
    )


# --------------------------------------------------------------- saved presets
def default_presets_path() -> Path:
    return default_config_path().parent / "quality_presets.json"


def load_presets(path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    file_path = Path(path).expanduser() if path else default_presets_path()
    if not file_path.is_file():
        return {}
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Cannot read quality presets {file_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Quality presets file {file_path} must contain an object.")
    return {str(name): dict(value) for name, value in data.items() if isinstance(value, dict)}


def save_preset(
    name: str,
    settings: Mapping[str, Any],
    path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Save a named custom profile. Raises ValueError for a bad name."""
    clean = str(name or "").strip().lower().replace(" ", "_")
    if not clean or not all(ch.isalnum() or ch in "_-" for ch in clean):
        raise ValueError("Preset name must use letters, numbers, '_' or '-'.")
    stored = {key: settings.get(key) for key in CUSTOM_PRESET_KEYS if settings.get(key) not in (None, "")}
    file_path = Path(path).expanduser() if path else default_presets_path()
    presets = load_presets(file_path)
    presets[clean] = stored
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"name": clean, **stored}


def delete_preset(name: str, path: Optional[Path] = None) -> bool:
    file_path = Path(path).expanduser() if path else default_presets_path()
    presets = load_presets(file_path)
    if str(name) not in presets:
        return False
    presets.pop(str(name))
    file_path.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


def resolve_profile(
    name: str,
    path: Optional[Path] = None,
    overrides: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Return a built-in profile or a saved custom preset."""
    key = str(name or "best").strip().lower()
    if key in PROFILES:
        return get_profile(key, overrides)
    presets = load_presets(path)
    if key not in presets:
        raise ValueError(
            f"Unknown quality profile {name!r}. Use one of {', '.join(PROFILES)} or a saved preset."
        )
    merged = dict(presets[key])
    merged.update({k: v for k, v in (overrides or {}).items() if v not in (None, "")})
    profile: Dict[str, Any] = {
        "name": key,
        "_custom": True,
        "description": merged.get("note") or f"Custom preset {key}",
        "audio_only": bool(merged.get("audio_only", False)),
        "max_height": merged.get("max_height"),
        "max_fps": merged.get("max_fps"),
        "container": merged.get("container"),
        "codec": merged.get("codec"),
        "prefer_codec": merged.get("codec"),
        "pick": "smallest" if merged.get("pick") == "smallest" else "best",
        "audio_format": merged.get("audio_format"),
        "audio_quality": merged.get("audio_quality"),
    }
    profile["selector"] = _build_selector(profile)
    return profile


__all__ = [
    "CUSTOM_PRESET_KEYS",
    "PROFILES",
    "default_presets_path",
    "delete_preset",
    "get_profile",
    "load_presets",
    "profile_names",
    "resolve_profile",
    "save_preset",
    "select_format",
]
