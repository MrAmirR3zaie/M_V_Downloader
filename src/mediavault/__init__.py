"""MediaVault: download, manage, convert and sync media with yt-dlp and ffmpeg."""

from __future__ import annotations

from ._branding import (
    AUTHOR,
    COPYRIGHT,
    GITHUB_URL,
    LICENSE_NAME,
    PACKAGE_NAME,
    verify_branding,
)
from .aio import AsyncMVDownloader
from .analytics import Analytics
from .auth import AuthError, AuthManager
from .autostart import (
    autostart_status,
    disable_autostart,
    enable_autostart,
    is_autostart_enabled,
)
from .backup import BackupManager, BackupScheduler
from .chunks import download_in_chunks
from .cloud import (
    CloudBackup,
    DropboxProvider,
    GoogleDriveProvider,
    S3Provider,
    WebDAVProvider,
)
from .completion import completion_script
from .config import (
    Config,
    export_config,
    import_config,
    redact_config,
)
from .crypto import (
    crypto_available,
    decrypt_archive,
    decrypt_file,
    encrypt_archive,
    encrypt_file,
    is_encrypted_file,
)
from .db import Database, open_database
from .direct import DirectDownloader, RecoveryManager
from .downloader import MVDownloader
from .events import Event, EventBus, EventType
from .exceptions import (
    BrandingError,
    CloudError,
    CloudUnavailableError,
    ConfigError,
    CryptoUnavailableError,
    DownloadError,
    FFmpegNotFoundError,
    MVDError,
    UnsupportedFormatError,
    hint_for_error,
)
from .extractors import ExtractorRegistry, MediaInfo, extract_with_ytdlp
from .extras import fetch_lyrics, save_lyrics, transcribe_audio, write_transcript
from .health import collect_issue_body, health_check, report_issue_url
from .library import MediaLibrary, probe_media
from .i18n import (
    available_languages,
    load_catalog_dir,
    register_language,
    tr,
)
from .metadata import detect_audio_format, write_metadata
from .mediapro import (
    ConversionQueue,
    ThumbnailGenerator,
    analyze_silence,
    detect_scenes,
    remove_watermark,
    smart_compress,
    split_scenes,
)
from .models import DownloadResult, MediaType
from .notify import notify
from .output import MultiTerminalProgress, colorize, render_table
from .player import MediaPlayer, build_play_command
from .plugins import PluginManager
from .presets import apply_preset, batch_convert, list_presets, save_preset
from .progress import TerminalProgress, progress_line
from .quality import (
    PROFILES,
    delete_preset,
    get_profile,
    load_presets,
    profile_names,
    resolve_profile,
    save_preset as save_quality_preset,
    select_format,
)
from .queue import DownloadQueue, default_queue_path
from .retry import RetryPolicy, backoff_delays, classify_error, is_transient_error, retry_call
from .rss import Feed, FeedItem, FeedManager, FeedStore, parse_feed
from .scheduler import DownloadScheduler, describe_windows, parse_windows
from .storage import (
    check_free_space,
    cleanup,
    disk_usage,
    file_hash,
    find_duplicates,
    find_large_files,
    find_partial_files,
    find_temp_files,
    report as storage_report,
)
from .subtitles import (
    TranslationMemory,
    batch_convert_subtitles,
    clean_srt,
    convert_subtitle_file,
    convert_subtitle_text,
    detect_language,
    detect_subtitle_format,
    resync_subtitle_file,
    search_subtitles,
    shift_srt,
    translate_srt,
    translate_srt_file,
    translate_text,
)
from .suggest import suggest_title_description
from .summarize import build_chapters, summarize_text
from .sync import Scheduler, SyncManager
from .torrent import TorrentEngine, torrent_available
from .updater import (
    check_for_update,
    check_mediavault_update,
    ensure_ffmpeg,
    update_mediavault,
    update_ytdlp,
)
from .utils import (
    check_ffmpeg,
    find_ffmpeg,
    format_bytes,
    format_duration,
    is_supported_url,
    parse_time,
)
from .vault import CookieVault, default_vault_path
from .webhook import WebhookSender, sign_body, verify_signature
from .workers import WorkerClient, WorkerQueue, register_worker

