"""Core downloader class for MediaVault."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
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

from .chunks import download_in_chunks
from .config import Config
from .events import EventBus, EventType, emit_all
from .exceptions import (
    DownloadError,
    FFmpegNotFoundError,
    MVDError,
    UnsupportedFormatError,
    hint_for_error,
)
from .extras import fetch_lyrics, save_lyrics, transcribe_audio, write_transcript
from .quality import resolve_profile
from .retry import RetryPolicy
from .webhook import WebhookSender
from .metadata import AUDIO_FORMATS, write_metadata
from .models import DownloadResult, MediaType
from .notify import notify as send_notify
from .plugins import PluginManager
from .subtitles import translate_srt_file
from .suggest import suggest_title_description
from .summarize import build_chapters, chapters_to_text, summarize_text
from .utils import (
    check_ffmpeg,
    ensure_dir,
    is_supported_url,
    parse_languages,
    parse_time,
    read_urls_file,
    video_format_selector,
)

logger = logging.getLogger("mediavault")

ProgressCallback = Callable[[Dict[str, Any]], None]

AUDIO_ONLY_FORMATS = {"mp3", "m4a", "aac", "wav", "flac", "ogg", "opus"}
VIDEO_FORMATS = {"mp4", "mkv", "webm"}
SUBTITLE_FORMATS = {"srt", "vtt", "ass", "lrc"}
IMAGE_FORMATS = {"jpg", "jpeg", "png", "webp"}
SCHEDULE_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
DEFAULT_SPONSORBLOCK = ("sponsor", "selfpromo", "interaction", "intro", "outro")
DEFAULT_FILENAME_TEMPLATE = "%(title)s.%(ext)s"


def _as_list(value: Optional[Union[str, Sequence[str]]]) -> List[str]:
    """Normalize a comma separated string or a sequence into a list of strings."""
    if not value:
        return []
    items: Iterable[Any] = value.split(",") if isinstance(value, str) else value
    result: List[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in result:
            result.append(text)
    return result


def _build_match_filter(
    title_filter: Optional[str],
    min_duration: Optional[float],
    max_duration: Optional[float],
) -> Optional[Callable[..., Optional[str]]]:
    """Build a yt-dlp match_filter for playlist entries."""
    if not title_filter and min_duration is None and max_duration is None:
        return None
    pattern = re.compile(title_filter, re.IGNORECASE) if title_filter else None

    def match(info_dict: Dict[str, Any], *args: Any, **kwargs: Any) -> Optional[str]:
        title = str(info_dict.get("title") or "")
        if pattern and not pattern.search(title):
            return f"title does not match {title_filter!r}"
        duration = info_dict.get("duration")
        if duration is not None:
            try:
                seconds = float(duration)
            except (TypeError, ValueError):
                seconds = None
            if seconds is not None:
                if min_duration is not None and seconds < float(min_duration):
                    return "duration is too short"
                if max_duration is not None and seconds > float(max_duration):
                    return "duration is too long"
        return None

    return match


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
        proxies: Optional[Union[str, Sequence[str]]] = None,
        user_agents: Optional[Union[str, Sequence[str]]] = None,
        max_filesize: Optional[int] = None,
        dry_run: bool = False,
        resume: bool = True,
        notify: Optional[Mapping[str, Any]] = None,
        plugins: Optional[Any] = None,
        convert_to: Optional[str] = None,
        events: Optional[EventBus] = None,
        webhook: Optional[Union[WebhookSender, Mapping[str, Any]]] = None,
        retry_policy: Optional[RetryPolicy] = None,
        retry_base_delay: float = 0.5,
        retry_max_delay: float = 8.0,
        quality_profile: Optional[str] = None,
        quality_overrides: Optional[Mapping[str, Any]] = None,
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
        self.proxies = _as_list(proxies)
        self.user_agents = _as_list(user_agents)
        self.max_filesize = int(max_filesize) if max_filesize else None
        self.dry_run = bool(dry_run)
        self.resume_partial = bool(resume)
        self.notify = dict(notify) if notify else None
        self.convert_to = convert_to.lower().lstrip(".") if convert_to else None
        self._temp_cookie_files: List[str] = []
        self._rotate_lock = threading.Lock()
        self._proxy_index = 0
        self._ua_index = 0
        if isinstance(plugins, PluginManager):
            self.plugins = plugins
        elif plugins is not None:
            self.plugins = PluginManager(dirs=[], plugins=list(plugins), load_entry_points=False)
        else:
            self.plugins = PluginManager(load_entry_points=True)
        self.plugins.register(self)
        self._cancel = threading.Event()
        self._pause_event = threading.Event()
        self._progress_lock = threading.Lock()
        self._last_progress_emit = 0.0
        self.events = events if isinstance(events, EventBus) else EventBus()
        self.quality_profile = str(quality_profile).strip() if quality_profile else None
        self.quality_overrides = dict(quality_overrides or {})
        self.retry_policy = retry_policy or RetryPolicy(
            max_attempts=self.retries,
            base_delay=float(retry_base_delay),
            max_delay=float(retry_max_delay),
            jitter=0.25,
        )
        self.webhook_sender: Optional[WebhookSender] = None
        if isinstance(webhook, WebhookSender):
            self.webhook_sender = webhook
        elif isinstance(webhook, Mapping) and webhook.get("url"):
            self.webhook_sender = WebhookSender(
                str(webhook["url"]),
                secret=webhook.get("secret"),
                timeout=float(webhook.get("timeout") or 5.0),
                max_attempts=int(webhook.get("max_attempts") or 3),
            )
        if self.webhook_sender is not None:
            for event_type in (
                EventType.DOWNLOAD_STARTED,
                EventType.DOWNLOAD_COMPLETED,
                EventType.DOWNLOAD_FAILED,
                EventType.DOWNLOAD_CANCELLED,
            ):
                self.events.on(event_type, self.webhook_sender)

    # ------------------------------------------------------------------ helpers
    @classmethod
    def from_config(cls, config: Union[Config, Mapping[str, Any]], **overrides: Any) -> "MVDownloader":
        """Build a downloader from a :class:`~mediavault.Config` object or dict."""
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
        if cfg.get("proxies"):
            params["proxies"] = cfg.get("proxies")
        if cfg.get("user_agents"):
            params["user_agents"] = cfg.get("user_agents")
        if cfg.get("max_filesize"):
            params["max_filesize"] = cfg.get("max_filesize")
        if cfg.get("quality_profile"):
            params["quality_profile"] = cfg.get("quality_profile")
        if cfg.get("webhook_url"):
            params["webhook"] = {
                "url": cfg.get("webhook_url"),
                "secret": cfg.get("webhook_secret"),
            }
        if cfg.get("retry_base_delay") is not None:
            params["retry_base_delay"] = float(cfg.get("retry_base_delay") or 0.5)
        if cfg.get("retry_max_delay") is not None:
            params["retry_max_delay"] = float(cfg.get("retry_max_delay") or 8.0)
        notify_cfg: Dict[str, Any] = {}
        if cfg.get("notify_system"):
            notify_cfg["system"] = True
        if cfg.get("telegram_token") and cfg.get("telegram_chat_id"):
            notify_cfg["telegram_token"] = cfg.get("telegram_token")
            notify_cfg["telegram_chat_id"] = cfg.get("telegram_chat_id")
        if notify_cfg:
            params["notify"] = notify_cfg
        params.update(overrides)
        return cls(**params)

    def _template(self, outtmpl: Optional[str]) -> str:
        return outtmpl or self.filename_template or DEFAULT_FILENAME_TEMPLATE

    def _rotate(self, values: Sequence[str], attr: str) -> Optional[str]:
        if not values:
            return None
        with self._rotate_lock:
            index = getattr(self, attr)
            setattr(self, attr, index + 1)
        return values[index % len(values)]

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
            "continuedl": self.resume_partial,
        }
        if self.proxies:
            opts["proxy"] = self._rotate(self.proxies, "_proxy_index")
        elif self.proxy:
            opts["proxy"] = self.proxy
        if self.cookies_from_browser:
            opts["cookiesfrombrowser"] = (self.cookies_from_browser,)
        if self.cookiefile:
            if self.cookiefile.startswith("vault://"):
                opts["cookiefile"] = self._vault_cookie_file(
                    self.cookiefile[len("vault://"):]
                )
            else:
                opts["cookiefile"] = self.cookiefile
        if self.rate_limit:
            opts["ratelimit"] = self.rate_limit
        if self.concurrent_fragments:
            opts["concurrent_fragment_downloads"] = self.concurrent_fragments
        if self.ffmpeg_location:
            opts["ffmpeg_location"] = self.ffmpeg_location
        if self.max_filesize:
            opts["max_filesize"] = self.max_filesize
        if self.dry_run:
            opts["simulate"] = True
        active_agent = self._rotate(self.user_agents, "_ua_index") or self.user_agent
        if self.headers or active_agent:
            headers = dict(self.headers)
            if active_agent:
                headers.setdefault("User-Agent", active_agent)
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
            while self._pause_event.is_set() and not self._cancel.is_set():
                time.sleep(0.1)
            if self._cancel.is_set():
                raise DownloadError("Download cancelled")
            self._emit_progress(status)
            if self.progress_hook:
                try:
                    self.progress_hook(status)
                except Exception:  # user callback must not break downloads
                    logger.debug("progress_hook failed", exc_info=True)

        opts["progress_hooks"] = [hook]
        return opts

    def _emit_progress(self, status: Dict[str, Any]) -> None:
        """Emit download_progress events, at most four times per second."""
        now = time.monotonic()
        state = str(status.get("status") or "")
        with self._progress_lock:
            if state == "downloading" and now - self._last_progress_emit < 0.25:
                return
            self._last_progress_emit = now
        payload = {key: status.get(key) for key in (
            "status", "downloaded_bytes", "total_bytes", "total_bytes_estimate",
            "speed", "eta", "filename", "info_dict",
        ) if key in status}
        info = payload.pop("info_dict", None)
        if isinstance(info, dict):
            payload["title"] = info.get("title")
            payload["url"] = info.get("webpage_url") or info.get("original_url")
        emit_all(self.events, EventType.DOWNLOAD_PROGRESS, payload)

    # ----------------------------------------------------------- control/events
    def on(self, event: Any, handler: Callable[..., Any], **kwargs: Any) -> Callable[[], None]:
        """Register an event handler. Returns an unsubscribe function."""
        return self.events.on(event, handler, **kwargs)

    def pause(self) -> None:
        """Pause running downloads (progress hooks wait until :meth:`resume`)."""
        self._pause_event.set()
        emit_all(self.events, EventType.DOWNLOAD_PAUSED, {"url": None})

    def resume(self) -> None:
        """Continue downloads that were paused."""
        was_paused = self._pause_event.is_set()
        self._pause_event.clear()
        if was_paused:
            emit_all(self.events, EventType.DOWNLOAD_RESUMED, {"url": None})

    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    def _emit_terminal(self, result: DownloadResult) -> None:
        media = result.media_type.value if result.media_type else None
        if result.ok:
            emit_all(
                self.events,
                EventType.DOWNLOAD_COMPLETED,
                {
                    "url": result.url,
                    "path": str(result.path) if result.path else None,
                    "title": result.title,
                    "media_type": media,
                },
            )
            return
        message = str(result.error or "")
        if "cancel" in message.lower():
            emit_all(
                self.events,
                EventType.DOWNLOAD_CANCELLED,
                {"url": result.url, "media_type": media, "error": message},
            )
        else:
            emit_all(
                self.events,
                EventType.DOWNLOAD_FAILED,
                {"url": result.url, "media_type": media, "error": message},
            )

    def _vault_cookie_file(self, name: str) -> str:
        """Decrypt vault cookies into a private temporary file."""
        from .vault import CookieVault

        data = CookieVault().load_cookies(name)
        handle, path = tempfile.mkstemp(prefix="mvd-cookies-", suffix=".txt")
        try:
            os.write(handle, data)
        finally:
            try:
                os.close(handle)
            except Exception:
                pass
        self._temp_cookie_files.append(path)
        return path

    def _cleanup_temp_cookies(self) -> None:
        for path in self._temp_cookie_files:
            try:
                Path(path).unlink()
            except OSError:
                pass
        self._temp_cookie_files = []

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

        def attempt() -> Dict[str, Any]:
            if self._cancel.is_set():
                raise DownloadError("Download cancelled")
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                if info is None:
                    raise DownloadError("yt-dlp returned no information")
                return ydl.sanitize_info(info)

        def on_retry(attempt_number: int, exc: BaseException, delay: float) -> None:
            # Each attempt extracts a fresh link, so expired or temporary URLs are renewed.
            logger.warning(
                "Attempt %s/%s failed: %s. Waiting %.1fs.",
                attempt_number,
                self.retries,
                exc,
                delay,
            )

        try:
            return self.retry_policy.run(
                attempt, on_retry=on_retry, cancel=self._cancel, sleep=time.sleep
            )
        except DownloadError:
            raise
        except yt_dlp.utils.DownloadError as exc:
            logger.error("Download failed: %s", exc)
            raise DownloadError(str(exc)) from exc
        finally:
            self._cleanup_temp_cookies()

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
        media_value = media_type.value if hasattr(media_type, "value") else str(media_type)
        emit_all(self.events, EventType.DOWNLOAD_STARTED, {"url": url, "media_type": media_value})
        try:
            self._validate_url(url)
            self.plugins.run_hook("before_download", self, url, media_type)
            opts = opts_factory(output_dir)
            info = self._extract(url, opts)
        except Exception as exc:
            result = DownloadResult(
                url=url,
                ok=False,
                error=str(exc),
                media_type=media_type,
                hint=hint_for_error(str(exc)),
            )
            self._emit_terminal(result)
            return self._finish_extra(result)

        title = info.get("title")
        if self.dry_run or opts.get("simulate"):
            result = DownloadResult(
                url=url, ok=True, title=title, media_type=media_type, info=info
            )
            self._emit_terminal(result)
            return self._finish_extra(result)

        path = self._resolve_path(info)
        if self.convert_to and path is not None:
            try:
                path = self._auto_convert(path)
            except (MVDError, OSError) as exc:
                result = DownloadResult(
                    url=url,
                    ok=False,
                    path=path,
                    title=title,
                    error=f"Conversion to {self.convert_to} failed: {exc}",
                    hint=hint_for_error(str(exc)),
                    media_type=media_type,
                    info=info,
                )
                self._emit_terminal(result)
                return self._finish_extra(result)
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
            self._emit_terminal(result)
            return self._finish_extra(result)
        result = DownloadResult(
            url=url, ok=True, path=path, title=title, media_type=media_type, info=info
        )
        self._emit_terminal(result)
        return self._finish_extra(result)

    def _auto_convert(self, path: Path) -> Path:
        from . import ffmpeg_tools

        suffix = f".{self.convert_to}"
        if path.suffix.lower() == suffix:
            return path
        target = path.with_suffix(suffix)
        emit_all(
            self.events,
            EventType.CONVERSION_STARTED,
            {"source": str(path), "target": str(target), "format": self.convert_to},
        )
        try:
            converted = ffmpeg_tools.convert_media(
                path, target, ffmpeg_location=self.ffmpeg_location
            )
        except Exception as exc:
            emit_all(
                self.events,
                EventType.CONVERSION_FAILED,
                {"source": str(path), "target": str(target), "error": str(exc)},
            )
            raise
        try:
            if converted.resolve() != path.resolve():
                path.unlink()
        except OSError:
            pass
        result_path = Path(converted).resolve()
        emit_all(
            self.events,
            EventType.CONVERSION_COMPLETED,
            {"source": str(path), "path": str(result_path), "format": self.convert_to},
        )
        return result_path

    def _notify(self, result: DownloadResult) -> None:
        if not self.notify:
            return
        if self.notify.get("only_failures") and result.ok:
            return
        if result.ok:
            message = f"Done: {result.path or result.title or result.url}"
        else:
            message = f"Failed: {result.url} - {result.error}"
        try:
            send_notify("MediaVault", message, self.notify)
        except Exception:  # notification must never break a download
            logger.debug("Notification failed", exc_info=True)

    def _finish_extra(self, result: DownloadResult) -> DownloadResult:
        self._append_history(result)
        self.plugins.run_hook("after_download", self, result)
        self._notify(result)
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
            MediaType.LIVE: self.live,
            MediaType.GIF: self.gif,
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
        format_id: Optional[str] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Download a video in the requested quality (or a specific *format_id*)."""
        if self.quality_profile and not format_id:
            try:
                profile = resolve_profile(self.quality_profile, overrides=self.quality_overrides)
            except ValueError as exc:
                return DownloadResult(
                    url=url, ok=False, error=str(exc), media_type=MediaType.VIDEO
                )
            if profile.get("audio_only"):
                return self.music(
                    url,
                    fmt=str(profile.get("audio_format") or "mp3"),
                    quality=str(profile.get("audio_quality") or "320"),
                    output_dir=output_dir,
                    outtmpl=outtmpl,
                    **extra,
                )
            extra = dict(extra)
            extra["format"] = profile["selector"]
        if fmt and fmt.lower().lstrip(".") not in VIDEO_FORMATS:
            return DownloadResult(
                url=url,
                ok=False,
                error=f"Unsupported video format {fmt!r}. Use one of {sorted(VIDEO_FORMATS)}.",
                media_type=MediaType.VIDEO,
            )
        extra_opts = dict(extra)
        if format_id:
            extra_opts["format"] = str(format_id)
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
                extra=extra_opts,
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
        mode: str = "both",
        **extra: Any,
    ) -> DownloadResult:
        """Download only the part of the media between *start* and *end* seconds.

        Times accept ``90``, ``1:30`` or ``01:02:03``. *mode* is ``both``,
        ``audio`` (only the sound) or ``video`` (picture without sound).
        """
        mode_norm = str(mode or "both").lower()
        if mode_norm == "sound":
            mode_norm = "audio"
        if mode_norm == "mute":
            mode_norm = "video"
        if mode_norm not in ("both", "audio", "video"):
            return DownloadResult(
                url=url, ok=False, error="mode must be both, audio or video", media_type=MediaType.CLIP
            )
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

        if mode_norm == "audio":
            audio_fmt = fmt.lower().lstrip(".") if fmt else "mp3"
            if audio_fmt not in AUDIO_ONLY_FORMATS:
                audio_fmt = "mp3"
            audio_extra: Dict[str, Any] = dict(extra)
            audio_extra.update(
                {"download_ranges": range_fn, "force_keyframes_at_cuts": True}
            )
            audio_factory = self._audio_opts_factory(
                audio_fmt,
                "320",
                outtmpl=self._template(outtmpl) if outtmpl else "%(title)s_clip.%(ext)s",
                extra=audio_extra,
            )
            result = self._download_media(
                url, MediaType.CLIP, audio_factory, output_dir=output_dir, metadata=False
            )
            if result.ok:
                result.info.setdefault("clip_start", start_s)
                result.info.setdefault("clip_end", end_s)
            return result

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
            if mode_norm == "video" and result.path is not None and not self.dry_run:
                from . import ffmpeg_tools

                try:
                    target = result.path.with_name(result.path.stem + "_mute" + result.path.suffix)
                    muted = ffmpeg_tools.remove_audio(
                        result.path, target, ffmpeg_location=self.ffmpeg_location
                    )
                    Path(muted).replace(result.path)
                except (MVDError, OSError) as exc:
                    result.ok = False
                    result.error = f"Could not remove the audio: {exc}"
                    result.hint = hint_for_error(str(exc))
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
        items: Optional[str] = None,
        title_filter: Optional[str] = None,
        min_duration: Optional[float] = None,
        max_duration: Optional[float] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Download all tracks of a playlist.

        *items* is a yt-dlp playlist range such as ``"1:5"`` or ``"1,3,7"``.
        *title_filter* keeps only titles that match a regular expression.
        """
        fmt_norm = fmt.lower().lstrip(".")
        if fmt_norm not in AUDIO_FORMATS:
            return DownloadResult(
                url=url,
                ok=False,
                error=f"Unsupported audio format {fmt!r}. Use one of {sorted(AUDIO_FORMATS)}.",
                media_type=MediaType.PLAYLIST,
            )
        extra_opts: Dict[str, Any] = dict(extra)
        if items:
            extra_opts["playlist_items"] = str(items)
        match = _build_match_filter(title_filter, min_duration, max_duration)
        if match is not None:
            extra_opts["match_filter"] = match
        factory = self._audio_opts_factory(
            fmt_norm,
            str(quality),
            outtmpl=self._template(outtmpl) if outtmpl else "%(playlist_index)s - %(title)s.%(ext)s",
            extra=extra_opts,
        )
        return self._download_media(
            url, MediaType.PLAYLIST, factory, output_dir=output_dir, metadata=metadata
        )

    def channel(
        self,
        url: str,
        media_type: Union[str, MediaType] = MediaType.VIDEO,
        items: Optional[str] = None,
        title_filter: Optional[str] = None,
        min_duration: Optional[float] = None,
        max_duration: Optional[float] = None,
        output_dir: Optional[Union[str, Path]] = None,
        **kwargs: Any,
    ) -> DownloadResult:
        """Download videos of a channel with an optional range and filters."""
        mt = MediaType(media_type)
        if mt in (MediaType.MUSIC, MediaType.AUDIO, MediaType.PLAYLIST):
            fmt = kwargs.pop("fmt", "mp3")
            quality = kwargs.pop("quality", "320")
            metadata = kwargs.pop("metadata", True)
            outtmpl = kwargs.pop("outtmpl", None)
            return self.playlist(
                url,
                fmt=fmt,
                quality=quality,
                output_dir=output_dir,
                metadata=metadata,
                outtmpl=outtmpl,
                items=items,
                title_filter=title_filter,
                min_duration=min_duration,
                max_duration=max_duration,
                **kwargs,
            )
        quality = kwargs.pop("quality", "best")
        fmt = kwargs.pop("fmt", "mp4")
        outtmpl = kwargs.pop("outtmpl", None)
        extra_opts: Dict[str, Any] = dict(kwargs)
        if items:
            extra_opts["playlist_items"] = str(items)
        match = _build_match_filter(title_filter, min_duration, max_duration)
        if match is not None:
            extra_opts["match_filter"] = match
        try:
            factory = self._video_opts_factory(
                quality,
                fmt,
                outtmpl=self._template(outtmpl),
                extra=extra_opts,
            )
        except ValueError as exc:
            return DownloadResult(url=url, ok=False, error=str(exc), media_type=MediaType.VIDEO)
        return self._download_media(url, MediaType.VIDEO, factory, output_dir=output_dir)

    def live(
        self,
        url: str,
        duration: Optional[int] = None,
        output_dir: Optional[Union[str, Path]] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Record a live stream from the start (optionally only *duration* seconds)."""
        if duration is not None and int(duration) <= 0:
            return DownloadResult(
                url=url,
                ok=False,
                error="duration must be a positive number of seconds",
                media_type=MediaType.LIVE,
            )

        def factory(output_dir_arg: Optional[Union[str, Path]]) -> Dict[str, Any]:
            opts = self._base_opts(output_dir_arg, "%(title)s_live.%(ext)s")
            opts.update(
                {
                    "format": "bestvideo+bestaudio/best",
                    "live_from_start": True,
                }
            )
            if duration is not None:
                self._require_ffmpeg()
                opts["download_ranges"] = _range_factory(0, int(duration))
                opts["force_keyframes_at_cuts"] = True
            opts.update(extra)
            return opts

        return self._download_media(url, MediaType.LIVE, factory, output_dir=output_dir)

    def gif(
        self,
        url: str,
        start: Union[str, int, float] = "0",
        duration: float = 5,
        width: int = 480,
        fps: int = 12,
        output_dir: Optional[Union[str, Path]] = None,
        **extra: Any,
    ) -> DownloadResult:
        """Download a part of a video and turn it into an animated GIF."""
        from . import ffmpeg_tools

        try:
            start_s = parse_time(start)
            if float(duration) <= 0:
                raise ValueError("duration must be positive")
            if int(width) <= 0 or int(fps) <= 0:
                raise ValueError("width and fps must be positive")
        except ValueError as exc:
            return DownloadResult(url=url, ok=False, error=str(exc), media_type=MediaType.GIF)

        directory = ensure_dir(output_dir if output_dir is not None else self.output_dir)
        clip_result = self.clip(
            url,
            start=start_s,
            end=start_s + float(duration),
            fmt="mp4",
            output_dir=directory,
            outtmpl="%(title)s__gifsrc.%(ext)s",
            **extra,
        )
        if not clip_result.ok:
            return DownloadResult(
                url=url,
                ok=False,
                title=clip_result.title,
                error=clip_result.error,
                hint=clip_result.hint,
                media_type=MediaType.GIF,
            )
        if clip_result.path is None:
            # Dry run: the clip was checked but nothing was written.
            return DownloadResult(
                url=url,
                ok=True,
                title=clip_result.title,
                info=clip_result.info,
                hint="dry run",
                media_type=MediaType.GIF,
            )
        source = Path(clip_result.path)
        target = source.with_name(source.stem.replace("__gifsrc", "") + ".gif")
        try:
            gif_path = ffmpeg_tools.make_gif(
                source,
                target,
                start=0.0,
                duration=float(duration),
                width=int(width),
                fps=int(fps),
                ffmpeg_location=self.ffmpeg_location,
            )
        except (MVDError, OSError) as exc:
            return self._finish_extra(
                DownloadResult(
                    url=url,
                    ok=False,
                    title=clip_result.title,
                    error=str(exc),
                    hint=hint_for_error(str(exc)),
                    media_type=MediaType.GIF,
                )
            )
        finally:
            try:
                source.unlink()
            except OSError:
                pass
        result = DownloadResult(
            url=url,
            ok=True,
            path=Path(gif_path).resolve(),
            title=clip_result.title,
            media_type=MediaType.GIF,
            info=clip_result.info,
        )
        return self._finish_extra(result)

    def comments(self, url: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Return the first *limit* comments of a URL (no media download)."""
        self._validate_url(url)
        opts = self._base_opts(None, "%(title)s.%(ext)s")
        opts.update(
            {
                "skip_download": True,
                "getcomments": True,
                "quiet": True,
                "no_warnings": True,
            }
        )
        info = self._extract(url, opts)
        rows: List[Dict[str, Any]] = []
        for item in info.get("comments") or []:
            if not isinstance(item, dict):
                continue
            rows.append(
                {
                    "author": item.get("author") or item.get("author_id"),
                    "text": item.get("text"),
                    "like_count": item.get("like_count"),
                    "timestamp": item.get("timestamp"),
                    "is_pinned": item.get("is_pinned"),
                    "parent": item.get("parent"),
                }
            )
            if len(rows) >= max(1, int(limit)):
                break
        return rows

    def lyrics(
        self,
        url: str,
        save: bool = True,
        output_dir: Optional[Union[str, Path]] = None,
    ) -> Dict[str, Any]:
        """Find lyrics for a URL on LRCLIB and optionally save a .lrc file."""
        self._validate_url(url)
        data = self.info(url)
        title = data.get("title") or data.get("track") or ""
        artist = data.get("artist") or data.get("uploader") or data.get("channel")
        found = fetch_lyrics(title, artist=artist, duration=data.get("duration"))
        if not found:
            return {
                "found": False,
                "title": title,
                "artist": artist,
                "lyrics": None,
                "synced": False,
                "path": None,
            }
        path: Optional[Path] = None
        if save:
            path = save_lyrics(
                found,
                output_dir if output_dir is not None else self.output_dir,
                filename=title or None,
            )
        return {
            "found": True,
            "title": found.get("title"),
            "artist": found.get("artist"),
            "lyrics": found.get("lyrics"),
            "synced": bool(found.get("synced_lyrics")),
            "path": str(path) if path else None,
        }

    def translated_subtitles(
        self,
        url: str,
        target_lang: str,
        languages: Sequence[str] = ("en",),
        fmt: str = "srt",
        src_lang: str = "auto",
        output_dir: Optional[Union[str, Path]] = None,
        translator: Optional[Callable[[str, str, str], str]] = None,
    ) -> DownloadResult:
        """Download subtitles and translate them into *target_lang*."""
        if not target_lang or not str(target_lang).strip():
            return DownloadResult(
                url=url, ok=False, error="target language is required", media_type=MediaType.SUBTITLES
            )
        sub = self.subtitles(url, languages=languages, fmt=fmt, output_dir=output_dir)
        if not sub.ok or sub.path is None:
            return DownloadResult(
                url=url,
                ok=False,
                title=sub.title,
                error=sub.error or "Subtitle download failed.",
                hint=sub.hint,
                media_type=MediaType.SUBTITLES,
            )
        try:
            target = translate_srt_file(
                sub.path,
                str(target_lang).strip(),
                source_lang=src_lang,
                translator=translator,
            )
        except (MVDError, ValueError, OSError) as exc:
            return self._finish_extra(
                DownloadResult(
                    url=url,
                    ok=False,
                    title=sub.title,
                    error=str(exc),
                    hint=hint_for_error(str(exc)),
                    media_type=MediaType.SUBTITLES,
                )
            )
        return self._finish_extra(
            DownloadResult(
                url=url,
                ok=True,
                path=target,
                title=sub.title,
                media_type=MediaType.SUBTITLES,
                info=sub.info,
            )
        )

    def transcript(
        self,
        url: str,
        model: str = "base",
        language: Optional[str] = None,
        output_format: str = "txt",
        output_dir: Optional[Union[str, Path]] = None,
    ) -> DownloadResult:
        """Download the audio of a URL and turn speech into text with Whisper."""
        if output_format.lower() not in ("txt", "srt"):
            return DownloadResult(
                url=url, ok=False, error="output_format must be txt or srt", media_type=MediaType.AUDIO
            )
        audio = self.music(url, fmt="mp3", output_dir=output_dir, metadata=False)
        if not audio.ok or audio.path is None:
            return DownloadResult(
                url=url,
                ok=False,
                title=audio.title,
                error=audio.error or "Audio download failed.",
                hint=audio.hint,
                media_type=MediaType.AUDIO,
            )
        try:
            text = transcribe_audio(
                audio.path, model=model, language=language, output_format=output_format
            )
            target = write_transcript(text, audio.path, output_format=output_format)
        except (MVDError, OSError, ValueError) as exc:
            message = str(exc)
            return self._finish_extra(
                DownloadResult(
                    url=url,
                    ok=False,
                    title=audio.title,
                    error=message,
                    hint="Install Whisper: pip install faster-whisper"
                    if "whisper" in message.lower()
                    else None,
                    media_type=MediaType.AUDIO,
                )
            )
        return self._finish_extra(
            DownloadResult(
                url=url,
                ok=True,
                path=target,
                title=audio.title,
                media_type=MediaType.AUDIO,
                info=audio.info,
            )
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
        if not result.ok and result.error and "output file was not found" in result.error:
            result.error = (
                "No subtitles are available for the requested languages "
                f"({', '.join(langs)})."
            )
            return self._finish_extra(result)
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

    def chunked(
        self,
        url: str,
        output: Optional[Union[str, Path]] = None,
        parts: int = 4,
        proxies: Optional[Sequence[str]] = None,
        headers: Optional[Mapping[str, str]] = None,
        progress: Optional[Callable[[int, int], None]] = None,
    ) -> DownloadResult:
        """Download a direct media link in parallel byte ranges over several proxies."""
        self._validate_url(url)
        if output is None:
            directory = ensure_dir(self.output_dir)
            name = str(url).split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1] or "download.bin"
            target = directory / name
        else:
            target = Path(output).expanduser()
        proxy_list = list(proxies or self.proxies or ([self.proxy] if self.proxy else []))
        merged_headers = dict(self.headers)
        if self.user_agent:
            merged_headers.setdefault("User-Agent", self.user_agent)
        merged_headers.update(headers or {})
        try:
            path = download_in_chunks(
                url,
                target,
                parts=parts,
                proxies=proxy_list,
                headers=merged_headers,
                timeout=float(self.socket_timeout or 30),
                progress=progress,
            )
        except Exception as exc:
            return self._finish_extra(
                DownloadResult(
                    url=url,
                    ok=False,
                    error=str(exc),
                    hint=hint_for_error(str(exc)),
                    media_type=MediaType.VIDEO,
                )
            )
        return self._finish_extra(
            DownloadResult(
                url=url,
                ok=True,
                path=Path(path).resolve(),
                title=Path(path).name,
                media_type=MediaType.VIDEO,
            )
        )

    def summary(
        self,
        url: str,
        languages: Sequence[str] = ("en",),
        auto: bool = True,
        max_sentences: int = 5,
        chapter_interval: float = 60.0,
        output_dir: Optional[Union[str, Path]] = None,
    ) -> DownloadResult:
        """Summarize a video from its subtitles and build a chapter list."""
        sub = self.subtitles(url, languages=languages, fmt="srt", auto=auto, output_dir=output_dir)
        if not sub.ok or sub.path is None:
            return DownloadResult(
                url=url,
                ok=False,
                title=sub.title,
                error=sub.error or "Subtitle download failed.",
                hint=sub.hint,
                media_type=MediaType.SUBTITLES,
            )
        try:
            text = Path(sub.path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return self._finish_extra(
                DownloadResult(url=url, ok=False, title=sub.title, error=str(exc), media_type=MediaType.SUBTITLES)
            )
        summary = summarize_text(text, max_sentences=max_sentences)
        chapters = build_chapters(text, interval_seconds=chapter_interval)
        summary_path = Path(sub.path).with_suffix(".summary.txt")
        chapters_path = Path(sub.path).with_suffix(".chapters.txt")
        summary_path.write_text(summary + "\n", encoding="utf-8")
        chapters_path.write_text(chapters_to_text(chapters) + "\n", encoding="utf-8")
        result = DownloadResult(
            url=url,
            ok=True,
            path=summary_path,
            title=sub.title,
            media_type=MediaType.SUBTITLES,
            info={
                "summary": summary,
                "chapters": chapters,
                "summary_path": str(summary_path),
                "chapters_path": str(chapters_path),
            },
        )
        return self._finish_extra(result)

    def suggest(self, url: str) -> Dict[str, Any]:
        """Suggest a title, description and tags for a URL (no download)."""
        return suggest_title_description(self.info(url))

    def search_history(
        self, query: str, limit: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """Search saved history by URL, title, path or error text."""
        needle = str(query or "").strip().lower()
        entries = self.history()
        if needle:
            entries = [
                item
                for item in entries
                if any(
                    needle in str(item.get(key) or "").lower()
                    for key in ("url", "title", "path", "error")
                )
            ]
        if limit is not None and limit >= 0:
            entries = entries[: int(limit)]
        return entries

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
        self._pause_event.clear()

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
