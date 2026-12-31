"""Backwards-compatible functions from MV Downloader 1.x.

New code should use :class:`mv_downloader.MVDownloader` instead.
"""

from __future__ import annotations

import logging
from typing import Iterable, List, Optional

from .config import Config
from .downloader import MVDownloader
from .models import MediaType
from .utils import check_ffmpeg, find_ffmpeg

logger = logging.getLogger("mv_downloader")


def _dl(proxy: Optional[str], output_dir: str) -> MVDownloader:
    return MVDownloader(output_dir=output_dir, proxy=proxy)


def download_music(
    url: str,
    proxy: Optional[str] = None,
    output_format: str = "mp3",
    output_dir: str = ".",
    retries: int = 3,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy, retries=retries).music(
        url, fmt=output_format
    )
    return str(result.path) if result.ok and result.path else None


def download_video(
    url: str,
    proxy: Optional[str] = None,
    output_format: str = "mp4",
    output_dir: str = ".",
    quality: str = "best",
    retries: int = 3,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy, retries=retries).video(
        url, quality=quality, fmt=output_format
    )
    return str(result.path) if result.ok and result.path else None


def download_subtitles(
    url: str,
    proxy: Optional[str] = None,
    output_dir: str = ".",
    retries: int = 3,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy, retries=retries).subtitles(url)
    return str(result.path) if result.ok and result.path else None


def download_playlist(
    url: str,
    proxy: Optional[str] = None,
    output_format: str = "mp3",
    output_dir: str = ".",
    retries: int = 3,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy, retries=retries).playlist(
        url, fmt=output_format
    )
    return str(result.path) if result.ok and result.path else str(output_dir)


def download_parallel(
    urls: Iterable[str],
    proxy: Optional[str] = None,
    output_format: str = "mp3",
    output_dir: str = ".",
    retries: int = 3,
) -> List[str]:
    results = MVDownloader(output_dir, proxy=proxy, retries=retries).parallel(
        urls, MediaType.MUSIC, fmt=output_format
    )
    return [str(r.path) for r in results if r.ok and r.path]


def download_video_with_subs(
    url: str,
    proxy: Optional[str] = None,
    output_format: str = "mp4",
    output_dir: str = ".",
    quality: str = "best",
    retries: int = 3,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy, retries=retries).video(
        url, quality=quality, fmt=output_format, embed_subs=True
    )
    return str(result.path) if result.ok and result.path else None


def download_audio_from_video(
    url: str,
    proxy: Optional[str] = None,
    output_format: str = "mp3",
    output_dir: str = ".",
    retries: int = 3,
) -> Optional[str]:
    return download_music(url, proxy, output_format, output_dir, retries)


def download_video_custom_quality(
    url: str,
    proxy: Optional[str] = None,
    output_format: str = "mp4",
    output_dir: str = ".",
    quality: str = "best",
    retries: int = 3,
) -> Optional[str]:
    return download_video(url, proxy, output_format, output_dir, quality, retries)


def download_video_chunked(
    url: str,
    proxy: Optional[str] = None,
    output_format: str = "mp4",
    output_dir: str = ".",
    quality: str = "best",
    retries: int = 3,
) -> Optional[str]:
    return download_video(url, proxy, output_format, output_dir, quality, retries)


def download_with_speed_limit(
    url: str,
    proxy: Optional[str] = None,
    output_format: str = "mp3",
    output_dir: str = ".",
    speed_limit: str = "1M",
    retries: int = 3,
) -> Optional[str]:
    result = MVDownloader(
        output_dir, proxy=proxy, retries=retries, rate_limit=speed_limit
    ).music(url, fmt=output_format)
    return str(result.path) if result.ok and result.path else None