__version__ = "3.0.1"

# Stop the package when the author identity was edited out.
verify_branding(raise_on_error=True)

__all__ = [
    "AUTHOR",
    "Analytics",
    "AsyncMVDownloader",
    "AuthError",
    "AuthManager",
    "BackupManager",
    "BackupScheduler",
    "ConversionQueue",
    "Database",
    "DirectDownloader",
    "DownloadScheduler",
    "ExtractorRegistry",
    "MediaInfo",
    "MediaLibrary",
    "MediaPlayer",
    "RecoveryManager",
    "ThumbnailGenerator",
    "TorrentEngine",
    "WorkerClient",
    "WorkerQueue",
    "analyze_silence",
    "build_play_command",
    "describe_windows",
    "detect_scenes",
    "extract_with_ytdlp",
    "open_database",
    "parse_windows",
    "probe_media",
    "register_worker",
    "remove_watermark",
    "smart_compress",
    "split_scenes",
    "torrent_available",
    "COPYRIGHT",
    "CloudBackup",
    "CloudError",
    "CloudUnavailableError",
    "Config",
    "ConfigError",
    "CookieVault",
    "CryptoUnavailableError",
    "DownloadError",
    "DownloadQueue",
    "DownloadResult",
    "DropboxProvider",
    "Event",
    "EventBus",
    "EventType",
    "FFmpegNotFoundError",
    "Feed",
    "FeedItem",
    "FeedManager",
    "FeedStore",
    "GITHUB_URL",
    "GoogleDriveProvider",
    "LICENSE_NAME",
    "MVDError",
    "MVDownloader",
    "MediaType",
    "MultiTerminalProgress",
    "PACKAGE_NAME",
    "PROFILES",
    "PluginManager",
    "RetryPolicy",
    "S3Provider",
    "Scheduler",
    "SyncManager",
    "TerminalProgress",
    "TranslationMemory",
    "UnsupportedFormatError",
    "WebDAVProvider",
    "WebhookSender",
    "apply_preset",
    "autostart_status",
    "available_languages",
    "backoff_delays",
    "batch_convert",
    "batch_convert_subtitles",
    "build_chapters",
    "check_ffmpeg",
    "check_for_update",
    "check_free_space",
    "check_mediavault_update",
    "classify_error",
    "clean_srt",
    "cleanup",
    "collect_issue_body",
    "colorize",
    "completion_script",
    "convert_subtitle_file",
    "convert_subtitle_text",
    "crypto_available",
    "decrypt_archive",
    "decrypt_file",
    "default_queue_path",
    "default_vault_path",
    "delete_preset",
    "detect_audio_format",
    "detect_language",
    "detect_subtitle_format",
    "disable_autostart",
    "disk_usage",
    "download_in_chunks",
    "enable_autostart",
    "encrypt_archive",
    "encrypt_file",
    "ensure_ffmpeg",
    "export_config",
    "fetch_lyrics",
    "file_hash",
    "find_duplicates",
    "find_ffmpeg",
    "find_large_files",
    "find_partial_files",
    "find_temp_files",
    "format_bytes",
    "format_duration",
    "get_profile",
    "health_check",
    "hint_for_error",
    "import_config",
    "is_autostart_enabled",
    "is_encrypted_file",
    "is_supported_url",
    "is_transient_error",
    "list_presets",
    "load_catalog_dir",
    "load_presets",
    "notify",
    "parse_feed",
    "parse_time",
    "profile_names",
    "progress_line",
    "redact_config",
    "register_language",
    "render_table",
    "report_issue_url",
    "resolve_profile",
    "resync_subtitle_file",
    "retry_call",
    "save_lyrics",
    "save_preset",
    "save_quality_preset",
    "search_subtitles",
    "select_format",
    "shift_srt",
    "sign_body",
    "storage_report",
    "suggest_title_description",
    "summarize_text",
    "tr",
    "translate_srt",
    "translate_srt_file",
    "translate_text",
    "transcribe_audio",
    "update_mediavault",
    "update_ytdlp",
    "verify_branding",
    "verify_signature",
    "write_metadata",
    "write_transcript",
    "__version__",
]
