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
from .chunks import download_in_chunks
from .completion import completion_script
from .extras import fetch_lyrics, save_lyrics, transcribe_audio, write_transcript
from .health import collect_issue_body, health_check, report_issue_url
from .metadata import detect_audio_format, write_metadata
from .models import DownloadResult, MediaType
from .notify import notify
from .output import MultiTerminalProgress, colorize, render_table
from .plugins import PluginManager
from .progress import TerminalProgress, progress_line
from .queue import DownloadQueue, default_queue_path
from .subtitles import (
    TranslationMemory,
    clean_srt,
    detect_language,
    search_subtitles,
    shift_srt,
    translate_srt,
    translate_srt_file,
    translate_text,
)
from .suggest import suggest_title_description
from .summarize import build_chapters, summarize_text
from .updater import check_for_update, ensure_ffmpeg, update_ytdlp
from .utils import (
    check_ffmpeg,
    find_ffmpeg,
    format_bytes,
    format_duration,
    is_supported_url,
    parse_time,
)
from .vault import CookieVault, default_vault_path

__version__ = "2.3.0"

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
    "CookieVault",
    "DownloadQueue",
    "MultiTerminalProgress",
    "PluginManager",
    "TerminalProgress",
    "TranslationMemory",
    "build_chapters",
    "check_for_update",
    "collect_issue_body",
    "colorize",
    "completion_script",
    "default_vault_path",
    "detect_language",
    "download_in_chunks",
    "health_check",
    "render_table",
    "report_issue_url",
    "search_subtitles",
    "suggest_title_description",
    "summarize_text",
    "translate_text",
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
