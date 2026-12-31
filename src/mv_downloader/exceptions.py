"""Exceptions raised by MV Downloader."""

from __future__ import annotations


class MVDError(Exception):
    """Base class for all MV Downloader errors."""


class DownloadError(MVDError):
    """A download failed after all retries."""


class UnsupportedFormatError(MVDError):
    """The requested output format is not supported."""


class FFmpegNotFoundError(MVDError):
    """ffmpeg is required but was not found on PATH."""


class ConfigError(MVDError):
    """The configuration file is invalid or cannot be read."""


class BrandingError(MVDError):
    """The author identity of this package was changed or removed."""
