"""MV Downloader: download music, video, audio and subtitles with yt-dlp."""

from __future__ import annotations

from ._branding import (
    AUTHOR,
    COPYRIGHT,
    GITHUB_URL,
    LICENSE_NAME,
    PACKAGE_NAME,
    verify_branding,
)
from .config import Config
from .downloader import MVDownloader
from .exceptions import (
    BrandingError,
    ConfigError,
    DownloadError,
    FFmpegNotFoundError,
    MVDError,
    UnsupportedFormatError,
    hint_for_error,
)
from .extras import fetch_lyrics, save_lyrics, transcribe_audio, write_transcript
from .metadata import detect_audio_format, write_metadata
from .models import DownloadResult, MediaType
from .notify import notify
from .plugins import PluginManager
from .progress import TerminalProgress, progress_line
from .queue import DownloadQueue, default_queue_path
from .subtitles import clean_srt, shift_srt, translate_srt, translate_srt_file
from .updater import check_for_update, ensure_ffmpeg, update_ytdlp
from .utils import (
    check_ffmpeg,
    find_ffmpeg,
    format_bytes,
    format_duration,
    is_supported_url,
    parse_time,
)

__version__ = "2.2.0"

# Stop the package when the author identity was edited out.
verify_branding(raise_on_error=True)

__all__ = [
    "AUTHOR",
    "COPYRIGHT",
    "Config",
    "DownloadError",
    "DownloadResult",
    "FFmpegNotFoundError",
    "GITHUB_URL",
    "LICENSE_NAME",
    "MVDError",
    "MVDownloader",
    "MediaType",
    "PACKAGE_NAME",
    "BrandingError",
    "ConfigError",
    "UnsupportedFormatError",
    "DownloadQueue",
    "PluginManager",
    "TerminalProgress",
    "check_for_update",
    "clean_srt",
    "default_queue_path",
    "ensure_ffmpeg",
    "fetch_lyrics",
    "hint_for_error",
    "notify",
    "progress_line",
    "save_lyrics",
    "shift_srt",
    "translate_srt",
    "translate_srt_file",
    "transcribe_audio",
    "update_ytdlp",
    "write_transcript",
    "check_ffmpeg",
    "detect_audio_format",
    "find_ffmpeg",
    "format_bytes",
    "format_duration",
    "is_supported_url",
    "parse_time",
    "verify_branding",
    "write_metadata",
    "__version__",
]
