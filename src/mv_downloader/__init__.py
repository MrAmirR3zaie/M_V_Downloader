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
)
from .metadata import detect_audio_format, write_metadata
from .models import DownloadResult, MediaType
from .utils import (
    check_ffmpeg,
    find_ffmpeg,
    format_bytes,
    format_duration,
    is_supported_url,
    parse_time,
)

__version__ = "2.1.0"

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
