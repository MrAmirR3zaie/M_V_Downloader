"""Write tags and cover art into downloaded media files."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

logger = logging.getLogger("mv_downloader")

AUDIO_FORMATS = ("mp3", "m4a", "aac", "wav", "flac", "ogg", "opus", "wma", "mp4", "mkv", "webm")

_SUFFIX_MAP = {
    ".mp3": "mp3",
    ".m4a": "m4a",
    ".mp4": "mp4",
    ".m4b": "m4a",
    ".aac": "aac",
    ".wav": "wav",
    ".flac": "flac",
    ".ogg": "ogg",
    ".oga": "ogg",
    ".opus": "opus",
    ".mkv": "mkv",
    ".webm": "webm",
}


def detect_audio_format(file_path: Path) -> Optional[str]:
    """Guess the container format of *file_path* from its extension."""
    return _SUFFIX_MAP.get(Path(file_path).suffix.lower())


def write_metadata(
    file_path: Path,
    metadata: Mapping[str, Any],
    cover: Optional[Path] = None,
) -> bool:
    """Write title/artist/album tags into *file_path*.

    Returns True on success. Tag errors are logged and do not stop downloads.
    """
    path = Path(file_path)
    if not path.is_file():
        logger.debug("Metadata skipped, file not found: %s", path)
        return False

    fmt = detect_audio_format(path)
    title = metadata.get("title") or "Unknown Title"
    artist = metadata.get("artist") or metadata.get("uploader") or "Unknown Artist"
    album = metadata.get("album") or metadata.get("playlist_title") or "Unknown Album"
    date = metadata.get("release_year") or metadata.get("upload_date")

    try:
        if fmt == "mp3":
            return _write_mp3(path, title, artist, album, cover)
        if fmt in ("m4a", "mp4", "mkv"):
            return _write_mp4(path, title, artist, album, date, cover)
        if fmt == "flac":
            return _write_flac(path, title, artist, album, date, cover)
        if fmt in ("ogg", "opus"):
            return _write_ogg(path, title, artist, album, date)
    except Exception as exc:  # mutagen raises several format-specific errors
        logger.warning("Could not write metadata to %s: %s", path, exc)
        return False

    logger.debug("Metadata not supported for format %s", fmt)
    return False


def _read_cover(cover: Optional[Path]) -> Optional[bytes]:
    if not cover:
        return None
    try:
        return Path(cover).read_bytes()
    except OSError:
        return None


def _write_mp3(
    path: Path, title: str, artist: str, album: str, cover: Optional[Path]
) -> bool:
    from mutagen.easyid3 import EasyID3
    from mutagen.id3 import APIC, ID3
    from mutagen.mp3 import MP3

    try:
        audio = EasyID3(str(path))
    except Exception:
        MP3(str(path), ID3=None).add_tags()
        audio = EasyID3(str(path))

    audio["title"] = title
    audio["artist"] = artist
    audio["album"] = album
    audio.save()

    cover_data = _read_cover(cover)
    if cover_data:
        id3 = ID3(str(path))
        mime = "image/png" if cover and cover.suffix.lower() == ".png" else "image/jpeg"
        id3.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=cover_data))
        id3.save(v2_version=3)
    return True


def _write_mp4(
    path: Path,
    title: str,
    artist: str,
    album: str,
    date: Optional[str],
    cover: Optional[Path],
) -> bool:
    from mutagen.mp4 import MP4, MP4Cover

    try:
        audio = MP4(str(path))
    except Exception:
        return False

    if audio.tags is None:
        audio.add_tags()
    audio.tags["\xa9nam"] = [title]
    audio.tags["\xa9ART"] = [artist]
    audio.tags["\xa9alb"] = [album]
    if date:
        audio.tags["\xa9day"] = [str(date)]

    cover_data = _read_cover(cover)
    if cover_data:
        fmt = (
            MP4Cover.FORMAT_PNG
            if cover and cover.suffix.lower() == ".png"
            else MP4Cover.FORMAT_JPEG
        )
        audio.tags["covr"] = [MP4Cover(cover_data, imageformat=fmt)]
    audio.save()
    return True


def _write_flac(
    path: Path,
    title: str,
    artist: str,
    album: str,
    date: Optional[str],
    cover: Optional[Path],
) -> bool:
    from mutagen.flac import FLAC, Picture

    audio = FLAC(str(path))
    audio["title"] = title
    audio["artist"] = artist
    audio["album"] = album
    if date:
        audio["date"] = str(date)

    cover_data = _read_cover(cover)
    if cover_data:
        pic = Picture()
        pic.data = cover_data
        pic.type = 3
        pic.mime = "image/png" if cover and cover.suffix.lower() == ".png" else "image/jpeg"
        audio.clear_pictures()
        audio.add_picture(pic)
    audio.save()
    return True


def _write_ogg(
    path: Path, title: str, artist: str, album: str, date: Optional[str]
) -> bool:
    from mutagen import File as MutagenFile

    audio = MutagenFile(str(path), easy=True)
    if audio is None:
        return False
    if audio.tags is None:
        audio.add_tags()
    audio["title"] = title
    audio["artist"] = artist
    audio["album"] = album
    if date:
        audio["date"] = str(date)
    audio.save()
    return True
