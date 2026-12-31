"""Conversion presets and batch conversion built on ffmpeg."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Union

from .config import default_config_path
from .exceptions import MVDError
from . import ffmpeg_tools

PathLike = Union[str, Path]

# Built-in presets. ``args`` are ffmpeg output options placed before the target.
PRESETS: Dict[str, Dict[str, Any]] = {
    "mp3_128": {
        "description": "MP3 audio, 128 kbps",
        "ext": "mp3",
        "audio_only": True,
        "args": ["-vn", "-c:a", "libmp3lame", "-b:a", "128k"],
    },
    "mp3_320": {
        "description": "MP3 audio, 320 kbps",
        "ext": "mp3",
        "audio_only": True,
        "args": ["-vn", "-c:a", "libmp3lame", "-b:a", "320k"],
    },
    "aac": {
        "description": "AAC audio in M4A, 192 kbps",
        "ext": "m4a",
        "audio_only": True,
        "args": ["-vn", "-c:a", "aac", "-b:a", "192k"],
    },
    "wav": {
        "description": "WAV audio, 16-bit PCM",
        "ext": "wav",
        "audio_only": True,
        "args": ["-vn", "-c:a", "pcm_s16le"],
    },
    "flac": {
        "description": "FLAC lossless audio",
        "ext": "flac",
        "audio_only": True,
        "args": ["-vn", "-c:a", "flac"],
    },
    "mp4_h264": {
        "description": "MP4 video with H.264 and AAC",
        "ext": "mp4",
        "audio_only": False,
        "args": [
            "-c:v", "libx264", "-crf", "23", "-preset", "medium",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        ],
    },
    "mp4_h265": {
        "description": "MP4 video with H.265 (HEVC) and AAC",
        "ext": "mp4",
        "audio_only": False,
        "args": [
            "-c:v", "libx265", "-crf", "28", "-preset", "medium", "-tag:v", "hvc1",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        ],
    },
    "webm": {
        "description": "WebM video with VP9 and Opus",
        "ext": "webm",
        "audio_only": False,
        "args": [
            "-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0",
            "-c:a", "libopus", "-b:a", "128k",
        ],
    },
    "audio_extract": {
        "description": "Copy the audio stream without re-encoding (MKA)",
        "ext": "mka",
        "audio_only": True,
        "args": ["-vn", "-c:a", "copy"],
    },
    # ---- Platform presets (Phase 2) -------------------------------------
    "youtube_1080": {
        "description": "YouTube 1080p: MP4 H.264 + AAC",
        "ext": "mp4",
        "audio_only": False,
        "args": [
            "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2",
            "-c:v", "libx264", "-crf", "22", "-preset", "medium",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        ],
    },
    "youtube_720": {
        "description": "YouTube 720p: MP4 H.264 + AAC",
        "ext": "mp4",
        "audio_only": False,
        "args": [
            "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2",
            "-c:v", "libx264", "-crf", "23", "-preset", "medium",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
        ],
    },
    "instagram_vertical": {
        "description": "Instagram vertical 9:16 (1080x1920)",
        "ext": "mp4",
        "audio_only": False,
        "args": [
            "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2",
            "-c:v", "libx264", "-crf", "23", "-preset", "medium",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        ],
    },
    "instagram_square": {
        "description": "Instagram square 1:1 (1080x1080)",
        "ext": "mp4",
        "audio_only": False,
        "args": [
            "-vf", "scale=1080:1080:force_original_aspect_ratio=decrease,pad=1080:1080:(ow-iw)/2:(oh-ih)/2",
            "-c:v", "libx264", "-crf", "23", "-preset", "medium",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        ],
    },
    "instagram_reels": {
        "description": "Instagram Reels: vertical 720x1280, small file",
        "ext": "mp4",
        "audio_only": False,
        "args": [
            "-vf", "scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2",
            "-c:v", "libx264", "-crf", "26", "-preset", "medium",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
        ],
    },
    "telegram_mp4": {
        "description": "Telegram compatible MP4, 720p",
        "ext": "mp4",
        "audio_only": False,
        "args": [
            "-vf", "scale=1280:720:force_original_aspect_ratio=decrease",
            "-c:v", "libx264", "-crf", "24", "-preset", "medium", "-profile:v", "main",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        ],
    },
    "telegram_small": {
        "description": "Telegram small file, 480p",
        "ext": "mp4",
        "audio_only": False,
        "args": [
            "-vf", "scale=854:480:force_original_aspect_ratio=decrease",
            "-c:v", "libx264", "-crf", "30", "-preset", "fast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
        ],
    },
    "telegram_voice": {
        "description": "Telegram voice: OGG Opus, 32 kbps",
        "ext": "ogg",
        "audio_only": True,
        "args": ["-vn", "-c:a", "libopus", "-b:a", "32k"],
    },
}


def default_presets_path() -> Path:
    return default_config_path().parent / "conversion_presets.json"


def load_custom_presets(path: Optional[PathLike] = None) -> Dict[str, Dict[str, Any]]:
    file_path = Path(path).expanduser() if path else default_presets_path()
    if not file_path.is_file():
        return {}
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MVDError(f"Cannot read conversion presets {file_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise MVDError(f"Conversion presets file {file_path} must contain an object.")
    return {str(name): dict(value) for name, value in data.items() if isinstance(value, dict)}


def list_presets(path: Optional[PathLike] = None) -> Dict[str, Dict[str, Any]]:
    """Return built-in and custom presets."""
    merged: Dict[str, Dict[str, Any]] = {name: dict(value) for name, value in PRESETS.items()}
    for name, value in load_custom_presets(path).items():
        if name in merged:
            continue
        merged[name] = value
    return merged


def save_preset(
    name: str,
    ext: str,
    args: Iterable[str],
    *,
    description: str = "",
    audio_only: bool = False,
    path: Optional[PathLike] = None,
) -> Dict[str, Any]:
    """Save a custom conversion preset."""
    clean = str(name or "").strip().lower().replace(" ", "_")
    if not clean or not all(ch.isalnum() or ch in "_-" for ch in clean):
        raise ValueError("Preset name must use letters, numbers, '_' or '-'.")
    extension = str(ext or "").strip().lower().lstrip(".")
    if not extension or not extension.isalnum():
        raise ValueError("Preset extension must be letters or numbers, e.g. mp3.")
    argv = [str(item) for item in args]
    if not argv:
        raise ValueError("Preset needs at least one ffmpeg argument.")
    entry = {
        "description": description or f"Custom preset {clean}",
        "ext": extension,
        "audio_only": bool(audio_only),
        "args": argv,
        "custom": True,
    }
    file_path = Path(path).expanduser() if path else default_presets_path()
    custom = load_custom_presets(file_path)
    custom[clean] = entry
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(json.dumps(custom, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"name": clean, **entry}


def delete_preset(name: str, path: Optional[PathLike] = None) -> bool:
    key = str(name or "").strip().lower()
    if key in PRESETS:
        return False
    file_path = Path(path).expanduser() if path else default_presets_path()
    custom = load_custom_presets(file_path)
    if key not in custom:
        return False
    custom.pop(key)
    file_path.write_text(json.dumps(custom, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


def get_preset(name: str, path: Optional[PathLike] = None) -> Dict[str, Any]:
    key = str(name or "").strip().lower()
    presets = list_presets(path)
    if key not in presets:
        raise MVDError(f"Unknown conversion preset {name!r}. Use one of {', '.join(sorted(presets))}.")
    return dict(presets[key])


def apply_preset(
    src: PathLike,
    preset: Union[str, Mapping[str, Any]],
    dst: Optional[PathLike] = None,
    *,
    ffmpeg_location: Optional[str] = None,
    overwrite: bool = True,
    path: Optional[PathLike] = None,
) -> Path:
    """Convert one file with a preset and return the output path."""
    definition = get_preset(preset, path) if isinstance(preset, str) else dict(preset)
    source = Path(src).expanduser()
    if not source.is_file():
        raise MVDError(f"File not found: {source}")
    ext = str(definition.get("ext") or "").lstrip(".")
    target = Path(dst).expanduser() if dst else source.with_name(f"{source.stem}.{ext}")
    if target.resolve() == source.resolve():
        target = source.with_name(f"{source.stem}_converted.{ext}")
    target.parent.mkdir(parents=True, exist_ok=True)
    args: List[object] = ["-i", source]
    if overwrite:
        args.append("-y")
    args.extend(definition.get("args") or [])
    args.append(target)
    ffmpeg_tools.run_ffmpeg(args, ffmpeg_location)
    return target


def batch_convert(
    files: Iterable[PathLike],
    preset: Union[str, Mapping[str, Any]],
    *,
    output_dir: Optional[PathLike] = None,
    max_workers: int = 1,
    ffmpeg_location: Optional[str] = None,
    progress: Optional[Callable[[int, int, Dict[str, Any]], None]] = None,
    cancel: Optional[threading.Event] = None,
    path: Optional[PathLike] = None,
) -> List[Dict[str, Any]]:
    """Convert many files. One failure never stops the batch."""
    sources = [Path(item).expanduser() for item in files]
    definition = get_preset(preset, path) if isinstance(preset, str) else dict(preset)
    out_dir = Path(output_dir).expanduser() if output_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
    total = len(sources)
    results: List[Dict[str, Any]] = [{} for _ in sources]
    finished = 0
    lock = threading.Lock()

    def convert(index: int, source: Path) -> Dict[str, Any]:
        if cancel is not None and cancel.is_set():
            return {"src": str(source), "dst": None, "ok": False, "error": "cancelled"}
        target = None
        if out_dir:
            target = out_dir / f"{source.stem}.{definition.get('ext')}"
        try:
            output = apply_preset(
                source,
                definition,
                target,
                ffmpeg_location=ffmpeg_location,
                path=path,
            )
            return {"src": str(source), "dst": str(output), "ok": True, "error": None}
        except Exception as exc:
            return {"src": str(source), "dst": str(target) if target else None, "ok": False, "error": str(exc)}

    if max_workers and int(max_workers) > 1:
        with ThreadPoolExecutor(max_workers=int(max_workers)) as pool:
            futures = {pool.submit(convert, index, source): index for index, source in enumerate(sources)}
            for future in as_completed(futures):
                index = futures[future]
                try:
                    results[index] = future.result()
                except Exception as exc:  # pragma: no cover - convert catches errors
                    results[index] = {"src": str(sources[index]), "dst": None, "ok": False, "error": str(exc)}
                with lock:
                    finished += 1
                    if progress:
                        try:
                            progress(finished, total, results[index])
                        except Exception:
                            pass
    else:
        for index, source in enumerate(sources):
            results[index] = convert(index, source)
            finished += 1
            if progress:
                try:
                    progress(finished, total, results[index])
                except Exception:
                    pass
    return results


__all__ = [
    "PRESETS",
    "apply_preset",
    "batch_convert",
    "default_presets_path",
    "delete_preset",
    "get_preset",
    "list_presets",
    "load_custom_presets",
    "save_preset",
]
