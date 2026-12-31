"""Core downloader class for MV Downloader."""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Mapping,
    Optional,
    Sequence,
    Union,
)

from .config import Config
from .exceptions import DownloadError, FFmpegNotFoundError, UnsupportedFormatError
from .metadata import AUDIO_FORMATS, write_metadata
from .models import DownloadResult, MediaType
from .utils import (
    check_ffmpeg,
    ensure_dir,
    is_supported_url,
    parse_languages,
    parse_time,
    read_urls_file,
    video_format_selector,
)

logger = logging.getLogger("mv_downloader")

ProgressCallback = Callable[[Dict[str, Any]], None]

AUDIO_ONLY_FORMATS = {"mp3", "m4a", "aac", "wav", "flac", "ogg", "opus"}
VIDEO_FORMATS = {"mp4", "mkv", "webm"}
SUBTITLE_FORMATS = {"srt", "vtt", "ass", "lrc"}
IMAGE_FORMATS = {"jpg", "jpeg", "png", "webp"}
SCHEDULE_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
DEFAULT_SPONSORBLOCK = ("sponsor", "selfpromo", "interaction", "intro", "outro")
DEFAULT_FILENAME_TEMPLATE = "%(title)s.%(ext)s"


class MVDownloader:
    """Download media with yt-dlp.

    Example:
        >>> dl = MVDownloader(output_dir="downloads", proxy=None)
        >>> result = dl.music("https://www.youtube.com/watch?v=...")
        >>> result.path
    """

    def __init__(
        self,
        output_dir: Union[str, Path] = ".",
        proxy: Optional[str] = None,
        retries: int = 3,
        quiet: bool = False,
        cookies_from_browser: Optional[str] = None,
        cookiefile: Optional[Union[str, Path]] = None,
        rate_limit: Optional[str] = None,
        concurrent_fragments: Optional[int] = None,
        progress_hook: Optional[ProgressCallback] = None,
        ffmpeg_location: Optional[str] = None,
        headers: Optional[Mapping[str, str]] = None,
        user_agent: Optional[str] = None,
        download_archive: Optional[Union[str, Path]] = None,
        history_file: Optional[Union[str, Path]] = None,
        no_overwrites: bool = False,
        restrict_filenames: bool = False,
        socket_timeout: Optional[float] = None,
        filename_template: Optional[str] = None,
    ):
        if retries < 1:
            raise ValueError("retries must be at least 1")
        self.output_dir = Path(output_dir)
        self.proxy = proxy
        self.retries = retries
        self.quiet = quiet
        self.cookies_from_browser = cookies_from_browser
        self.cookiefile = str(cookiefile) if cookiefile else None
        self.rate_limit = rate_limit
        self.concurrent_fragments = concurrent_fragments
        self.progress_hook = progress_hook
        self.ffmpeg_location = ffmpeg_location
        self.headers = dict(headers or {})
        self.user_agent = user_agent
        self.download_archive = str(download_archive) if download_archive else None
        self.history_file = str(history_file) if history_file else None
        self.no_overwrites = no_overwrites
        self.restrict_filenames = restrict_filenames
        self.socket_timeout = socket_timeout
        self.filename_template = filename_template
        self._cancel = threading.Event()

    # ------------------------------------------------------------------ helpers
    @classmethod
    def from_config(cls, config: Union[Config, Mapping[str, Any]], **overrides: Any) -> "MVDownloader":
        """Build a downloader from a :class:`~mv_downloader.Config` object or dict."""
        cfg: Dict[str, Any] = config.as_dict() if isinstance(config, Config) else dict(config)
        params: Dict[str, Any] = {
            "output_dir": cfg.get("output_dir", "."),
            "proxy": cfg.get("proxy"),
            "retries": cfg.get("retries", 3),
            "rate_limit": cfg.get("rate_limit"),
            "download_archive": cfg.get("download_archive"),
            "history_file": cfg.get("history_file"),
            "no_overwrites": bool(cfg.get("no_overwrites", False)),
            "restrict_filenames": bool(cfg.get("restrict_filenames", False)),
            "filename_template": cfg.get("filename_template"),
        }
        if cfg.get("socket_timeout"):
            params["socket_timeout"] = cfg.get("socket_timeout")
        params.update(overrides)
        return cls(**params)

    def _template(self, outtmpl: Optional[str]) -> str:
        return outtmpl or self.filename_template or DEFAULT_FILENAME_TEMPLATE

    def _base_opts(self, output_dir: Optional[Union[str, Path]], outtmpl_name: str) -> Dict[str, Any]:
        directory = ensure_dir(output_dir if output_dir is not None else self.output_dir)
        opts: Dict[str, Any] = {
            "outtmpl": {"default": str(directory / outtmpl_name)},
            "quiet": self.quiet,
            "no_warnings": self.quiet,
            "noprogress": self.quiet,
            "noplaylist": False,
            "retries": self.retries,
            "fragment_retries": self.retries,
            "socket_timeout": self.socket_timeout or 30,
            "ignoreerrors": False,
        }
        if self.proxy:
            opts["proxy"] = self.proxy
        if self.cookies_from_browser:
            opts["cookiesfrombrowser"] = (self.cookies_from_browser,)
        if self.cookiefile:
            opts["cookiefile"] = self.cookiefile
        if self.rate_limit:
            opts["ratelimit"] = self.rate_limit
        if self.concurrent_fragments:
            opts["concurrent_fragment_downloads"] = self.concurrent_fragments
        if self.ffmpeg_location:
            opts["ffmpeg_location"] = self.ffmpeg_location
        if self.headers or self.user_agent:
            headers = dict(self.headers)
            if self.user_agent:
                headers.setdefault("User-Agent", self.user_agent)
            opts["http_headers"] = headers
        if self.download_archive:
            opts["download_archive"] = self.download_archive
        if self.no_overwrites:
            opts["overwrites"] = False
        if self.restrict_filenames:
            opts["restrictfilenames"] = True

        def hook(status: Dict[str, Any]) -> None:
            if self._cancel.is_set():
                raise DownloadError("Download cancelled")
            if self.progress_hook:
                try:
                    self.progress_hook(status)
                except Exception:  # user callback must not break downloads
                    logger.debug("progress_hook failed", exc_info=True)

        opts["progress_hooks"] = [hook]
        return opts

    def _require_ffmpeg(self) -> None:
        if self.ffmpeg_location:
            return
        if not check_ffmpeg():
            raise FFmpegNotFoundError(
                "ffmpeg was not found. Install ffmpeg or pass ffmpeg_location."
            )

    @staticmethod
    def _validate_url(url: str) -> None:
        if not is_supported_url(url):
            raise ValueError(f"Invalid URL: {url!r}")

    def _extract(self, url: str, opts: Dict[str, Any]) -> Dict[str, Any]:
        import yt_dlp

        last_error: Optional[Exception] = None
        for attempt in range(1, self.retries + 1):
            if self._cancel.is_set():
                raise DownloadError("Download cancelled")
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                    if info is None:
                        raise DownloadError("yt-dlp returned no information")
                    return ydl.sanitize_info(info)
            except yt_dlp.utils.DownloadError as exc:
                last_error = exc
                if attempt < self.retries:
                    logger.warning("Attempt %s/%s failed: %s", attempt, self.retries, exc)
                    time.sleep(min(2 ** (attempt - 1), 8))
                else:
                    logger.error("Download failed: %s", exc)
        raise DownloadError(str(last_error) if last_error else "Download failed")

    @staticmethod
    def _resolve_path(info: Dict[str, Any], fallback: Optional[str] = None) -> Optional[Path]:
        candidates: List[Path] = []
        downloads = info.get("requested_downloads") or []
        for entry in downloads:
            if isinstance(entry, dict):
                for key in ("filepath", "_filename"):
                    value = entry.get(key)
                    if value:
                        candidates.append(Path(value))
        for key in ("filepath", "_filename"):
            if info.get(key):
                candidates.append(Path(info[key]))
        if fallback:
            candidates.append(Path(fallback))

        for candidate in candidates:
            if candidate.is_file():
                return candidate.resolve()

        for candidate in candidates:
            stem = candidate.with_suffix("")
            matches = sorted(
                (p for p in stem.parent.glob(f"{glob_escape(stem.name)}.*") if p.is_file()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if matches:
                return matches[0].resolve()
        return None

    def _append_history(self, result: DownloadResult) -> None:
        if not self.history_file:
            return
        entry = result.as_dict()
        entry["timestamp"] = datetime.now().isoformat(timespec="seconds")
        try:
            history_path = Path(self.history_file).expanduser()
            history_path.parent.mkdir(parents=True, exist_ok=True)
            with history_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as exc:
            logger.debug("Could not write history: %s", exc)

    def history(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Return saved download history (newest first)."""
        if not self.history_file:
            return []
        path = Path(self.history_file).expanduser()
        if not path.is_file():
            return []
        entries: List[Dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                entries.append(item)
        entries.reverse()
        if limit is not None and limit >= 0:
            return entries[:limit]
        return entries

    def _download_media(
        self,
        url: str,
        media_type: MediaType,
        opts_factory: Callable[[Optional[Union[str, Path]]], Dict[str, Any]],
        output_dir: Optional[Union[str, Path]] = None,
        metadata: bool = False,
    ) -> DownloadResult:
        try:
            self._validate_url(url)
            opts = opts_factory(output_dir)
            info = self._extract(url, opts)
        except Exception as exc:
            result = DownloadResult(url=url, ok=False, error=str(exc), media_type=media_type)
            self._append_history(result)
            return result

        path = self._resolve_path(info)
        title = info.get("title")
        if metadata and path is not None:
            cover = None
            thumb_path = info.get("thumbnail")
            if thumb_path and Path(str(thumb_path)).is_file():
                cover = Path(str(thumb_path))
            write_metadata(path, info, cover=cover)

        if path is None:
            result = DownloadResult(
                url=url,
                ok=False,
                title=title,
                error="Download finished but the output file was not found.",
                media_type=media_type,
                info=info,
            )
            self._append_history(result)
            return result
        result = DownloadResult(
            url=url, ok=True, path=path, title=title, media_type=media_type, info=info
        )
        self._append_history(result)
        return result

    def _audio_opts_factory(
        self,
        fmt: str,
        quality: str,
        *,
        outtmpl: str = DEFAULT_FILENAME_TEMPLATE,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Callable[[Optional[Union[str, Path]]], Dict[str, Any]]:
        fmt = fmt.lower().lstrip(".")

        def factory(output_dir: Optional[Union[str, Path]]) -> Dict[str, Any]:
            opts = self._base_opts(output_dir, outtmpl)
            if fmt in AUDIO_ONLY_FORMATS:
                self._require_ffmpeg()
                opts["format"] = "bestaudio/best"
                opts["postprocessors"] = [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": fmt,
                        "preferredquality": quality,
                    }
                ]
            else:
                opts["format"] = "bestaudio/best"
            if extra:
                opts.update(extra)
            return opts

        return factory

    def _video_opts_factory(
        self,
        quality: Union[str, int],
        fmt: Optional[str] = None,
        *,
        codec: Optional[str] = None,
        framerate: Optional[Union[str, int]] = None,
        embed_subs: bool = False,
        subtitle_languages: Sequence[str] = ("en",),
        embed_thumbnail: bool = False,
        write_thumbnail: bool = False,
        write_info_json: bool = False,
        sponsorblock: Optional[Union[bool, str, Sequence[str]]] = None,
        outtmpl: str = DEFAULT_FILENAME_TEMPLATE,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Callable[[Optional[Union[str, Path]]], Dict[str, Any]]:
        selector = video_format_selector(quality, codec, framerate)

        def factory(output_dir: Optional[Union[str, Path]]) -> Dict[str, Any]:
            opts = self._base_opts(output_dir, outtmpl)
            opts["format"] = selector
            if fmt:
                fmt_lower = fmt.lower().lstrip(".")
                if fmt_lower not in VIDEO_FORMATS:
                    raise UnsupportedFormatError(
                        f"Unsupported video format {fmt!r}. Use one of {sorted(VIDEO_FORMATS)}."
                    )
                self._require_ffmpeg()
                opts["merge_output_format"] = fmt_lower
                opts["postprocessors"] = [
                    {"key": "FFmpegVideoRemuxer", "preferedformat": fmt_lower}
                ]
            if write_thumbnail or embed_thumbnail:
                opts["writethumbnail"] = True
            if embed_thumbnail:
                self._require_ffmpeg()
                opts["postprocessors"] = opts.get("postprocessors", []) + [
                    {"key": "EmbedThumbnail", "already_have_thumbnail": False}
                ]
            if embed_subs:
                self._require_ffmpeg()
                opts.update(
                    {
                        "writesubtitles": True,
                        "writeautomaticsub": True,
                        "subtitleslangs": parse_languages(subtitle_languages) or ["en"],
                        "subtitlesformat": "srt/vtt/best",
                        "postprocessors": opts.get("postprocessors", [])
                        + [{"key": "FFmpegEmbedSubtitle"}],
                    }
                )
            if write_info_json:
                opts["writeinfojson"] = True
            if sponsorblock:
                if sponsorblock is True or str(sponsorblock).lower() == "default":
                    categories = list(DEFAULT_SPONSORBLOCK)
                else:
                    categories = parse_languages(sponsorblock) or list(DEFAULT_SPONSORBLOCK)
                opts["postprocessors"] = opts.get("postprocessors", []) + [
                    {"key": "SponsorBlock", "categories": categories, "when": "after_filter"},
                    {"key": "ModifyChapters", "remove_sponsor_segments": categories},
                ]
            if extra:
                opts.update(extra)
            return opts

        return factory

    @staticmethod
    def _find_recent_files(
        directory: Path, suffixes: Iterable[str], since: float, limit: int = 1
    ) -> List[Path]:
        allowed = {s if s.startswith(".") else f".{s}".lower() for s in suffixes}
        files = []
        try:
            for entry in directory.iterdir():
                if not entry.is_file() or entry.suffix.lower() not in allowed:
                    continue
                try:
                    if entry.stat().st_mtime >= since:
                        files.append(entry)
                except OSError:
                    continue
        except OSError:
            return []
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return files[:limit]

    # ------------------------------------------------------------- public API
    def download(
        self,
        url: str,
        media_type: MediaType = MediaType.VIDEO,
        **kwargs: Any,
    ) -> DownloadResult:
        """Download *url* as *media_type*.

        Extra keyword arguments are passed to the matching method.
        """
        media_type = MediaType(media_type)
        dispatch = {
            MediaType.MUSIC: self.music,
            MediaType.VIDEO: self.video,
            MediaType.AUDIO: self.audio,
            MediaType.SUBTITLES: self.subtitles,
            MediaType.PLAYLIST: self.playlist,
            MediaType.PREVIEW: self.preview,
            MediaType.CLIP: self.clip,
            MediaType.CHAPTERS: self.chapters,
            MediaType.THUMBNAIL: self.thumbnail,
        }
        return dispatch[media_type](url, **kwargs)

    def music(
        self,
        url: str,
        fmt: str = "mp3",
        quality: str = "320",
        output_dir: Optional[Union[str, Path]] = None,
        metadata: bool = True,
        outtmpl: Optional[str] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Download the audio track of *url* and convert it to *fmt*."""
        fmt_norm = fmt.lower().lstrip(".")
        if fmt_norm not in AUDIO_FORMATS:
            return DownloadResult(
                url=url,
                ok=False,
                error=f"Unsupported audio format {fmt!r}. Use one of {sorted(AUDIO_FORMATS)}.",
                media_type=MediaType.MUSIC,
            )
        factory = self._audio_opts_factory(
            fmt_norm, str(quality), outtmpl=self._template(outtmpl), extra=extra
        )
        return self._download_media(
            url, MediaType.MUSIC, factory, output_dir=output_dir, metadata=metadata
        )

    def audio(
        self,
        url: str,
        fmt: str = "mp3",
        quality: str = "320",
        output_dir: Optional[Union[str, Path]] = None,
        metadata: bool = True,
        outtmpl: Optional[str] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Alias of :meth:`music` that extracts audio from a video URL."""
        return self.music(
            url,
            fmt=fmt,
            quality=quality,
            output_dir=output_dir,
            metadata=metadata,
            outtmpl=outtmpl,
            **extra,
        )

    def video(
        self,
        url: str,
        quality: Union[str, int] = "best",
        fmt: Optional[str] = "mp4",
        output_dir: Optional[Union[str, Path]] = None,
        codec: Optional[str] = None,
        framerate: Optional[Union[str, int]] = None,
        embed_subs: bool = False,
        subtitle_languages: Sequence[str] = ("en",),
        metadata: bool = False,
        outtmpl: Optional[str] = None,
        embed_thumbnail: bool = False,
        write_thumbnail: bool = False,
        write_info_json: bool = False,
        sponsorblock: Optional[Union[bool, str, Sequence[str]]] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Download a video in the requested quality."""
        if fmt and fmt.lower().lstrip(".") not in VIDEO_FORMATS:
            return DownloadResult(
                url=url,
                ok=False,
                error=f"Unsupported video format {fmt!r}. Use one of {sorted(VIDEO_FORMATS)}.",
                media_type=MediaType.VIDEO,
            )
        try:
            factory = self._video_opts_factory(
                quality,
                fmt,
                codec=codec,
                framerate=framerate,
                embed_subs=embed_subs,
                subtitle_languages=subtitle_languages,
                embed_thumbnail=embed_thumbnail,
                write_thumbnail=write_thumbnail,
                write_info_json=write_info_json,
                sponsorblock=sponsorblock,
                outtmpl=self._template(outtmpl),
                extra=extra,
            )
        except ValueError as exc:
            return DownloadResult(url=url, ok=False, error=str(exc), media_type=MediaType.VIDEO)
        return self._download_media(
            url, MediaType.VIDEO, factory, output_dir=output_dir, metadata=metadata
        )

    def compressed_video(
        self,
        url: str,
        quality: Union[str, int] = "best",
        crf: int = 23,
        output_dir: Optional[Union[str, Path]] = None,
        **kwargs: Any,
    ) -> DownloadResult:
        """Download a video with ffmpeg re-encoding (CRF 0-51, lower is better)."""
        if not 0 <= int(crf) <= 51:
            return DownloadResult(
                url=url,
                ok=False,
                error="crf must be between 0 and 51",
                media_type=MediaType.VIDEO,
            )
        extra_post = [
            {
                "key": "FFmpegVideoConvertor",
                "preferedformat": "mp4",
            }
        ]
        factory = self._video_opts_factory(
            quality,
            "mp4",
            outtmpl="%(title)s_compressed.%(ext)s",
            extra={"postprocessor_args": ["-crf", str(crf)]},
        )

        original_factory = factory

        def wrapped(output_dir_arg: Optional[Union[str, Path]]) -> Dict[str, Any]:
            opts = original_factory(output_dir_arg)
            opts["postprocessors"] = opts.get("postprocessors", []) + extra_post
            return opts

        return self._download_media(
            url, MediaType.VIDEO, wrapped, output_dir=output_dir, metadata=kwargs.get("metadata", False)
        )

    def clip(
        self,
        url: str,
        start: Union[str, int, float] = "0",
        end: Optional[Union[str, int, float]] = None,
        quality: Union[str, int] = "best",
        fmt: str = "mp4",
        output_dir: Optional[Union[str, Path]] = None,
        codec: Optional[str] = None,
        framerate: Optional[Union[str, int]] = None,
        outtmpl: Optional[str] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Download only the part of the media between *start* and *end* seconds.

        Times accept ``90``, ``1:30`` or ``01:02:03``.
        """
        try:
            start_s = parse_time(start)
            end_s = parse_time(end) if end not in (None, "") else None
        except ValueError as exc:
            return DownloadResult(
                url=url, ok=False, error=str(exc), media_type=MediaType.CLIP
            )
        if end_s is not None and end_s <= start_s:
            return DownloadResult(
                url=url,
                ok=False,
                error="end must be after start",
                media_type=MediaType.CLIP,
            )

        def range_fn(info_dict: Dict[str, Any], ydl: Any) -> List[Dict[str, Any]]:
            return [{"start_time": start_s, "end_time": end_s}]

        try:
            factory = self._video_opts_factory(
                quality,
                fmt,
                codec=codec,
                framerate=framerate,
                outtmpl=self._template(outtmpl) if outtmpl else "%(title)s_clip.%(ext)s",
                extra={
                    **extra,
                    "download_ranges": range_fn,
                    "force_keyframes_at_cuts": True,
                },
            )
        except ValueError as exc:
            return DownloadResult(
                url=url, ok=False, error=str(exc), media_type=MediaType.CLIP
            )
        result = self._download_media(url, MediaType.CLIP, factory, output_dir=output_dir)
        if result.ok:
            result.info.setdefault("clip_start", start_s)
            result.info.setdefault("clip_end", end_s)
        return result

    def chapters(
        self,
        url: str,
        quality: Union[str, int] = "best",
        fmt: str = "mp4",
        output_dir: Optional[Union[str, Path]] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Download a video and split it into one file per chapter."""
        try:
            factory = self._video_opts_factory(
                quality,
                fmt,
                outtmpl="%(title)s - %(chapter_number)s - %(chapter)s.%(ext)s",
            )
        except ValueError as exc:
            return DownloadResult(
                url=url, ok=False, error=str(exc), media_type=MediaType.CHAPTERS
            )

        def wrapped(output_dir_arg: Optional[Union[str, Path]]) -> Dict[str, Any]:
            opts = factory(output_dir_arg)
            self._require_ffmpeg()
            opts["postprocessors"] = opts.get("postprocessors", []) + [
                {"key": "FFmpegSplitChapters"}
            ]
            opts.update(extra)
            return opts

        return self._download_media(url, MediaType.CHAPTERS, wrapped, output_dir=output_dir)

    def thumbnail(
        self,
        url: str,
        output_dir: Optional[Union[str, Path]] = None,
        all_thumbnails: bool = False,
        convert: Optional[str] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Download the cover image of *url* without downloading the media."""
        convert_norm = convert.lower().lstrip(".") if convert else None
        if convert_norm and convert_norm not in IMAGE_FORMATS:
            return DownloadResult(
                url=url,
                ok=False,
                error=f"Unsupported image format {convert!r}. Use one of {sorted(IMAGE_FORMATS)}.",
                media_type=MediaType.THUMBNAIL,
            )

        def factory(output_dir_arg: Optional[Union[str, Path]]) -> Dict[str, Any]:
            opts = self._base_opts(output_dir_arg, "%(title)s.%(ext)s")
            opts.update(
                {
                    "skip_download": True,
                    "writethumbnail": True,
                    "write_all_thumbnails": all_thumbnails,
                    "format": "bestaudio/best",
                }
            )
            if convert_norm:
                self._require_ffmpeg()
                opts["postprocessors"] = [
                    {"key": "FFmpegThumbnailsConvertor", "format": convert_norm}
                ]
            opts.update(extra)
            return opts

        started = time.time() - 2
        try:
            self._validate_url(url)
            opts = factory(output_dir)
            info = self._extract(url, opts)
        except Exception as exc:
            result = DownloadResult(
                url=url, ok=False, error=str(exc), media_type=MediaType.THUMBNAIL
            )
            self._append_history(result)
            return result

        directory = ensure_dir(output_dir if output_dir is not None else self.output_dir)
        suffixes = [convert_norm] if convert_norm else sorted(IMAGE_FORMATS)
        found = self._find_recent_files(directory, suffixes, started)
        title = info.get("title")
        if not found:
            result = DownloadResult(
                url=url,
                ok=False,
                title=title,
                error="Thumbnail was not written.",
                media_type=MediaType.THUMBNAIL,
                info=info,
            )
        else:
            result = DownloadResult(
                url=url,
                ok=True,
                path=found[0].resolve(),
                title=title,
                media_type=MediaType.THUMBNAIL,
                info=info,
            )
        self._append_history(result)
        return result

    def playlist(
        self,
        url: str,
        fmt: str = "mp3",
        quality: str = "320",
        output_dir: Optional[Union[str, Path]] = None,
        metadata: bool = True,
        outtmpl: Optional[str] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Download all tracks of a playlist."""
        fmt_norm = fmt.lower().lstrip(".")
        if fmt_norm not in AUDIO_FORMATS:
            return DownloadResult(
                url=url,
                ok=False,
                error=f"Unsupported audio format {fmt!r}. Use one of {sorted(AUDIO_FORMATS)}.",
                media_type=MediaType.PLAYLIST,
            )
        factory = self._audio_opts_factory(
            fmt_norm,
            str(quality),
            outtmpl=self._template(outtmpl) if outtmpl else "%(playlist_index)s - %(title)s.%(ext)s",
            extra=extra,
        )
        return self._download_media(
            url, MediaType.PLAYLIST, factory, output_dir=output_dir, metadata=metadata
        )

    def subtitles(
        self,
        url: str,
        languages: Sequence[str] = ("en",),
        fmt: str = "srt",
        auto: bool = True,
        output_dir: Optional[Union[str, Path]] = None,
        outtmpl: Optional[str] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Download subtitles in the given languages without downloading the media."""
        fmt_norm = fmt.lower().lstrip(".")
        if fmt_norm not in SUBTITLE_FORMATS:
            return DownloadResult(
                url=url,
                ok=False,
                error=f"Unsupported subtitle format {fmt!r}. Use one of {sorted(SUBTITLE_FORMATS)}.",
                media_type=MediaType.SUBTITLES,
            )
        langs = parse_languages(languages) or ["en"]

        def factory(output_dir_arg: Optional[Union[str, Path]]) -> Dict[str, Any]:
            opts = self._base_opts(output_dir_arg, self._template(outtmpl))
            opts.update(
                {
                    "writesubtitles": True,
                    "writeautomaticsub": auto,
                    "subtitleslangs": langs,
                    "subtitlesformat": fmt_norm,
                    "format": "bestaudio/best",
                    "skip_download": True,
                }
            )
            opts.update(extra)
            return opts

        result = self._download_media(url, MediaType.SUBTITLES, factory, output_dir=output_dir)
        if result.ok and result.path:
            # Ensure the path points to a subtitle file when possible.
            subs = sorted(
                result.path.parent.glob(f"{glob_escape(result.path.stem)}*.{fmt_norm}"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if subs:
                result.path = subs[0].resolve()
        elif result.ok and not result.path:
            directory = ensure_dir(output_dir if output_dir is not None else self.output_dir)
            subs = sorted(
                directory.glob(f"*.{fmt_norm}"), key=lambda p: p.stat().st_mtime, reverse=True
            )
            if subs:
                result.path = subs[0].resolve()
                result.ok = True
            else:
                result.ok = False
                result.error = "No subtitle files were written."
        return result

    def preview(
        self,
        url: str,
        duration: int = 10,
        output_dir: Optional[Union[str, Path]] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Download only the first *duration* seconds of a video."""
        if int(duration) <= 0:
            return DownloadResult(
                url=url,
                ok=False,
                error="duration must be a positive number of seconds",
                media_type=MediaType.PREVIEW,
            )

        def factory(output_dir_arg: Optional[Union[str, Path]]) -> Dict[str, Any]:
            opts = self._base_opts(output_dir_arg, "%(title)s_preview.%(ext)s")
            self._require_ffmpeg()
            opts.update(
                {
                    "format": "bestvideo+bestaudio/best",
                    "download_ranges": _range_factory(0, int(duration)),
                    "force_keyframes_at_cuts": True,
                    "postprocessor_args": {"ffmpeg": ["-t", str(int(duration))]},
                }
            )
            opts.update(extra)
            return opts

        return self._download_media(url, MediaType.PREVIEW, factory, output_dir=output_dir)

    def info(self, url: str, download: bool = False) -> Dict[str, Any]:
        """Return metadata for *url* without downloading media."""
        self._validate_url(url)
        opts = self._base_opts(None, "%(title)s.%(ext)s")
        opts["skip_download"] = True
        opts["quiet"] = True
        opts["no_warnings"] = True
        import yt_dlp

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=download)
            if info is None:
                raise DownloadError("yt-dlp returned no information")
            return ydl.sanitize_info(info)

    def formats(self, url: str) -> List[Dict[str, Any]]:
        """Return a compact list of available formats for *url*."""
        data = self.info(url)
        result: List[Dict[str, Any]] = []
        for item in data.get("formats") or []:
            if not isinstance(item, dict):
                continue
            resolution = item.get("resolution")
            if not resolution:
                if item.get("height"):
                    resolution = f"{item.get('width') or '?'}x{item.get('height')}"
                else:
                    resolution = "audio only"
            result.append(
                {
                    "format_id": item.get("format_id"),
                    "ext": item.get("ext"),
                    "resolution": resolution,
                    "fps": item.get("fps"),
                    "vcodec": item.get("vcodec"),
                    "acodec": item.get("acodec"),
                    "filesize": item.get("filesize") or item.get("filesize_approx"),
                    "note": item.get("format_note"),
                }
            )
        return result

    def search(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Search YouTube and return the first *limit* results without downloading."""
        if not query or not str(query).strip():
            raise ValueError("query must not be empty")
        limit = max(1, int(limit))
        opts = self._base_opts(None, "%(title)s.%(ext)s")
        opts.update(
            {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "extract_flat": "in_playlist",
            }
        )
        import yt_dlp

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch{limit}:{str(query).strip()}", download=False)
        entries = (info or {}).get("entries") or []
        results: List[Dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            video_id = entry.get("id")
            results.append(
                {
                    "id": video_id,
                    "title": entry.get("title"),
                    "url": entry.get("webpage_url")
                    or entry.get("url")
                    or (f"https://www.youtube.com/watch?v={video_id}" if video_id else None),
                    "duration": entry.get("duration"),
                    "uploader": entry.get("uploader") or entry.get("channel"),
                    "view_count": entry.get("view_count"),
                }
            )
            if len(results) >= limit:
                break
        return results

    def parallel(
        self,
        urls: Iterable[str],
        media_type: MediaType = MediaType.MUSIC,
        max_workers: int = 5,
        **kwargs: Any,
    ) -> List[DownloadResult]:
        """Download several URLs at the same time."""
        url_list = list(urls)
        if not url_list:
            return []
        results: List[DownloadResult] = []
        with ThreadPoolExecutor(max_workers=max(1, int(max_workers))) as executor:
            futures = {
                executor.submit(self.download, url, media_type, **kwargs): url for url in url_list
            }
            for future in as_completed(futures):
                url = futures[future]
                try:
                    results.append(future.result())
                except Exception as exc:
                    results.append(
                        DownloadResult(url=url, ok=False, error=str(exc), media_type=media_type)
                    )
        return results

    def batch(
        self,
        urls: Optional[Iterable[str]] = None,
        *,
        urls_file: Optional[Union[str, Path]] = None,
        media_type: MediaType = MediaType.VIDEO,
        max_workers: int = 1,
        **kwargs: Any,
    ) -> List[DownloadResult]:
        """Download URLs from a list and/or a text file.

        Duplicate URLs are skipped. With ``max_workers`` > 1 downloads run in parallel.
        """
        items: List[str] = []
        for url in urls or []:
            text = str(url).strip()
            if text and text not in items:
                items.append(text)
        if urls_file:
            for url in read_urls_file(urls_file):
                if url not in items:
                    items.append(url)
        if not items:
            return []
        if max_workers and int(max_workers) > 1:
            return self.parallel(items, media_type=media_type, max_workers=int(max_workers), **kwargs)
        return [self.download(url, media_type=media_type, **kwargs) for url in items]

    def schedule(
        self,
        url: str,
        when: Optional[Union[str, datetime]] = None,
        media_type: MediaType = MediaType.VIDEO,
        **kwargs: Any,
    ) -> DownloadResult:
        """Wait until *when* and then download *url*.

        *when* can be a datetime or a string in ``YYYY-MM-DD HH:MM:SS`` format.
        Use :meth:`cancel` from another thread to stop waiting.
        """
        if when:
            target = (
                datetime.strptime(when, SCHEDULE_TIME_FORMAT) if isinstance(when, str) else when
            )
            logger.info("Download scheduled for %s", target)
            while datetime.now() < target:
                if self._cancel.is_set():
                    return DownloadResult(
                        url=url, ok=False, error="Download cancelled", media_type=media_type
                    )
                time.sleep(min(1.0, max(0.05, (target - datetime.now()).total_seconds())))
        return self.download(url, media_type, **kwargs)

    def cancel(self) -> None:
        """Ask running and scheduled downloads to stop."""
        self._cancel.set()

    def __enter__(self) -> "MVDownloader":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.cancel()


def _range_factory(
    start: float, end: Optional[float]
) -> Callable[[Dict[str, Any], Any], List[Dict[str, Any]]]:
    def _range(info_dict: Dict[str, Any], ydl: Any) -> List[Dict[str, Any]]:
        return [{"start_time": start, "end_time": end}]

    return _range


def glob_escape(text: str) -> str:
    """Escape glob special characters in *text*."""
    special = "*?[]"
    return "".join(f"[{ch}]" if ch in special else ch for ch in text)