def download_video_advanced(
    url: str,
    proxy: Optional[str] = None,
    output_format: str = "mp4",
    output_dir: str = ".",
    quality: str = "best",
    codec: str = "h264",
    framerate: int = 30,
    retries: int = 3,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy, retries=retries).video(
        url, quality=quality, fmt=output_format, codec=codec, framerate=framerate
    )
    return str(result.path) if result.ok and result.path else None


def download_subtitles_multilang(
    url: str,
    proxy: Optional[str] = None,
    output_dir: str = ".",
    languages: Optional[Iterable[str]] = None,
    retries: int = 3,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy, retries=retries).subtitles(
        url, languages=list(languages or ["en"])
    )
    return str(result.path) if result.ok and result.path else None


def scheduled_download(
    url: str,
    proxy: Optional[str] = None,
    output_format: str = "mp4",
    output_dir: str = ".",
    quality: str = "best",
    scheduled_time: Optional[str] = None,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy).schedule(
        url, scheduled_time, MediaType.VIDEO, quality=quality, fmt=output_format
    )
    return str(result.path) if result.ok and result.path else None


def download_preview(
    url: str,
    proxy: Optional[str] = None,
    output_dir: str = ".",
    duration: int = 10,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy).preview(url, duration=duration)
    return str(result.path) if result.ok and result.path else None


def download_compressed_video(
    url: str,
    proxy: Optional[str] = None,
    output_format: str = "mp4",
    output_dir: str = ".",
    quality: str = "best",
    compression_level: int = 23,
    retries: int = 3,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy, retries=retries).compressed_video(
        url, quality=quality, crf=compression_level
    )
    return str(result.path) if result.ok and result.path else None


def download_clip(
    url: str,
    start: str = "0",
    end: Optional[str] = None,
    proxy: Optional[str] = None,
    output_dir: str = ".",
    quality: str = "best",
    output_format: str = "mp4",
    retries: int = 3,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy, retries=retries).clip(
        url, start=start, end=end, quality=quality, fmt=output_format
    )
    return str(result.path) if result.ok and result.path else None


def download_thumbnail(
    url: str,
    proxy: Optional[str] = None,
    output_dir: str = ".",
    retries: int = 3,
) -> Optional[str]:
    result = MVDownloader(output_dir, proxy=proxy, retries=retries).thumbnail(url)
    return str(result.path) if result.ok and result.path else None


def search_videos(
    query: str, limit: int = 10, proxy: Optional[str] = None
) -> List[dict]:
    return MVDownloader(proxy=proxy, quiet=True).search(query, limit=limit)


def list_formats(url: str, proxy: Optional[str] = None) -> List[dict]:
    return MVDownloader(proxy=proxy, quiet=True).formats(url)


def download_batch(
    urls: Optional[Iterable[str]] = None,
    proxy: Optional[str] = None,
    output_format: str = "mp3",
    output_dir: str = ".",
    quality: str = "best",
    retries: int = 3,
    urls_file: Optional[str] = None,
    media_type: str = "music",
    max_workers: int = 1,
) -> List[str]:
    kind = MediaType(media_type) if media_type != "music" else MediaType.MUSIC
    kwargs: dict = {"fmt": output_format}
    if kind == MediaType.VIDEO:
        kwargs["quality"] = quality
    results = MVDownloader(output_dir, proxy=proxy, retries=retries).batch(
        urls, urls_file=urls_file, media_type=kind, max_workers=max_workers, **kwargs
    )
    return [str(r.path) for r in results if r.ok and r.path]


def load_config(path: Optional[str] = None):
    """Load user settings from the config file."""
    return Config(path).as_dict()


def save_config(config: dict, path: Optional[str] = None) -> None:
    """Save user settings to the config file."""
    cfg = Config(path)
    cfg.update(config)


def install_requirements() -> None:
    """Check that ffmpeg is available. Kept for old scripts."""
    if not check_ffmpeg():
        logger.warning(
            "ffmpeg was not found. Install it from https://ffmpeg.org/download.html "
            "(binary: %s).",
            find_ffmpeg(),
        )
