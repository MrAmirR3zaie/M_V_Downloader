"""Exceptions raised by MediaVault."""

from __future__ import annotations

from typing import Optional


class MVDError(Exception):
    """Base class for all MediaVault errors."""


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


class CryptoUnavailableError(MVDError):
    """Encryption support is missing (install the 'crypto' extra)."""


class CloudError(MVDError):
    """A cloud backup provider returned an error."""


class CloudUnavailableError(CloudError):
    """A cloud provider needs an optional package that is not installed."""


_ERROR_HINTS = (
    (("invalid url",), "The URL must start with http:// or https:// and have a host name."),
    (("ffmpeg was not found", "ffmpeg was not found"), "Install ffmpeg or run: mediavault update --ffmpeg"),
    (("unsupported url",), "Update yt-dlp (mediavault update) or check that the site is supported."),
    (("sign in", "login required", "private video", "members-only"), "Use --cookies-from-browser chrome (or firefox) to send your cookies."),
    (("confirm your age", "age-restricted", "age restricted", "this video is age"), "Sign in with cookies from your browser to see age-restricted media."),
    (("not available in your country", "geo restricted", "geo-restricted", "blocked in your country", "blocked it in your country"), "Try a proxy with --proxy."),
    (("http error 403", "http error 429", "too many requests"), "Slow down with --rate-limit or wait and retry."),
    (("video unavailable", "this video is unavailable", "removed"), "The video was deleted or made private."),
    (("no space left", "disk full"), "Free disk space and try again."),
    (("permission denied",), "Choose a folder that you can write to with -o."),
    (("timed out", "timeout", "connection reset"), "Check your network or use --proxy and a larger --socket-timeout."),
    (("cancelled",), "The download was cancelled. Run it again to continue."),
    (("cryptography",), "Install encryption support: pip install 'mediavault[crypto]'"),
    (("wrong password", "encrypted file"), "Check the password. The file may be damaged or changed."),
    (("boto3",), "Install cloud support: pip install 'mediavault[cloud]'"),
    (("pystray",), "Install tray support: pip install 'mediavault[tray]'"),
    (("webdav",), "Check the WebDAV URL, user name and password."),
)


def hint_for_error(message: Optional[str]) -> Optional[str]:
    """Return a short fix hint for a common error message, or None."""
    if not message:
        return None
    text = str(message).lower()
    for needles, hint in _ERROR_HINTS:
        if any(needle in text for needle in needles):
            return hint
    return None
