"""Command line interface for MediaVault."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import __version__
from . import ffmpeg_tools
from .completion import completion_script
from .config import Config, DEFAULTS, default_config_path
from .output import MultiTerminalProgress, colorize, render_table, status_color
from .downloader import MVDownloader
from .exceptions import MVDError, hint_for_error
from .i18n import tr
from .models import MediaType
from .plugins import PluginManager
from .progress import TerminalProgress
from .queue import DownloadQueue, default_queue_path
from .server import serve
from .summarize import chapters_to_text
from .updater import ensure_ffmpeg, installed_ytdlp_version, update_ytdlp
from .utils import (
    check_ffmpeg,
    find_ffmpeg,
    format_bytes,
    parse_headers,
    parse_languages,
    parse_time,
    scan_partial_files,
)


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-o", "--output-dir", help="Directory for downloaded files.")
    parser.add_argument("--proxy", help="Proxy URL, e.g. socks5://host:port.")
    parser.add_argument("--proxies", help="Comma separated proxy list (used in turn).")
    parser.add_argument("--user-agents", help="Comma separated User-Agent list (used in turn).")
    parser.add_argument("--retries", type=int, help="Number of retries (default: 3).")
    parser.add_argument("--rate-limit", help="Speed limit, e.g. 1M for 1 MB/s.")
    parser.add_argument("--cookies-from-browser", help="Load cookies from a browser.")
    parser.add_argument("--cookiefile", help="Path of a Netscape cookie file.")
    parser.add_argument("--concurrent-fragments", type=int, help="Parallel fragment downloads.")
    parser.add_argument("--ffmpeg-location", help="Path of the ffmpeg binary.")
    parser.add_argument("--download-archive", help="File to record finished downloads.")
    parser.add_argument("--history-file", help="JSON lines file for download history.")
    parser.add_argument("--user-agent", help="HTTP User-Agent.")
    parser.add_argument(
        "-H", "--header", action="append", default=[], metavar="KEY:VALUE",
        help="Extra HTTP header (repeatable).",
    )
    parser.add_argument("--socket-timeout", type=float, help="Network timeout in seconds.")
    parser.add_argument("--max-filesize", type=int, help="Skip files larger than this many bytes.")
    parser.add_argument("--convert-to", metavar="EXT", help="Convert the result, e.g. mp3 or mp4.")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be downloaded.")
    parser.add_argument("--no-resume", action="store_true", help="Do not continue partial files.")
    parser.add_argument("--no-progress", action="store_true", help="Hide the progress bar.")
    parser.add_argument("--notify-system", action="store_true", help="Desktop notification when done.")
    parser.add_argument("--telegram", metavar="TOKEN:CHAT_ID", help="Send a Telegram message when done.")
    parser.add_argument("--no-overwrites", action="store_true", help="Never overwrite files.")
    parser.add_argument("--restrict-filenames", action="store_true", help="ASCII file names only.")
    parser.add_argument("--no-playlist", action="store_true", help="Download only one item.")
    parser.add_argument("--config-file", help="Use a custom config file.")
    parser.add_argument("--no-config", action="store_true", help="Ignore the config file.")
    parser.add_argument("-q", "--quiet", action="store_true", help="Show no progress output.")
    parser.add_argument("-v", "--verbose", action="store_true", help="Show debug messages.")
    parser.add_argument("--json", action="store_true", help="Print results as JSON.")
    parser.add_argument("--webhook", help="Send download events to this webhook URL.")
    parser.add_argument(
        "--webhook-secret", help="Secret for the webhook signature (or set MVD_WEBHOOK_SECRET)."
    )
    parser.add_argument(
        "--quality-profile",
        help="Smart quality: best, compatible, smallest, iphone, android, tablet, desktop, audio_only or a saved preset.",
    )


def _add_playlist_filters(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--items", help="Playlist range, e.g. 1:5 or 1,3,7.")
    parser.add_argument("--match-title", help="Only download titles that match this regex.")
    parser.add_argument("--min-duration", type=float, help="Skip items shorter than this (seconds).")
    parser.add_argument("--max-duration", type=float, help="Skip items longer than this (seconds).")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mediavault",
        description="Download music, video, audio and subtitles with yt-dlp.",
    )
    parser.add_argument("--lang", choices=["en", "fa"], help="CLI message language.")
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__} (author: MrAmirRezaie, https://github.com/MrAmirR3zaie)",
    )
    sub = parser.add_subparsers(dest="command")

    music = sub.add_parser("music", help="Download a track as audio.")
    music.add_argument("urls", nargs="+")
    music.add_argument("-f", "--format", help="Audio format (default: mp3).")
    music.add_argument("--audio-quality", help="Audio quality (default: 320).")
    music.add_argument("--no-metadata", action="store_true", help="Do not write tags.")
    music.add_argument("-t", "--filename", help="Output file name template.")
    music.add_argument("-j", "--jobs", type=int, default=1, help="Parallel downloads.")
    _add_common_options(music)

    video = sub.add_parser("video", help="Download a video.")
    video.add_argument("urls", nargs="+")
    video.add_argument("-r", "--quality", help="Max height, e.g. 1080, or best.")
    video.add_argument("-f", "--format", help="Container format (default: mp4).")
    video.add_argument("--codec", help="Video codec prefix, e.g. h264.")
    video.add_argument("--framerate", help="Maximum fps, e.g. 30.")
    video.add_argument("--embed-subs", action="store_true", help="Embed subtitles in the video.")
    video.add_argument("--sub-langs", default="en", help="Comma separated subtitle languages.")
    video.add_argument("--embed-thumbnail", action="store_true", help="Embed cover art.")
    video.add_argument("--write-thumbnail", action="store_true", help="Save cover art as a file.")
    video.add_argument("--write-info-json", action="store_true", help="Save metadata as JSON.")
    video.add_argument(
        "--sponsorblock", nargs="?", const="default", default=None,
        help="Remove sponsor segments. Optional comma list of categories.",
    )
    video.add_argument("-t", "--filename", help="Output file name template.")
    video.add_argument("-j", "--jobs", type=int, default=1, help="Parallel downloads.")
    _add_playlist_filters(video)
    _add_common_options(video)

    playlist = sub.add_parser("playlist", help="Download a playlist.")
    playlist.add_argument("url")
    playlist.add_argument("-f", "--format", help="Audio format (default: mp3).")
    playlist.add_argument("--audio-quality", default=None)
    playlist.add_argument("--no-metadata", action="store_true")
    _add_playlist_filters(playlist)
    _add_common_options(playlist)

    channel = sub.add_parser("channel", help="Download videos of a channel.")
    channel.add_argument("url")
    channel.add_argument("-t", "--type", choices=["video", "music", "audio"], default="video")
    channel.add_argument("-f", "--format", help="Output format.")
    channel.add_argument("-r", "--quality", help="Video quality (default: best).")
    channel.add_argument("--no-metadata", action="store_true")
    _add_playlist_filters(channel)
    _add_common_options(channel)

    subs = sub.add_parser("subtitles", help="Download subtitles only.")
    subs.add_argument("url")
    subs.add_argument("-l", "--languages", help="Comma separated languages.")
    subs.add_argument("-f", "--format", help="Subtitle format (default: srt).")
    subs.add_argument("--no-auto", action="store_true", help="Skip auto-generated subtitles.")
    _add_common_options(subs)

    translate_subs = sub.add_parser("translate-subs", help="Download and translate subtitles.")
    translate_subs.add_argument("url")
    translate_subs.add_argument("-l", "--languages", default="en", help="Source subtitle languages.")
    translate_subs.add_argument("--to", required=True, help="Target language code, e.g. fa.")
    translate_subs.add_argument("--from", dest="src_lang", default="auto", help="Source language.")
    translate_subs.add_argument("--sub-format", default="srt", help="Subtitle format (default: srt).")
    translate_subs.add_argument("--output", help="Output file path.")
    _add_common_options(translate_subs)

    preview = sub.add_parser("preview", help="Download the start of a video.")
    preview.add_argument("url")
    preview.add_argument("-d", "--duration", type=int, default=10, help="Seconds to download.")
    preview.add_argument("-r", "--quality", default="best")
    _add_common_options(preview)

    clip = sub.add_parser("clip", help="Download a time range of a video.")
    clip.add_argument("url")
    clip.add_argument("--start", default="0", help="Start time, e.g. 90 or 1:30.")
    clip.add_argument("--end", help="End time, e.g. 120 or 2:00.")
    clip.add_argument("-r", "--quality", default="best")
    clip.add_argument("-f", "--format", default="mp4")
    clip.add_argument("--codec")
    clip.add_argument("--framerate")
    clip.add_argument("-t", "--filename", help="Output file name template.")
    _add_common_options(clip)

    gif = sub.add_parser("gif", help="Download a part of a video as an animated GIF.")
    gif.add_argument("url")
    gif.add_argument("--start", default="0", help="Start time, e.g. 5 or 0:05.")
    gif.add_argument("-d", "--duration", type=float, default=5, help="Length in seconds.")
    gif.add_argument("--width", type=int, default=480, help="GIF width in pixels.")
    gif.add_argument("--fps", type=int, default=12, help="Frames per second.")
    gif.add_argument("-r", "--quality", default="best")
    _add_common_options(gif)

    live = sub.add_parser("live", help="Record a live stream from the start.")
    live.add_argument("url")
    live.add_argument("-d", "--duration", type=int, help="Stop after this many seconds.")
    _add_common_options(live)

    chapters = sub.add_parser("chapters", help="Split a video by chapters.")
    chapters.add_argument("url")
    chapters.add_argument("-r", "--quality", default="best")
    chapters.add_argument("-f", "--format", default="mp4")
    _add_common_options(chapters)

    thumb = sub.add_parser("thumbnail", help="Download the cover image of a video.")
    thumb.add_argument("url")
    thumb.add_argument("--all", action="store_true", dest="all_thumbnails",
                       help="Save all available thumbnails.")
    thumb.add_argument("--convert", help="Convert to jpg, png or webp.")
    _add_common_options(thumb)

    search = sub.add_parser("search", help="Search YouTube.")
    search.add_argument("query", nargs="+")
    search.add_argument("-n", "--limit", type=int, default=10, help="Number of results.")
    _add_common_options(search)

    formats = sub.add_parser("formats", help="List available formats for a URL.")
    formats.add_argument("url")
    _add_common_options(formats)

    lyrics = sub.add_parser("lyrics", help="Find lyrics for a URL and save a .lrc file.")
    lyrics.add_argument("url")
    lyrics.add_argument("--no-save", action="store_true", help="Do not write a file.")
    _add_common_options(lyrics)

    comments = sub.add_parser("comments", help="Show comments of a URL.")
    comments.add_argument("url")
    comments.add_argument("-n", "--limit", type=int, default=20, help="Number of comments.")
    _add_common_options(comments)

    transcript = sub.add_parser("transcript", help="Turn speech in a URL into text (Whisper).")
    transcript.add_argument("url")
    transcript.add_argument("--model", default="base", help="Whisper model size (default: base).")
    transcript.add_argument("-l", "--language", help="Spoken language, e.g. en or fa.")
    transcript.add_argument("--format", choices=["txt", "srt"], default="txt")
    _add_common_options(transcript)

    batch = sub.add_parser("batch", help="Download many URLs from a file or arguments.")
    batch.add_argument("urls", nargs="*")
    batch.add_argument("-a", "--batch-file", help="Text file with one URL per line.")
    batch.add_argument("-t", "--type", choices=["music", "video", "audio"], default="video")
    batch.add_argument("-f", "--format", default=None, help="Output format.")
    batch.add_argument("-r", "--quality", default=None, help="Video quality.")
    batch.add_argument("-j", "--jobs", type=int, default=1, help="Parallel downloads.")
    _add_common_options(batch)

    queue = sub.add_parser("queue", help="Manage the download queue.")
    queue.add_argument(
        "action",
        choices=["add", "list", "run", "clear", "remove", "retry", "path", "partial"],
        nargs="?", default="list",
    )
    queue.add_argument("urls", nargs="*", help="URLs for 'queue add'.")
    queue.add_argument("--file", help="Queue file path (default: from config).")
    queue.add_argument("-t", "--type", choices=["music", "video", "audio", "playlist"], default="video")
    queue.add_argument("-f", "--format", help="Output format for 'add'.")
    queue.add_argument("-r", "--quality", help="Quality for 'add'.")
    queue.add_argument("--priority", type=int, default=0, help="Higher runs first (default: 0).")
    queue.add_argument("--at", help="Run after this time: YYYY-MM-DD HH:MM:SS")
    queue.add_argument("--no-metadata", action="store_true")
    queue.add_argument("-n", "--limit", type=int, help="Run at most N pending jobs.")
    queue.add_argument("--retry-failed", action="store_true", help="Retry failed jobs in 'run'.")
    queue.add_argument("--all", action="store_true", help="With 'clear', also remove pending jobs.")
    queue.add_argument("--id", help="Job id for 'remove'.")
    queue.add_argument("-j", "--jobs", type=int, default=None, help="Parallel jobs for 'run' (default: from config).")
    queue.add_argument("--max-attempts", type=int, default=None, help="Try a failed job this many times in one 'run'.")
    queue.add_argument("--window", help="Only run inside this time range, e.g. 23:00-06:00.")
    queue.add_argument("--shutdown", action="store_true", help="Turn off the computer when the queue finishes.")
    _add_common_options(queue)

    edit = sub.add_parser("edit", help="Edit a local media file with ffmpeg.")
    edit.add_argument(
        "action",
        choices=[
            "speed", "crop", "watermark", "loudnorm", "remove-audio", "extract-audio",
            "merge-audio", "split-audio", "gif", "burn-subs", "remove-silence",
            "resize-image", "add-text", "resize-video", "rotate-video", "compress",
            "cut", "aspect", "fade", "social", "convert-codec", "detect-silence",
        ],
    )
    edit.add_argument("src")
    edit.add_argument("dst", nargs="?")
    edit.add_argument("--factor", type=float, default=2.0, help="Speed factor (speed).")
    edit.add_argument("--width", type=int, default=None, help="Crop/GIF/image/video width.")
    edit.add_argument("--height", type=int, default=None, help="Crop/image/video height.")
    edit.add_argument("--x", default="center", help="Crop x position.")
    edit.add_argument("--y", default="center", help="Crop y position.")
    edit.add_argument("--image", help="Watermark image path.")
    edit.add_argument("--position", default="bottom-right", help="Watermark position.")
    edit.add_argument("--margin", type=int, default=10, help="Watermark margin.")
    edit.add_argument("--opacity", type=float, default=1.0, help="Watermark opacity 0-1.")
    edit.add_argument("--target-lufs", type=float, default=-16.0, help="Loudness target.")
    edit.add_argument("--audio", help="Audio file path for merge-audio.")
    edit.add_argument("--no-replace", action="store_true", help="Mix audio instead of replacing.")
    edit.add_argument("--shortest", action="store_true", help="Stop at the shorter stream.")
    edit.add_argument("--segment", type=int, default=1800, help="Split length in seconds.")
    edit.add_argument("--start", default="0", help="Start time (GIF or text).")
    edit.add_argument("--end", help="End time (text).")
    edit.add_argument("--duration", type=float, default=5, help="GIF duration in seconds.")
    edit.add_argument("--fps", type=int, default=12, help="GIF frames per second.")
    edit.add_argument("--subs", help="Subtitle file path (burn-subs).")
    edit.add_argument("--style", help="Subtitle style, e.g. FontSize=24 (burn-subs).")
    edit.add_argument("--threshold", type=float, default=-35.0, help="Silence threshold in dB.")
    edit.add_argument("--min-silence", type=float, default=0.5, help="Minimum silence length.")
    edit.add_argument("--quality", type=int, default=85, help="Image quality 1-100.")
    edit.add_argument("--text", help="Text to draw (add-text).")
    edit.add_argument("--font", help="Font file path (add-text).")
    edit.add_argument("--color", default="white", help="Text color (add-text).")
    edit.add_argument("--font-size", type=int, default=36, help="Text size (add-text).")
    edit.add_argument("--no-fade", action="store_true", help="No fade-in for text.")
    edit.add_argument("--angle", type=int, default=90, help="Rotation: 90, 180 or 270.")
    edit.add_argument("--no-keep-aspect", action="store_true", help="Do not keep aspect ratio.")
    edit.add_argument("--crf", type=int, default=28, help="Compression quality 0-51 (lower is better).")
    edit.add_argument("--preset", default="medium", help="x264 preset (compress).")
    edit.add_argument("--gpu", nargs="?", const="auto", default=None, help="Use a hardware encoder.")
    edit.add_argument("--segments", help="Time ranges for cut, e.g. 0-10,20-30.")
    edit.add_argument("--remove", action="store_true", help="With cut: remove these ranges instead of keeping them.")
    edit.add_argument("--ratio", default="16:9", help="Aspect ratio, e.g. 16:9 or 9:16.")
    edit.add_argument("--mode", choices=["pad", "crop"], default="pad", help="Aspect ratio mode.")
    edit.add_argument("--fade-in", type=float, default=1.0, help="Fade-in seconds.")
    edit.add_argument("--fade-out", type=float, default=1.0, help="Fade-out seconds.")
    edit.add_argument("--platform", default="tiktok", help="Social platform: tiktok, instagram, youtube, shorts.")
    edit.add_argument("--video-codec", default="libx264", help="Video encoder for convert-codec.")
    edit.add_argument("--audio-codec", default="aac", help="Audio encoder for convert-codec.")
    edit.add_argument("--watermark-scale", type=float, default=None, help="Scale the watermark image.")
    _add_common_options(edit)

    summarize = sub.add_parser("summarize", help="Summarize a video from its subtitles.")
    summarize.add_argument("url")
    summarize.add_argument("-l", "--languages", help="Subtitle languages (default: en).")
    summarize.add_argument("--no-auto", action="store_true", help="Skip auto subtitles.")
    summarize.add_argument("--max-sentences", type=int, default=5, help="Summary length.")
    summarize.add_argument("--chapter-interval", type=float, default=60, help="Chapter length (s).")
    _add_common_options(summarize)

    suggest = sub.add_parser("suggest", help="Suggest a title, description and tags.")
    suggest.add_argument("url")
    _add_common_options(suggest)

    search_subs = sub.add_parser("search-subs", help="Search text inside subtitle files.")
    search_subs.add_argument("query")
    search_subs.add_argument("-d", "--directory", default=".", help="Folder to search (default: .).")
    search_subs.add_argument("-n", "--limit", type=int, default=50, help="Maximum matches.")
    search_subs.add_argument("--json", action="store_true", help="Print results as JSON.")

    chunks = sub.add_parser("chunks", help="Download a direct link in parallel parts over proxies.")
    chunks.add_argument("url")
    chunks.add_argument("--output-file", help="Output file path.")
    chunks.add_argument("--parts", type=int, default=4, help="Number of parts (default: 4).")
    _add_common_options(chunks)

    concat = sub.add_parser("concat", help="Join media files with the same codecs.")
    concat.add_argument("output", help="Output file path.")
    concat.add_argument("inputs", nargs="+", help="Input files in order.")
    concat.add_argument("--ffmpeg-location", help="Path of the ffmpeg binary.")

    pick = sub.add_parser("pick", help="List formats and choose one interactively.")
    pick.add_argument("url")
    pick.add_argument("-t", "--type", choices=["video", "music"], default="video")
    pick.add_argument("-f", "--format", help="Output container or audio format.")
    _add_common_options(pick)

    completion = sub.add_parser("completion", help="Print a shell completion script.")
    completion.add_argument("shell", nargs="?", choices=["bash", "zsh", "fish"], help="Shell name.")

    vault = sub.add_parser("vault", help="Store cookie files encrypted.")
    vault.add_argument("action", choices=["save", "export", "list", "remove"], nargs="?", default="list")
    vault.add_argument("name", nargs="?", help="Vault entry name.")
    vault.add_argument("file", nargs="?", help="Cookie file for 'save'.")
    vault.add_argument("--out", help="Destination for 'export'.")
    vault.add_argument("--vault-file", help="Vault file path.")
    vault.add_argument("--password", help="Vault password (or set MVD_VAULT_PASSWORD).")

    health = sub.add_parser("health", help="Check the installation and dependencies.")
    health.add_argument("--network", action="store_true", help="Also check the network.")
    health.add_argument("--json", action="store_true", help="Print results as JSON.")

    report_issue = sub.add_parser("report-issue", help="Make a prefilled GitHub issue link.")
    report_issue.add_argument("title", nargs="?", default="Problem", help="Issue title.")
    report_issue.add_argument("--error", help="Error message.")
    report_issue.add_argument("--base-url", help="Issue URL base.")
    report_issue.add_argument("--json", action="store_true", help="Print URL and body as JSON.")

    history = sub.add_parser("history", help="Show saved download history.")
    history.add_argument("--file", help="History file (default: from config).")
    history.add_argument("-n", "--limit", type=int, default=20, help="Number of entries.")
    history.add_argument("--search", help="Filter entries by text.")
    history.add_argument("--json", action="store_true", help="Print results as JSON.")

    info = sub.add_parser("info", help="Show metadata for a URL.")
    info.add_argument("url")
    _add_common_options(info)

    config = sub.add_parser("config", help="Show, change, export or import saved settings.")
    config.add_argument(
        "action", choices=["show", "set", "get", "reset", "export", "import"], nargs="?", default="show"
    )
    config.add_argument("key", nargs="?")
    config.add_argument("value", nargs="?")
    config.add_argument("--config-file", help="Use a custom config file.")
    config.add_argument("--out", help="Destination for 'config export'.")
    config.add_argument("--in", dest="infile", help="File for 'config import'.")
    config.add_argument("--include-secrets", action="store_true", help="With export: include secrets.")

    plugins = sub.add_parser("plugins", help="List loaded plugins.")
    plugins.add_argument("--dir", help="Plugin folder (default: from config).")

    update = sub.add_parser("update", help="Update yt-dlp, MediaVault or install ffmpeg.")
    update.add_argument("--check", action="store_true", help="Only compare versions with PyPI.")
    update.add_argument("--ffmpeg", action="store_true", help="Install a local ffmpeg build.")
    update.add_argument("--app", action="store_true", help="Update MediaVault itself (keeps your settings).")
    update.add_argument("--app-version", help="Install this MediaVault version.")

    gui = sub.add_parser("gui", help="Open the desktop window.")

    server = sub.add_parser("serve", help="Start the local web page and REST API.")
    server.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1).")
    server.add_argument("--port", type=int, default=8765, help="Port (default: 8765).")
    server.add_argument("--api-key", help="Require this API key (or set MVD_API_KEY).")
    server.add_argument("--api-rate-limit", type=int, default=0, help="Requests per minute per address (0 = off).")
    server.add_argument("--db", help="SQLite database path (default: app data folder).")
    server.add_argument("--no-db", action="store_true", help="Do not use SQLite (legacy JSON files only).")
    server.add_argument("--scheduler", action="store_true", help="Run the time-window download scheduler.")
    _add_common_options(server)

    doctor = sub.add_parser("doctor", help="Show environment and dependency status.")

    sub.add_parser("menu", help="Start the interactive menu.")

    _add_extended_parsers(sub)
    from .cli_ext import add_phase2_parsers

    add_phase2_parsers(sub)
    return parser


def _add_extended_parsers(sub: Any) -> None:
    sync = sub.add_parser("sync", help="Sync playlists and channels: download only new items.")
    sync.add_argument(
        "action", choices=["add", "list", "remove", "run", "due", "history", "start"], nargs="?", default="list"
    )
    sync.add_argument("urls", nargs="*")
    sync.add_argument("--id", help="Sync job id.")
    sync.add_argument("--kind", choices=["playlist", "channel"], default="playlist")
    sync.add_argument("--name", help="A name for this job.")
    sync.add_argument("-t", "--type", choices=["music", "video", "audio"], default="music")
    sync.add_argument("-f", "--format")
    sync.add_argument("-r", "--quality")
    sync.add_argument("--interval", type=int, default=None, help="Minutes between syncs.")
    sync.add_argument("--file", help="Sync jobs file.")
    sync.add_argument("-n", "--limit", type=int, help="Check only the newest N entries.")
    sync.add_argument("--no-download", action="store_true", help="List new items without downloading.")
    sync.add_argument("--poll", type=float, default=30.0, help="Seconds between scheduler checks.")
    sync.add_argument("--once", action="store_true", help="With start: run one scheduler round and exit.")
    _add_common_options(sync)

    rss = sub.add_parser("rss", help="Subscribe to RSS/podcast feeds and download new episodes.")
    rss.add_argument(
        "action", choices=["add", "list", "remove", "check", "due", "history", "start"], nargs="?", default="list"
    )
    rss.add_argument("urls", nargs="*")
    rss.add_argument("--id", help="Feed id.")
    rss.add_argument("--dir", help="Output folder for this feed.")
    rss.add_argument("--interval", type=int, default=60, help="Minutes between feed checks.")
    rss.add_argument("-t", "--type", choices=["audio", "video"], default="audio")
    rss.add_argument("--file", help="Feeds file.")
    rss.add_argument("-n", "--limit", type=int, help="Download at most N new items per feed.")
    rss.add_argument("--no-download", action="store_true", help="Only list new episodes.")
    rss.add_argument("--poll", type=float, default=60.0, help="Seconds between scheduler checks.")
    rss.add_argument("--once", action="store_true", help="With start: run one scheduler round and exit.")
    _add_common_options(rss)

    storage = sub.add_parser("storage", help="Inspect disk usage, duplicates and temporary files.")
    storage.add_argument(
        "action", choices=["report", "duplicates", "large", "temp", "cleanup"], nargs="?", default="report"
    )
    storage.add_argument("path", nargs="?", default=".", help="Folder to inspect (default: .).")
    storage.add_argument("--min-size", type=float, default=None, help="Minimum size in MB.")
    storage.add_argument("--older-than", type=float, default=None, help="Only files older than this many hours.")
    storage.add_argument("--partial", action="store_true", help="With cleanup: also remove .part files.")
    storage.add_argument("--yes", action="store_true", help="Really delete files (without it cleanup is a preview).")
    storage.add_argument("--json", action="store_true")
    storage.add_argument("--config-file", help="Use a custom config file.")

    backup = sub.add_parser("backup", help="Back up downloaded files to cloud storage.")
    backup.add_argument("action", choices=["run", "list", "history", "providers"], nargs="?", default="run")
    backup.add_argument("paths", nargs="*", help="Files or folders to back up (default: output folder).")
    backup.add_argument("--provider", choices=["webdav", "dropbox", "gdrive", "s3"], help="Backup provider.")
    backup.add_argument("--url", help="WebDAV base URL.")
    backup.add_argument("--user", help="WebDAV user name.")
    backup.add_argument("--password-env", default="MVD_BACKUP_PASSWORD", help="Env var that holds the WebDAV password.")
    backup.add_argument("--token-env", default="MVD_CLOUD_TOKEN", help="Env var that holds the Dropbox/Google Drive token.")
    backup.add_argument("--bucket", help="S3 bucket.")
    backup.add_argument("--prefix", default="", help="S3 key prefix.")
    backup.add_argument("--remote-dir", default=None, help="Remote folder.")
    backup.add_argument("--folder-id", help="Google Drive folder id.")
    backup.add_argument("--index", help="Backup index file.")
    backup.add_argument("--extensions", help="Only these extensions, e.g. mp3,mp4.")
    backup.add_argument("--force", action="store_true", help="Upload again even when already backed up.")
    backup.add_argument("--no-verify", action="store_true")
    backup.add_argument("--max-files", type=int)
    backup.add_argument("--json", action="store_true")
    backup.add_argument("--config-file", help="Use a custom config file.")

    for name, text in (("encrypt", "Encrypt a file or folder with AES-GCM."), ("decrypt", "Decrypt a MediaVault encrypted file or folder.")):
        crypt = sub.add_parser(name, help=text)
        crypt.add_argument("path", help="File or folder.")
        crypt.add_argument("-o", "--output", help="Output file or folder.")
        crypt.add_argument("--password-env", default="MVD_ENCRYPTION_PASSWORD", help="Env var that holds the password.")
        crypt.add_argument("--json", action="store_true")

    presets = sub.add_parser("presets", help="List, save or delete conversion presets.")
    presets.add_argument("action", choices=["list", "save", "delete"], nargs="?", default="list")
    presets.add_argument("name", nargs="?")
    presets.add_argument("--ext", help="Output extension, e.g. mp4.")
    presets.add_argument("--args", dest="ffmpeg_args", help="ffmpeg output options, comma separated.")
    presets.add_argument("--description", default="")
    presets.add_argument("--audio-only", action="store_true")
    presets.add_argument("--file", help="Custom presets file.")
    presets.add_argument("--json", action="store_true")

    convert = sub.add_parser("convert", help="Convert files in batch with a saved preset.")
    convert.add_argument("files", nargs="+")
    convert.add_argument("--preset", default="mp3_320")
    convert.add_argument("-o", "--output-dir")
    convert.add_argument("-j", "--jobs", type=int, default=1)
    convert.add_argument("--presets-file")
    convert.add_argument("--ffmpeg-location")
    convert.add_argument("--json", action="store_true")

    subs = sub.add_parser("subs", help="Convert, shift or batch-fix subtitle files.")
    subs.add_argument("action", choices=["convert", "resync", "batch"], nargs="?", default="convert")
    subs.add_argument("files", nargs="+")
    subs.add_argument("--to", default="srt", choices=["srt", "vtt", "ass"])
    subs.add_argument("--offset", type=float, default=0.0, help="Shift time in seconds (negative = earlier).")
    subs.add_argument("-o", "--output-dir")
    subs.add_argument("--json", action="store_true")

    auto = sub.add_parser("autostart", help="Start the desktop app when you sign in.")
    auto.add_argument("action", choices=["enable", "disable", "status"], nargs="?", default="status")
    auto.add_argument("--json", action="store_true")


def _cfg(config: Optional[Config], key: str, default: Any = None) -> Any:
    if config is None:
        return DEFAULTS.get(key, default)
    return config.get(key, default)


def _comma_list(value: Optional[str]) -> List[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _notify_config(args: argparse.Namespace, config: Optional[Config]) -> Optional[Dict[str, Any]]:
    cfg: Dict[str, Any] = {}
    if getattr(args, "notify_system", False) or _cfg(config, "notify_system", False):
        cfg["system"] = True
    token = _cfg(config, "telegram_token")
    chat = _cfg(config, "telegram_chat_id")
    telegram_arg = getattr(args, "telegram", None)
    if telegram_arg:
        if ":" in telegram_arg:
            token, chat = telegram_arg.rsplit(":", 1)
        else:
            raise MVDError("--telegram needs TOKEN:CHAT_ID")
    if token and chat:
        cfg["telegram_token"] = token
        cfg["telegram_chat_id"] = chat
    return cfg or None


def _make_downloader(args: argparse.Namespace, config: Optional[Config]) -> MVDownloader:
    retries = args.retries if getattr(args, "retries", None) is not None else _cfg(config, "retries", 3)
    timeout = (
        args.socket_timeout
        if getattr(args, "socket_timeout", None) is not None
        else _cfg(config, "socket_timeout", 30)
    )
    quiet = bool(getattr(args, "quiet", False))
    show_progress = (
        not quiet
        and not getattr(args, "no_progress", False)
        and not getattr(args, "json", False)
        and bool(_cfg(config, "progress", True))
    )
    jobs = int(getattr(args, "jobs", 1) or 1)
    if show_progress and jobs > 1:
        progress_hook = MultiTerminalProgress(enabled=True).auto_hook()
    elif show_progress:
        progress_hook = TerminalProgress(enabled=True)
    else:
        progress_hook = None

    proxies = _comma_list(getattr(args, "proxies", None)) or list(_cfg(config, "proxies", []) or [])
    user_agents = _comma_list(getattr(args, "user_agents", None)) or list(
        _cfg(config, "user_agents", []) or []
    )
    max_filesize = (
        getattr(args, "max_filesize", None)
        if getattr(args, "max_filesize", None) is not None
        else _cfg(config, "max_filesize")
    )
    plugins_dir = _cfg(config, "plugins_dir")
    plugins = PluginManager(dirs=[plugins_dir]) if plugins_dir else PluginManager()
    webhook_url = getattr(args, "webhook", None) or _cfg(config, "webhook_url")
    webhook: Optional[Dict[str, str]] = None
    if webhook_url:
        webhook = {
            "url": webhook_url,
            "secret": getattr(args, "webhook_secret", None)
            or _cfg(config, "webhook_secret")
            or os.environ.get("MVD_WEBHOOK_SECRET"),
        }
    quality_profile = getattr(args, "quality_profile", None) or _cfg(config, "quality_profile")

    return MVDownloader(
        output_dir=args.output_dir or _cfg(config, "output_dir", "."),
        proxy=args.proxy if getattr(args, "proxy", None) is not None else _cfg(config, "proxy"),
        proxies=proxies,
        user_agents=user_agents,
        retries=int(retries),
        quiet=quiet,
        cookies_from_browser=getattr(args, "cookies_from_browser", None),
        cookiefile=getattr(args, "cookiefile", None),
        rate_limit=getattr(args, "rate_limit", None) or _cfg(config, "rate_limit"),
        concurrent_fragments=getattr(args, "concurrent_fragments", None),
        ffmpeg_location=getattr(args, "ffmpeg_location", None),
        headers=parse_headers(getattr(args, "header", [])),
        user_agent=getattr(args, "user_agent", None),
        download_archive=getattr(args, "download_archive", None) or _cfg(config, "download_archive"),
        history_file=getattr(args, "history_file", None) or _cfg(config, "history_file"),
        no_overwrites=bool(getattr(args, "no_overwrites", False) or _cfg(config, "no_overwrites", False)),
        restrict_filenames=bool(
            getattr(args, "restrict_filenames", False) or _cfg(config, "restrict_filenames", False)
        ),
        socket_timeout=float(timeout) if timeout else None,
        filename_template=getattr(args, "filename", None) or _cfg(config, "filename_template"),
        max_filesize=int(max_filesize) if max_filesize else None,
        dry_run=bool(getattr(args, "dry_run", False)),
        resume=not bool(getattr(args, "no_resume", False)),
        notify=_notify_config(args, config),
        plugins=plugins,
        progress_hook=progress_hook,
        convert_to=getattr(args, "convert_to", None),
        webhook=webhook,
        quality_profile=quality_profile,
        retry_base_delay=float(_cfg(config, "retry_base_delay", 0.5) or 0.5),
        retry_max_delay=float(_cfg(config, "retry_max_delay", 8.0) or 8.0),
    )


def _print_results(results: List[Any], as_json: bool, lang: str = "en") -> int:
    if as_json:
        print(json.dumps([r.as_dict() for r in results], ensure_ascii=False, indent=2))
    else:
        for result in results:
            if result.ok:
                if result.path:
                    print(f"{tr(lang, 'ok')}: {result.path}")
                else:
                    print(f"{tr(lang, 'ok')}: {result.title or result.url} ({tr(lang, 'dry_run')})")
                if result.hint:
                    print(f"  {tr(lang, 'hint')}: {result.hint}", file=sys.stderr)
            else:
                print(
                    f"{tr(lang, 'failed')}: {result.url} - {result.error}",
                    file=sys.stderr,
                )
                if result.hint:
                    print(f"  {tr(lang, 'hint')}: {result.hint}", file=sys.stderr)
    return 0 if all(r.ok for r in results) else 1


def _run_edit(args: argparse.Namespace) -> int:
    location = getattr(args, "ffmpeg_location", None)
    action = args.action
    src = args.src
    dst = args.dst
    if action == "speed":
        out = ffmpeg_tools.change_speed(src, dst or _derived(src, f"_x{args.factor:g}"), args.factor, ffmpeg_location=location)
    elif action == "crop":
        out = ffmpeg_tools.crop_video(
            src, dst or _derived(src, "_crop"), args.width or 640, args.height or 360, args.x, args.y,
            ffmpeg_location=location,
        )
    elif action == "watermark":
        if not args.image:
            raise MVDError("watermark needs --image")
        out = ffmpeg_tools.add_watermark(
            src, args.image, dst or _derived(src, "_wm"), args.position, args.margin,
            args.opacity, ffmpeg_location=location, scale=args.watermark_scale,
        )
    elif action == "loudnorm":
        out = ffmpeg_tools.loudnorm_audio(src, dst, args.target_lufs, ffmpeg_location=location)
    elif action == "remove-audio":
        out = ffmpeg_tools.remove_audio(src, dst or _derived(src, "_video"), ffmpeg_location=location)
    elif action == "extract-audio":
        out = ffmpeg_tools.extract_audio(src, dst or _derived(src, "_audio", ".m4a"), ffmpeg_location=location)
    elif action == "merge-audio":
        if not args.audio:
            raise MVDError("merge-audio needs --audio")
        out = ffmpeg_tools.merge_audio(
            src, args.audio, dst or _derived(src, "_merged"), replace=not args.no_replace,
            shortest=args.shortest, ffmpeg_location=location,
        )
    elif action == "split-audio":
        parts = ffmpeg_tools.split_audio(src, dst or Path(src).parent, args.segment, ffmpeg_location=location)
        for part in parts:
            print(f"{tr(getattr(args, 'lang', 'en'), 'ok')}: {part}")
        return 0 if parts else 1
    elif action == "burn-subs":
        if not args.subs:
            raise MVDError("burn-subs needs --subs FILE")
        out = ffmpeg_tools.burn_subtitles(
            src, args.subs, dst or _derived(src, "_subbed"), args.style, ffmpeg_location=location
        )
    elif action == "remove-silence":
        out = ffmpeg_tools.remove_silence(
            src, dst or _derived(src, "_nosilence"), args.threshold, args.min_silence,
            ffmpeg_location=location,
        )
    elif action == "resize-image":
        out = ffmpeg_tools.convert_image(
            src, dst or _derived(src, "_resized"), args.width, args.height, args.quality,
            ffmpeg_location=location,
        )
    elif action == "add-text":
        if not args.text:
            raise MVDError("add-text needs --text")
        start_s = parse_time(args.start)
        end_s = parse_time(args.end) if args.end else None
        out = ffmpeg_tools.add_text(
            src, dst or _derived(src, "_text"), args.text, position=args.position,
            size=args.font_size, color=args.color, start=start_s, end=end_s,
            fade=not args.no_fade, font=args.font, ffmpeg_location=location,
        )
    elif action == "resize-video":
        out = ffmpeg_tools.resize_video(
            src, dst or _derived(src, "_resized"), args.width, args.height,
            keep_aspect=not args.no_keep_aspect, ffmpeg_location=location,
        )
    elif action == "rotate-video":
        out = ffmpeg_tools.rotate_video(src, dst or _derived(src, "_rotated"), args.angle, ffmpeg_location=location)
    elif action == "compress":
        out = ffmpeg_tools.compress_video(
            src, dst or _derived(src, "_compressed"), args.crf, args.preset,
            gpu=args.gpu, ffmpeg_location=location,
        )
    elif action == "cut":
        if not args.segments:
            raise MVDError("cut needs --segments, e.g. 0-10,20-30")
        segments = []
        for part in str(args.segments).split(","):
            part = part.strip()
            if not part:
                continue
            if "-" not in part:
                raise MVDError("Each segment must look like START-END, e.g. 0-10")
            start_text, end_text = part.rsplit("-", 1) if part.count("-") == 1 else (part.split("-", 1)[0], part.split("-", 1)[1])
            segments.append((start_text, end_text))
        if not segments:
            raise MVDError("cut needs at least one segment")
        out = ffmpeg_tools.cut_segments(
            src, dst or _derived(src, "_cut"), segments,
            mode="remove" if args.remove else "keep", ffmpeg_location=location,
        )
    elif action == "aspect":
        out = ffmpeg_tools.change_aspect_ratio(
            src, dst or _derived(src, "_aspect"), ratio=args.ratio, height=args.height or 1080,
            mode=args.mode, ffmpeg_location=location,
        )
    elif action == "fade":
        out = ffmpeg_tools.fade(
            src, dst or _derived(src, "_fade"), fade_in=args.fade_in, fade_out=args.fade_out,
            ffmpeg_location=location,
        )
    elif action == "social":
        out = ffmpeg_tools.social_preset(
            src, dst or _derived(src, f"_{args.platform}", ".mp4"), args.platform, ffmpeg_location=location
        )
    elif action == "convert-codec":
        out = ffmpeg_tools.convert_codec(
            src, dst or _derived(src, "_codec"), video_codec=args.video_codec,
            audio_codec=args.audio_codec, crf=args.crf, preset=args.preset, ffmpeg_location=location,
        )
    elif action == "detect-silence":
        import json as _json

        ranges = ffmpeg_tools.detect_silence(
            src, threshold_db=args.threshold, min_duration=args.min_silence, ffmpeg_location=location
        )
        if getattr(args, "json", False):
            print(_json.dumps(ranges, indent=2))
        else:
            for item in ranges:
                print(f"{item['start']:8.3f} -> {item['end']:8.3f}  ({item['duration']:.3f}s)")
            if not ranges:
                print("No silence found.")
        return 0
    else:  # gif
        start_s = parse_time(args.start)
        out = ffmpeg_tools.make_gif(
            src, dst or _derived(src, "", ".gif"), start=start_s, duration=args.duration,
            width=args.width or 480, fps=args.fps, ffmpeg_location=location,
        )
    print(f"{tr(getattr(args, 'lang', 'en'), 'ok')}: {out}")
    return 0


def _derived(src: str, suffix: str, ext: Optional[str] = None) -> Path:
    path = Path(src)
    extension = ext if ext is not None else path.suffix
    return path.with_name(f"{path.stem}{suffix}{extension}")


def _run_queue(args: argparse.Namespace, config: Optional[Config], lang: str) -> int:
    queue = DownloadQueue(getattr(args, "file", None) or _cfg(config, "queue_file"))
    action = args.action or "list"
    if action == "path":
        print(queue.path)
        return 0
    if action == "partial":
        directory = getattr(args, "output_dir", None) or _cfg(config, "output_dir", ".")
        files = scan_partial_files(directory)
        if args.json:
            print(json.dumps([{"file": str(p), "bytes": p.stat().st_size} for p in files], indent=2))
        elif not files:
            print("No partial files found.")
        else:
            for path in files:
                print(f"{format_bytes(path.stat().st_size):>10}  {path}")
        return 0
    if action == "add":
        if not args.urls:
            raise MVDError("queue add needs at least one URL")
        media_type = MediaType("music" if args.type == "audio" else args.type)
        kwargs: Dict[str, Any] = {}  # per-job options
        if args.format:
            kwargs["fmt"] = args.format
        if args.quality:
            kwargs["quality"] = args.quality
        if args.output_dir:
            kwargs["output_dir"] = args.output_dir
        if getattr(args, "no_metadata", False):
            kwargs["metadata"] = False
        if getattr(args, "rate_limit", None):
            kwargs["rate_limit"] = args.rate_limit
        added = [
            queue.add(
                url,
                media_type=media_type,
                priority=int(getattr(args, "priority", 0) or 0),
                scheduled_for=getattr(args, "at", None) or None,
                **kwargs,
            )
            for url in args.urls
        ]
        if args.json:
            print(json.dumps(added, ensure_ascii=False, indent=2, default=str))
        else:
            for item in added:
                print(tr(lang, "queue_added", url=item["url"]))
        return 0
    if action == "list":
        items = queue.items()
        if args.json:
            print(json.dumps(items, ensure_ascii=False, indent=2, default=str))
        elif not items:
            print(tr(lang, "queue_empty"))
        else:
            for item in items:
                target = item.get("path") or item.get("error") or ""
                status = str(item.get("status") or "")
                colored = colorize(status.ljust(8), status_color(status == "ok"), sys.stdout)
                when = item.get("scheduled_for") or ""
                priority = int(item.get("priority") or 0)
                extra_text = ""
                if priority:
                    extra_text += f" p={priority}"
                if when:
                    extra_text += f" at={when}"
                print(
                    f"{item.get('id')}  {colored} {item.get('media_type'):<8} "
                    f"{item.get('url')}  {target}{extra_text}"
                )
        return 0
    if action == "clear":
        removed = queue.clear(include_pending=bool(args.all))
        print(f"Removed {removed} job(s).")
        return 0
    if action == "remove":
        if not args.id:
            raise MVDError("queue remove needs --id")
        if queue.remove(args.id):
            print(f"Removed {args.id}.")
            return 0
        print(f"Job not found: {args.id}", file=sys.stderr)
        return 1
    if action == "retry":
        count = queue.retry_failed()
        print(f"Reset {count} failed job(s).")
        return 0
    # run
    from .queue import queue_window_open, shutdown_computer

    window = getattr(args, "window", None) or _cfg(config, "queue_window")
    if window:
        try:
            open_now = queue_window_open(window)
        except ValueError as exc:
            raise MVDError(str(exc)) from exc
        if not open_now:
            print(f"Outside the queue time window ({window}). Nothing was run.")
            return 0
    if args.retry_failed:
        queue.retry_failed()
    if not queue.ordered_pending():
        next_time = queue.next_scheduled()
        if next_time:
            print(f"No jobs are due now. Next scheduled job: {next_time}")
        else:
            print(tr(lang, "queue_empty"))
        return 0
    max_attempts = getattr(args, "max_attempts", None)
    if max_attempts is None:
        max_attempts = _cfg(config, "queue_max_attempts", 1)
    max_attempts = max(1, int(max_attempts or 1))
    jobs = getattr(args, "jobs", None)
    if jobs is None:
        jobs = _cfg(config, "queue_concurrency", 1)
    jobs = max(1, int(jobs or 1))
    if jobs > 1:
        results = queue.run_parallel(
            lambda: _make_downloader(args, config),
            limit=args.limit,
            concurrency=jobs,
            max_attempts=max_attempts,
        )
    else:
        dl = _make_downloader(args, config)
        results = queue.run(dl, limit=args.limit, max_attempts=max_attempts)
    code = _print_results(results, getattr(args, "json", False), lang)
    if getattr(args, "shutdown", False) and results:
        status = shutdown_computer()
        if status.get("ok"):
            print("Shutdown requested.")
        else:
            print(f"Shutdown failed: {status.get('error') or status.get('returncode')}", file=sys.stderr)
            return 1
    return code


def _run_vault(args: argparse.Namespace) -> int:
    from .vault import CookieVault

    vault = CookieVault(getattr(args, "vault_file", None), password=getattr(args, "password", None))
    action = args.action or "list"
    if action == "list":
        names = vault.names()
        print("\n".join(names) if names else "Vault is empty.")
    elif action == "save":
        if not args.name or not args.file:
            raise MVDError("vault save needs NAME and FILE")
        vault.save_cookies(args.name, args.file)
        print(f"Saved {args.name}.")
    elif action == "export":
        if not args.name:
            raise MVDError("vault export needs NAME")
        destination = args.out or f"{args.name}.txt"
        print(vault.export_cookies(args.name, destination))
    elif action == "remove":
        if not args.name:
            raise MVDError("vault remove needs NAME")
        print("Removed." if vault.remove(args.name) else "Not found.")
    return 0


def _run_health(args: argparse.Namespace) -> int:
    from .health import health_check

    report = health_check(include_network=bool(getattr(args, "network", False)))
    if getattr(args, "json", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for name, item in report["checks"].items():
            state = "ok" if item.get("ok") else "FAIL"
            print(f"{name:<10}: {state:<4} - {item.get('detail')}")
        if report.get("warnings"):
            print("Warnings: " + ", ".join(report["warnings"]))
    return 0 if report["ok"] else 1


def _run_report_issue(args: argparse.Namespace) -> int:
    from .health import collect_issue_body, report_issue_url

    body = collect_issue_body(getattr(args, "error", None), {"command": " ".join(sys.argv)})
    url = report_issue_url(args.title or "Problem", body, getattr(args, "base_url", None))
    if getattr(args, "json", False):
        print(json.dumps({"url": url, "body": body}, ensure_ascii=False, indent=2))
    else:
        print(url)
    return 0


def _run_pick(
    args: argparse.Namespace, config: Optional[Config], dl: MVDownloader, lang: str, json_output: bool
) -> int:
    rows = dl.formats(args.url)
    if not rows:
        print("No formats found.", file=sys.stderr)
        return 1
    if not json_output:
        print(
            render_table(
                ["id", "ext", "resolution", "codec", "size", "note"],
                [
                    [
                        row.get("format_id"),
                        row.get("ext"),
                        row.get("resolution"),
                        row.get("vcodec") or "-",
                        format_bytes(row.get("filesize")),
                        row.get("note") or "",
                    ]
                    for row in rows
                ],
                sys.stdout,
            )
        )
    try:
        choice = input("Format id (empty to cancel): ").strip()
    except EOFError:
        choice = ""
    if not choice:
        return 1
    if not any(str(row.get("format_id")) == choice for row in rows):
        raise MVDError(f"Unknown format id: {choice}")
    if args.type == "music":
        result = dl.music(
            args.url,
            fmt=args.format or _cfg(config, "audio_format", "mp3"),
            **{"format": choice},
        )
    else:
        result = dl.video(
            args.url,
            quality=_cfg(config, "video_quality", "best"),
            fmt=args.format or _cfg(config, "video_format", "mp4"),
            format_id=choice,
        )
    return _print_results([result], json_output, lang)


def _run_command(args: argparse.Namespace) -> int:
    lang = getattr(args, "lang", None) or "en"
    if args.command == "config":
        return _run_config(args)
    if args.command == "doctor":
        return _run_doctor()
    if args.command == "menu":
        from .menu import interactive_menu

        interactive_menu()
        return 0
    if args.command == "update":
        return _run_update(args)
    if args.command == "gui":
        from .gui import launch_gui

        try:
            return launch_gui()
        except RuntimeError as exc:
            raise MVDError(str(exc)) from exc
    if args.command == "plugins":
        manager = PluginManager(dirs=[args.dir] if args.dir else None)
        names = [getattr(p, "__name__", type(p).__name__) for p in manager.plugins]
        if args.dir is None and not names:
            print("No plugins found.")
        else:
            for name in names:
                print(name)
        return 0
    if args.command == "completion":
        shell = args.shell or Path(os.environ.get("SHELL", "bash")).name
        try:
            print(completion_script(shell), end="")
        except ValueError as exc:
            raise MVDError(str(exc)) from exc
        return 0
    if args.command == "health":
        return _run_health(args)
    if args.command == "report-issue":
        return _run_report_issue(args)

    config: Optional[Config] = None
    if not getattr(args, "no_config", False):
        config = Config(getattr(args, "config_file", None))
    lang = getattr(args, "lang", None) or _cfg(config, "language", "en")

    if args.command == "edit":
        return _run_edit(args)
    if args.command == "concat":
        out = ffmpeg_tools.concat_media(
            args.inputs, args.output, ffmpeg_location=args.ffmpeg_location
        )
        print(f"{tr(lang, 'ok')}: {out}")
        return 0
    if args.command == "search-subs":
        from .subtitles import search_subtitles

        rows = search_subtitles(args.directory, args.query, limit=args.limit)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        elif not rows:
            print("No matches.")
        else:
            print(
                render_table(
                    ["file", "line", "text"],
                    [[row["file"], row["line"], row["text"]] for row in rows],
                    sys.stdout,
                )
            )
        return 0 if rows else 1
    if args.command == "vault":
        return _run_vault(args)
    if args.command == "queue":
        return _run_queue(args, config, lang)
    if args.command == "serve":
        from .db import default_db_path

        dl = _make_downloader(args, config)
        db_path = getattr(args, "db", None)
        if db_path is None and not getattr(args, "no_db", False):
            db_path = str(default_db_path())
        serve(
            args.host,
            args.port,
            downloader=dl,
            config_path=getattr(args, "config_file", None),
            api_key=getattr(args, "api_key", None),
            rate_limit=int(getattr(args, "api_rate_limit", 0) or 0),
            db_path=db_path,
            scheduler=bool(getattr(args, "scheduler", False)),
        )
        return 0

    from .cli_ext import PHASE2_COMMANDS, run_phase2

    if args.command in PHASE2_COMMANDS:
        return run_phase2(args, config, lang)

    if args.command in (
        "sync", "rss", "storage", "backup", "encrypt", "decrypt",
        "presets", "convert", "subs", "autostart",
    ):
        return _run_extended(args, config, lang)

    if args.command == "history":
        history_file = getattr(args, "file", None) or _cfg(config, "history_file")
        entries: List[dict] = []
        if history_file:
            hist_dl = MVDownloader(history_file=history_file)
            if getattr(args, "search", None):
                entries = hist_dl.search_history(args.search, limit=args.limit)
            else:
                entries = hist_dl.history(limit=args.limit)
        if args.json:
            print(json.dumps(entries, ensure_ascii=False, indent=2))
        else:
            for item in entries:
                status = tr(lang, "ok") if item.get("ok") else tr(lang, "failed")
                colored = colorize(status, status_color(bool(item.get("ok"))), sys.stdout)
                target = item.get("path") or item.get("url")
                print(f"{item.get('timestamp', '?')}  {colored}  {target}")
        return 0

    if args.command == "search":
        base = MVDownloader(
            output_dir=_cfg(config, "output_dir", "."),
            proxy=_cfg(config, "proxy"),
            quiet=True,
        )
        results = base.search(" ".join(args.query), limit=args.limit)
        if args.json:
            print(json.dumps(results, ensure_ascii=False, indent=2))
        else:
            for index, item in enumerate(results, 1):
                print(f"{index:2d}. {item.get('title')}  [{item.get('duration')}s]")
                print(f"    {item.get('url')}")
        return 0

    if args.command == "formats":
        base = MVDownloader(
            output_dir=_cfg(config, "output_dir", "."),
            proxy=_cfg(config, "proxy"),
            quiet=True,
        )
        rows = base.formats(args.url)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        else:
            print(
                render_table(
                    ["id", "ext", "resolution", "codec", "size", "note"],
                    [
                        [
                            row.get("format_id") or "?",
                            row.get("ext") or "?",
                            row.get("resolution") or "?",
                            str(row.get("vcodec") or "?")[:8],
                            format_bytes(row.get("filesize")),
                            row.get("note") or "",
                        ]
                        for row in rows
                    ],
                    sys.stdout,
                )
            )
        return 0

    dl = _make_downloader(args, config)
    json_output = getattr(args, "json", False)
    base_extra: dict = {}
    if getattr(args, "no_playlist", False):
        base_extra["noplaylist"] = True

    if args.command == "info":
        data = dl.info(args.url)
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        return 0

    if args.command == "lyrics":
        data = dl.lyrics(args.url, save=not args.no_save)
        if json_output:
            print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        elif not data.get("found"):
            print(f"No lyrics found for: {data.get('title')}", file=sys.stderr)
            return 1
        else:
            if data.get("path"):
                print(f"{tr(lang, 'ok')}: {data.get('path')}")
            print(data.get("lyrics") or "")
        return 0

    if args.command == "comments":
        rows = dl.comments(args.url, limit=args.limit)
        if json_output:
            print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        else:
            for index, row in enumerate(rows, 1):
                print(f"{index}. {row.get('author')} (likes: {row.get('like_count')})")
                print(f"   {row.get('text')}")
        return 0

    if args.command == "summarize":
        result = dl.summary(
            args.url,
            languages=parse_languages(
                args.languages or _cfg(config, "subtitle_languages", ["en"])
            ),
            auto=not args.no_auto,
            max_sentences=args.max_sentences,
            chapter_interval=args.chapter_interval,
        )
        if json_output:
            payload = result.as_dict()
            payload["summary"] = result.info.get("summary")
            payload["chapters"] = result.info.get("chapters")
            print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        elif result.ok:
            print(result.info.get("summary") or "")
            if result.info.get("chapters"):
                print("\nChapters:")
                print(chapters_to_text(result.info["chapters"]))
            print(f"\n{tr(lang, 'ok')}: {result.path}")
        else:
            print(f"{tr(lang, 'failed')}: {result.error}", file=sys.stderr)
        return 0 if result.ok else 1

    if args.command == "suggest":
        data = dl.suggest(args.url)
        if json_output:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            print(f"Title: {data['title']}")
            print("\nDescription:\n" + data["description"])
            print("\nTags: " + ", ".join(data["tags"]))
        return 0

    if args.command == "chunks":
        result = dl.chunked(args.url, output=args.output_file, parts=args.parts)
        return _print_results([result], json_output, lang)

    if args.command == "pick":
        return _run_pick(args, config, dl, lang, json_output)

    if args.command == "music":
        kwargs: dict = {
            "fmt": args.format or _cfg(config, "audio_format", "mp3"),
            "quality": args.audio_quality or _cfg(config, "audio_quality", "320"),
            "metadata": not args.no_metadata,
            **base_extra,
        }
        media_type = MediaType.MUSIC
    elif args.command == "video":
        kwargs = {
            "quality": args.quality or _cfg(config, "video_quality", "best"),
            "fmt": args.format or _cfg(config, "video_format", "mp4"),
            "codec": args.codec,
            "framerate": args.framerate,
            "embed_subs": args.embed_subs,
            "subtitle_languages": parse_languages(
                args.sub_langs or _cfg(config, "subtitle_languages", ["en"])
            ),
            "embed_thumbnail": bool(args.embed_thumbnail or _cfg(config, "embed_thumbnail", False)),
            "write_thumbnail": bool(args.write_thumbnail or _cfg(config, "write_thumbnail", False)),
            "write_info_json": bool(args.write_info_json or _cfg(config, "write_info_json", False)),
            "sponsorblock": args.sponsorblock or _cfg(config, "sponsorblock"),
            **base_extra,
        }
        if args.items:
            kwargs["playlist_items"] = args.items
        if args.match_title or args.min_duration is not None or args.max_duration is not None:
            from .downloader import _build_match_filter

            match = _build_match_filter(args.match_title, args.min_duration, args.max_duration)
            if match:
                kwargs["match_filter"] = match
        media_type = MediaType.VIDEO
    elif args.command == "playlist":
        results = [
            dl.playlist(
                args.url,
                fmt=args.format or _cfg(config, "audio_format", "mp3"),
                quality=args.audio_quality or _cfg(config, "audio_quality", "320"),
                metadata=not args.no_metadata,
                items=args.items,
                title_filter=args.match_title,
                min_duration=args.min_duration,
                max_duration=args.max_duration,
                **base_extra,
            )
        ]
        return _print_results(results, json_output, lang)
    elif args.command == "channel":
        media_type = MediaType.MUSIC if args.type == "audio" else MediaType(args.type)
        kwargs = {
            "items": args.items,
            "title_filter": args.match_title,
            "min_duration": args.min_duration,
            "max_duration": args.max_duration,
            **base_extra,
        }
        if media_type in (MediaType.MUSIC, MediaType.AUDIO):
            kwargs["fmt"] = args.format or _cfg(config, "audio_format", "mp3")
            kwargs["metadata"] = not args.no_metadata
        else:
            kwargs["fmt"] = args.format or _cfg(config, "video_format", "mp4")
            kwargs["quality"] = args.quality or _cfg(config, "video_quality", "best")
        return _print_results([dl.channel(args.url, media_type=media_type, **kwargs)], json_output, lang)
    elif args.command == "subtitles":
        results = [
            dl.subtitles(
                args.url,
                languages=parse_languages(
                    args.languages or _cfg(config, "subtitle_languages", ["en"])
                ),
                fmt=args.format or "srt",
                auto=not args.no_auto,
            )
        ]
        return _print_results(results, json_output, lang)
    elif args.command == "translate-subs":
        result = dl.translated_subtitles(
            args.url,
            args.to,
            languages=parse_languages(args.languages),
            fmt=args.sub_format,
            src_lang=args.src_lang,
        )
        if result.ok and result.path and args.output:
            target = Path(args.output).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            result.path.replace(target)
            result.path = target
        return _print_results([result], json_output, lang)
    elif args.command == "preview":
        return _print_results([dl.preview(args.url, duration=args.duration)], json_output, lang)
    elif args.command == "clip":
        return _print_results(
            [
                dl.clip(
                    args.url,
                    start=args.start,
                    end=args.end,
                    quality=args.quality,
                    fmt=args.format,
                    codec=args.codec,
                    framerate=args.framerate,
                    outtmpl=args.filename,
                )
            ],
            json_output,
            lang,
        )
    elif args.command == "gif":
        return _print_results(
            [
                dl.gif(
                    args.url,
                    start=args.start,
                    duration=args.duration,
                    width=args.width,
                    fps=args.fps,
                    quality=args.quality,
                )
            ],
            json_output,
            lang,
        )
    elif args.command == "live":
        return _print_results([dl.live(args.url, duration=args.duration)], json_output, lang)
    elif args.command == "transcript":
        return _print_results(
            [
                dl.transcript(
                    args.url,
                    model=args.model,
                    language=args.language,
                    output_format=args.format,
                )
            ],
            json_output,
            lang,
        )
    elif args.command == "chapters":
        return _print_results(
            [dl.chapters(args.url, quality=args.quality, fmt=args.format)], json_output, lang
        )
    elif args.command == "thumbnail":
        return _print_results(
            [
                dl.thumbnail(
                    args.url, all_thumbnails=args.all_thumbnails, convert=args.convert
                )
            ],
            json_output,
            lang,
        )
    elif args.command == "batch":
        kwargs = {}
        media_type = MediaType.MUSIC if args.type == "audio" else MediaType(args.type)
        kwargs["fmt"] = args.format or (
            _cfg(config, "audio_format", "mp3")
            if media_type == MediaType.MUSIC
            else _cfg(config, "video_format", "mp4")
        )
        if media_type == MediaType.VIDEO:
            kwargs["quality"] = args.quality or _cfg(config, "video_quality", "best")
        kwargs.update(base_extra)
        if not args.urls and not args.batch_file:
            raise MVDError("batch needs URLs or --batch-file")
        results = dl.batch(
            args.urls,
            urls_file=args.batch_file,
            media_type=media_type,
            max_workers=args.jobs or 1,
            **kwargs,
        )
        return _print_results(results, json_output, lang)
    else:
        raise MVDError(f"Unknown command: {args.command}")

    jobs = getattr(args, "jobs", 1) or 1
    if len(args.urls) > 1 and jobs > 1:
        results = dl.parallel(args.urls, media_type=media_type, max_workers=jobs, **kwargs)
    else:
        results = [dl.download(url, media_type=media_type, **kwargs) for url in args.urls]
    return _print_results(results, json_output, lang)


def _run_config(args: argparse.Namespace) -> int:
    config = Config(getattr(args, "config_file", None))
    if args.action == "export":
        from .config import export_config

        payload = export_config(
            getattr(args, "out", None),
            include_secrets=bool(getattr(args, "include_secrets", False)),
            config_path=getattr(args, "config_file", None),
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if args.action == "import":
        from .config import import_config

        source = getattr(args, "infile", None)
        if not source:
            raise MVDError("config import needs --in FILE")
        result = import_config(source, config_path=getattr(args, "config_file", None))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.action == "show":
        print(json.dumps(config.as_dict(), ensure_ascii=False, indent=2))
    elif args.action == "get":
        if not args.key:
            raise MVDError("config get needs a key")
        print(json.dumps(config.get(args.key), ensure_ascii=False))
    elif args.action == "set":
        if not args.key or args.value is None:
            raise MVDError("config set needs a key and a value")
        value: object = args.value
        try:
            value = json.loads(args.value)
        except json.JSONDecodeError:
            pass
        config.set(args.key, value)
        print(f"Set {args.key} = {value!r}")
    elif args.action == "reset":
        config.reset()
        print("Config reset to defaults.")
    return 0


def _run_update(args: argparse.Namespace) -> int:
    if getattr(args, "app", False):
        from .updater import check_mediavault_update, update_mediavault

        if args.check:
            print(json.dumps(check_mediavault_update(), ensure_ascii=False, indent=2))
            return 0
        result = update_mediavault(version=getattr(args, "app_version", None))
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0 if result.get("ok") else 1
    if args.ffmpeg:
        result = ensure_ffmpeg()
        if result.get("ok"):
            print(f"ffmpeg: {result.get('path')}")
            return 0
        print(f"Error: {result.get('error')}", file=sys.stderr)
        return 1
    if args.check:
        from .updater import check_for_update

        info = check_for_update()
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    print("Updating yt-dlp ...")
    result = update_ytdlp()
    if result.get("ok"):
        print("yt-dlp updated.")
        return 0
    lines = (result.get("output") or "").strip().splitlines()
    print("Error: " + (lines[-1] if lines else "pip failed"), file=sys.stderr)
    return 1


def _run_doctor() -> int:
    ytdlp_version = installed_ytdlp_version() or "missing"
    ffmpeg = find_ffmpeg()
    try:
        import tkinter  # noqa: F401

        gui_status = "yes"
    except Exception:
        gui_status = "no"
    try:
        import faster_whisper  # noqa: F401

        whisper_status = "yes"
    except Exception:
        whisper_status = "no"
    print(f"mediavault : {__version__}")
    print("author        : MrAmirRezaie (https://github.com/MrAmirR3zaie)")
    print(f"python        : {sys.version.split()[0]}")
    print(f"yt-dlp        : {ytdlp_version}")
    print(f"ffmpeg        : {ffmpeg or 'not found'}")
    print(f"ffmpeg works  : {'yes' if check_ffmpeg() else 'no'}")
    print(f"whisper       : {whisper_status}")
    print(f"tkinter (gui) : {gui_status}")
    optional = {}
    for module_name, label in (
        ("cryptography", "encryption"),
        ("pystray", "system tray"),
        ("boto3", "S3 backup"),
        ("tkinterdnd2", "drag and drop"),
    ):
        try:
            __import__(module_name)
            optional[label] = "yes"
        except Exception:
            optional[label] = "no"
    print("optional      : " + ", ".join(f"{key}={value}" for key, value in optional.items()))
    print(f"config file   : {default_config_path()}")
    print(f"queue file    : {default_queue_path()}")
    return 0


def _run_extended(args: argparse.Namespace, config: Optional[Config], lang: str) -> int:
    if args.command == "sync":
        return _run_sync(args, config, lang)
    if args.command == "rss":
        return _run_rss(args, config, lang)
    if args.command == "storage":
        return _run_storage(args, config, lang)
    if args.command == "backup":
        return _run_backup(args, config, lang)
    if args.command in ("encrypt", "decrypt"):
        return _run_crypto(args, args.command)
    if args.command == "presets":
        return _run_presets(args)
    if args.command == "convert":
        return _run_convert(args)
    if args.command == "subs":
        return _run_subs(args)
    if args.command == "autostart":
        return _run_autostart(args)
    raise MVDError(f"Unknown command: {args.command}")


def _run_sync(args: argparse.Namespace, config: Optional[Config], lang: str) -> int:
    from .sync import Scheduler, SyncManager

    manager = SyncManager(getattr(args, "file", None))
    action = args.action or "list"
    as_json = bool(getattr(args, "json", False))
    if action == "add":
        if not args.urls:
            raise MVDError("sync add needs at least one URL")
        jobs = [
            manager.add(
                url,
                kind=args.kind,
                output_dir=getattr(args, "output_dir", None) or _cfg(config, "output_dir", "."),
                media_type=args.type,
                fmt=args.format,
                quality=args.quality,
                interval_minutes=int(args.interval or _cfg(config, "sync_interval", 60) or 60),
                name=args.name,
            )
            for url in args.urls
        ]
        if as_json:
            print(json.dumps(jobs, ensure_ascii=False, indent=2, default=str))
        else:
            for job in jobs:
                print(f"Added sync {job['id']}: {job['kind']}, every {job['interval_minutes']} min, {job['url']}")
        return 0
    if action == "list":
        jobs = manager.list()
        if as_json:
            print(json.dumps(jobs, ensure_ascii=False, indent=2, default=str))
        elif not jobs:
            print("No sync jobs.")
        else:
            for job in jobs:
                print(
                    f"{job['id']}  {job['kind']:<8} {job['media_type']:<5} every {job['interval_minutes']}m "
                    f"seen={len(job.get('seen') or [])} last={job.get('last_sync') or '-'}  {job['url']}"
                )
        return 0
    if action == "remove":
        if not args.id:
            raise MVDError("sync remove needs --id")
        removed = manager.remove(args.id)
        print("Removed." if removed else "Not found.")
        return 0 if removed else 1
    if action == "history":
        rows = manager.history(limit=args.limit)
        if as_json:
            print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        else:
            for row in rows:
                print(f"{row.get('time')}  job={row.get('job_id')}  found={row.get('found')} new={row.get('new')} done={row.get('downloaded')} errors={row.get('errors')}")
            if not rows:
                print("No sync history.")
        return 0

    dl = _make_downloader(args, config)
    if action == "due":
        reports = manager.sync_due(dl, download=not args.no_download, limit=args.limit)
    elif action == "run":
        if args.id:
            reports = [manager.sync(args.id, dl, download=not args.no_download, limit=args.limit)]
        else:
            reports = [
                manager.sync(job["id"], dl, download=not args.no_download, limit=args.limit)
                for job in manager.list()
            ]
    else:  # start
        def tick() -> List[Dict[str, Any]]:
            fresh = SyncManager(getattr(args, "file", None))
            return fresh.sync_due(dl, download=not args.no_download, limit=args.limit)

        if args.once:
            reports = tick()
        else:
            scheduler = Scheduler(tick, poll_seconds=args.poll)
            scheduler.start()
            print(f"Sync scheduler running every {args.poll:g}s. Press Ctrl+C to stop.")
            try:
                while scheduler.is_running():
                    time.sleep(0.5)
            except KeyboardInterrupt:
                scheduler.stop()
            reports = []
    if as_json:
        print(json.dumps(reports, ensure_ascii=False, indent=2, default=str))
    else:
        for report in reports:
            print(
                f"[{report['job_id']}] found {report['found']}, new {len(report['new'])}, "
                f"downloaded {len(report['downloaded'])}, errors {len(report['errors'])}"
            )
            for row in report["downloaded"]:
                print(f"  {tr(lang, 'ok')}: {row.get('path') or row.get('url')}")
            for err in report["errors"]:
                print(f"  {tr(lang, 'failed')}: {err.get('error')}", file=sys.stderr)
        if not reports:
            print("No sync jobs are due.")
    return 0 if all(not report["errors"] for report in reports) else 1


def _run_rss(args: argparse.Namespace, config: Optional[Config], lang: str) -> int:
    from .rss import FeedManager, FeedStore

    store = FeedStore(getattr(args, "file", None))
    manager = FeedManager(store)
    action = args.action or "list"
    as_json = bool(getattr(args, "json", False))
    if action == "add":
        if not args.urls:
            raise MVDError("rss add needs at least one feed URL")
        items = [
            store.add(
                url,
                output_dir=args.dir or getattr(args, "output_dir", None) or _cfg(config, "output_dir", "."),
                media_type=args.type,
                interval_minutes=int(args.interval or _cfg(config, "rss_interval", 60) or 60),
            )
            for url in args.urls
        ]
        if as_json:
            print(json.dumps(items, ensure_ascii=False, indent=2, default=str))
        else:
            for item in items:
                print(f"Added feed {item['id']}: {item['url']} -> {item['output_dir']}")
        return 0
    if action == "list":
        items = store.list()
        if as_json:
            print(json.dumps(items, ensure_ascii=False, indent=2, default=str))
        elif not items:
            print("No RSS feeds.")
        else:
            for item in items:
                print(
                    f"{item['id']}  every {item['interval_minutes']}m  last={item.get('last_checked') or '-'}  "
                    f"{item['title']}  {item['url']}"
                )
        return 0
    if action == "remove":
        if not args.id:
            raise MVDError("rss remove needs --id")
        removed = store.remove(args.id)
        print("Removed." if removed else "Not found.")
        return 0 if removed else 1
    if action == "history":
        rows = manager.history(limit=args.limit)
        if as_json:
            print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        else:
            for row in rows:
                print(f"{row.get('time')}  feed={row.get('feed_id')}  new={row.get('new')} done={row.get('downloaded')} errors={row.get('errors')}")
            if not rows:
                print("No RSS history.")
        return 0
    if action == "start" and not args.once:
        from .sync import Scheduler

        def tick() -> List[Dict[str, Any]]:
            fresh = FeedManager(FeedStore(getattr(args, "file", None)))
            return fresh.check_due(download=not args.no_download, limit=args.limit)

        scheduler = Scheduler(tick, poll_seconds=args.poll)
        scheduler.start()
        print(f"RSS scheduler running every {args.poll:g}s. Press Ctrl+C to stop.")
        try:
            while scheduler.is_running():
                time.sleep(0.5)
        except KeyboardInterrupt:
            scheduler.stop()
        return 0
    if action in ("due", "start"):
        reports = manager.check_due(download=not args.no_download, limit=args.limit)
    else:
        reports = manager.check(args.id, download=not args.no_download, limit=args.limit)
    if as_json:
        print(json.dumps(reports, ensure_ascii=False, indent=2, default=str))
    else:
        for report in reports:
            print(
                f"[{report['feed_id']}] {report.get('title') or report['url']}: "
                f"new {len(report['new'])}, downloaded {len(report['downloaded'])}, errors {len(report['errors'])}"
            )
            for row in report["downloaded"]:
                print(f"  {tr(lang, 'ok')}: {row.get('path')}")
            for err in report["errors"]:
                print(f"  {tr(lang, 'failed')}: {err.get('error')}", file=sys.stderr)
        if not reports:
            print("No feeds are due.")
    return 0 if all(not report["errors"] for report in reports) else 1


def _run_storage(args: argparse.Namespace, config: Optional[Config], lang: str) -> int:
    from . import storage as st

    path = args.path or "."
    action = args.action or "report"
    as_json = bool(getattr(args, "json", False))
    min_mb = args.min_size
    if action == "report":
        min_large = int((min_mb if min_mb is not None else 100) * 1024 * 1024)
        data = st.report(path, large_size_bytes=min_large)
        if as_json:
            print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        else:
            disk = data["disk"]
            print(f"Path       : {data['path']}")
            print(
                f"Disk       : {format_bytes(disk['used'])} used of {format_bytes(disk['total'])} "
                f"({disk['percent_used']}%), {format_bytes(disk['free'])} free"
            )
            print(
                f"Duplicates : {data['duplicate_groups']} group(s), "
                f"about {format_bytes(data['duplicate_wasted_bytes'])} wasted"
            )
            print(
                f"Large files: {len(data['large_files'])}, temp files: {len(data['temp_files'])}, "
                f"partial files: {len(data['partial_files'])}"
            )
        min_free_mb = float(_cfg(config, "min_free_space_mb", 0) or 0)
        if min_free_mb > 0:
            check = st.check_free_space(path, int(min_free_mb * 1024 * 1024))
            if not check["ok"]:
                print(
                    f"Warning: free space is below {min_free_mb:g} MB (short by {format_bytes(check['short_by'])}).",
                    file=sys.stderr,
                )
                return 1
        return 0
    if action == "duplicates":
        min_bytes = int(min_mb * 1024 * 1024) if min_mb is not None else 1
        groups = st.find_duplicates(path, min_size=min_bytes)
        if as_json:
            print(json.dumps(groups, ensure_ascii=False, indent=2))
        else:
            for group in groups:
                print("---")
                for item in group:
                    print(f"  {format_bytes(Path(item).stat().st_size):>10}  {item}")
            if not groups:
                print("No duplicate files.")
        return 0
    if action == "large":
        min_large = int((min_mb if min_mb is not None else 100) * 1024 * 1024)
        rows = st.find_large_files(path, min_size_bytes=min_large)
        if as_json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            for row in rows:
                print(f"{format_bytes(row['size']):>10}  {row['path']}")
            if not rows:
                print("No large files.")
        return 0
    if action == "temp":
        files = [*st.find_temp_files(path), *st.find_partial_files(path)]
        if as_json:
            print(json.dumps([str(item) for item in files], indent=2))
        else:
            for item in files:
                print(f"{format_bytes(item.stat().st_size):>10}  {item}")
            if not files:
                print("No temporary files.")
        return 0
    # cleanup: preview unless --yes
    older = args.older_than * 3600 if args.older_than is not None else None
    result = st.cleanup(
        path,
        remove_temp=True,
        remove_partial=bool(args.partial),
        dry_run=not bool(args.yes),
        older_than_seconds=older,
    )
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        prefix = "Would remove" if result["dry_run"] else "Removed"
        for item in result["removed"]:
            print(f"{prefix}: {item}")
        if result["dry_run"]:
            print("Preview only. Add --yes to delete these files.")
        else:
            print(f"Freed {format_bytes(result['freed_bytes'])}.")
    return 0


def _run_backup(args: argparse.Namespace, config: Optional[Config], lang: str) -> int:
    from .cloud import (
        CloudBackup,
        DropboxProvider,
        GoogleDriveProvider,
        S3Provider,
        WebDAVProvider,
        default_backup_index_path,
    )

    action = args.action or "run"
    as_json = bool(getattr(args, "json", False))
    if action == "providers":
        print(
            "webdav  : any WebDAV share (URL, user and password from an env var)\n"
            "dropbox : Dropbox access token from an env var\n"
            "gdrive  : Google Drive access token from an env var\n"
            "s3      : Amazon S3 or S3-compatible bucket (optional boto3)"
        )
        return 0
    index = Path(args.index).expanduser() if args.index else default_backup_index_path()
    history_path = index.with_name("backup_history.jsonl")
    if action in ("list", "history"):
        rows: List[Dict[str, Any]] = []
        if action == "list":
            if index.is_file():
                try:
                    data = json.loads(index.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    data = {}
                for local, meta in data.items():
                    rows.append({"local": local, **meta})
            if as_json:
                print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
            else:
                for row in rows:
                    print(f"{row.get('uploaded_at')}  {format_bytes(row.get('size')):>10}  {row.get('remote_path')}  <- {row.get('local')}")
                if not rows:
                    print("No backups yet.")
            return 0
        if history_path.is_file():
            for line in history_path.read_text(encoding="utf-8").splitlines():
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    rows.append(item)
            rows.reverse()
        rows = rows[:50]
        if as_json:
            print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        else:
            for row in rows:
                state = "ok" if row.get("ok") else "failed"
                target = row.get("remote_path") or row.get("path")
                print(f"{row.get('time')}  {state:<6}  {target}  {row.get('error') or ''}")
            if not rows:
                print("No backup history.")
        return 0

    provider_name = args.provider or _cfg(config, "backup_provider")
    if not provider_name:
        raise MVDError("backup needs --provider webdav|dropbox|gdrive|s3 (or set backup_provider in config)")
    remote_prefix = (
        args.remote_dir if args.remote_dir is not None else (_cfg(config, "backup_remote_dir") or "")
    )
    provider: Any
    if provider_name == "webdav":
        url = args.url or _cfg(config, "backup_url")
        user = args.user or _cfg(config, "backup_user")
        if not url or not user:
            raise MVDError("WebDAV backup needs --url and --user (or backup_url/backup_user in config)")
        password = os.environ.get(args.password_env)
        if not password:
            raise MVDError(f"Set the {args.password_env} environment variable to the WebDAV password.")
        provider = WebDAVProvider(url, user, password, timeout=120.0)
    elif provider_name in ("dropbox", "gdrive"):
        token = os.environ.get(args.token_env)
        if not token:
            raise MVDError(f"Set the {args.token_env} environment variable to a {provider_name} access token.")
        if provider_name == "dropbox":
            provider = DropboxProvider(token, remote_dir=remote_prefix or "/mediavault")
            remote_prefix = ""
        else:
            provider = GoogleDriveProvider(token, folder_id=args.folder_id)
    else:
        bucket = args.bucket or os.environ.get("MVD_S3_BUCKET")
        if not bucket:
            raise MVDError("S3 backup needs --bucket (or MVD_S3_BUCKET).")
        provider = S3Provider(bucket, prefix=args.prefix or remote_prefix)
        remote_prefix = ""

    backup = CloudBackup(provider, index_path=index, remote_prefix=remote_prefix)
    targets = args.paths or [_cfg(config, "output_dir", ".")]
    extensions = [part.strip() for part in (args.extensions or "").split(",") if part.strip()] or None
    results: List[Dict[str, Any]] = []
    for target in targets:
        item = Path(target).expanduser()
        if item.is_file():
            results.append(
                backup.upload_file(item, verify=not args.no_verify, force=bool(args.force))
            )
        elif item.is_dir():
            summary = backup.backup_dir(
                item,
                extensions=extensions,
                verify=not args.no_verify,
                force=bool(args.force),
                limit=args.max_files,
            )
            if summary.get("results"):
                results.extend(summary["results"])
            elif not summary.get("ok"):
                results.append({"ok": False, "path": str(item), "error": summary.get("error")})
        else:
            results.append({"ok": False, "path": str(item), "error": "not found"})
    ok = all(row.get("ok") for row in results)
    if as_json:
        print(json.dumps({"ok": ok, "results": results}, ensure_ascii=False, indent=2, default=str))
    else:
        for row in results:
            if row.get("ok"):
                suffix = " [skipped]" if row.get("skipped") else ""
                print(f"{tr(lang, 'ok')}: {row.get('remote_path')} ({format_bytes(row.get('size'))}){suffix}")
            else:
                print(f"{tr(lang, 'failed')}: {row.get('path')} - {row.get('error')}", file=sys.stderr)
        if not results:
            print("Nothing to back up.")
    return 0 if ok else 1


def _run_crypto(args: argparse.Namespace, command: str) -> int:
    from . import crypto

    password = crypto.get_password(None, args.password_env)
    path = Path(args.path).expanduser()
    if command == "encrypt":
        if path.is_dir():
            output = crypto.encrypt_archive(path, password, args.output)
        else:
            output = crypto.encrypt_file(path, password, args.output)
    else:
        if path.is_dir() or path.name.endswith(".zip.mvd"):
            output = crypto.decrypt_archive(path, password, args.output)
        else:
            output = crypto.decrypt_file(path, password, args.output)
    if args.json:
        print(json.dumps({"ok": True, "path": str(output)}, ensure_ascii=False, indent=2))
    else:
        print(output)
    return 0


def _run_presets(args: argparse.Namespace) -> int:
    from . import presets as pr

    action = args.action or "list"
    if action == "list":
        merged = pr.list_presets(args.file)
        if args.json:
            print(json.dumps(merged, ensure_ascii=False, indent=2))
        else:
            for name, item in merged.items():
                print(f"{name:<14} .{item.get('ext'):<5} {item.get('description')}")
        return 0
    if action == "save":
        if not args.name:
            raise MVDError("presets save needs NAME")
        if not args.ext:
            raise MVDError("presets save needs --ext")
        if not args.ffmpeg_args:
            raise MVDError("presets save needs --args")
        items = [part.strip() for part in args.ffmpeg_args.split(",") if part.strip()]
        saved = pr.save_preset(
            args.name,
            args.ext,
            items,
            description=args.description,
            audio_only=bool(args.audio_only),
            path=args.file,
        )
        print(json.dumps(saved, ensure_ascii=False, indent=2))
        return 0
    if not args.name:
        raise MVDError("presets delete needs NAME")
    removed = pr.delete_preset(args.name, args.file)
    print("Removed." if removed else "Not found.")
    return 0 if removed else 1


def _run_convert(args: argparse.Namespace) -> int:
    from . import presets as pr

    files: List[Path] = []
    for pattern in args.files:
        path = Path(pattern).expanduser()
        if path.is_dir():
            files.extend(sorted(item for item in path.iterdir() if item.is_file()))
        else:
            files.append(path)

    def progress(done: int, total: int, row: Dict[str, Any]) -> None:
        if args.json:
            return
        if row.get("ok"):
            print(f"[{done}/{total}] ok: {row.get('src')} -> {row.get('dst')}")
        else:
            print(f"[{done}/{total}] failed: {row.get('src')} - {row.get('error')}", file=sys.stderr)

    results = pr.batch_convert(
        files,
        args.preset,
        output_dir=args.output_dir,
        max_workers=int(args.jobs or 1),
        ffmpeg_location=args.ffmpeg_location,
        progress=progress,
        path=args.presets_file,
    )
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if all(row.get("ok") for row in results) else 1


def _run_subs(args: argparse.Namespace) -> int:
    from . import subtitles as sub

    action = args.action or "convert"
    out_dir = Path(args.output_dir).expanduser() if args.output_dir else None
    if action == "batch":
        results = sub.batch_convert_subtitles(
            args.files, args.to, out_dir, offset_seconds=args.offset
        )
    else:
        results = []
        for item in args.files:
            source = Path(item).expanduser()
            try:
                if action == "resync":
                    target = (out_dir / source.name) if out_dir else None
                    output = sub.resync_subtitle_file(source, args.offset, target)
                else:
                    target = (out_dir / f"{source.stem}.{args.to}") if out_dir else None
                    output = sub.convert_subtitle_file(
                        source, args.to, target, offset_seconds=args.offset
                    )
                results.append({"src": str(source), "dst": str(output), "ok": True, "error": None})
            except Exception as exc:
                results.append({"src": str(source), "dst": None, "ok": False, "error": str(exc)})
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for row in results:
            if row["ok"]:
                print(f"OK: {row['dst']}")
            else:
                print(f"FAILED: {row['src']} - {row['error']}", file=sys.stderr)
    return 0 if all(row["ok"] for row in results) else 1


def _run_autostart(args: argparse.Namespace) -> int:
    from . import autostart as auto

    action = args.action or "status"
    if action == "enable":
        result = auto.enable_autostart()
    elif action == "disable":
        result = auto.disable_autostart()
    else:
        result = auto.autostart_status()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        status = auto.autostart_status()
        print(f"Platform : {status['platform']}")
        print(f"Location : {status['location']}")
        print(f"Enabled  : {status['enabled']}")
        if action == "enable":
            print("Autostart enabled.")
        elif action == "disable":
            print("Autostart disabled.")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    level = logging.DEBUG if getattr(args, "verbose", False) else logging.INFO
    if getattr(args, "quiet", False):
        level = logging.ERROR
    logging.basicConfig(level=level, format="%(levelname)s: %(message)s")
    lang = getattr(args, "lang", None) or "en"
    try:
        return _run_command(args)
    except KeyboardInterrupt:
        print("\n" + tr(lang, "cancelled"), file=sys.stderr)
        return 130
    except (MVDError, ValueError, OSError) as exc:
        print(f"{tr(lang, 'error')}: {exc}", file=sys.stderr)
        hint = hint_for_error(str(exc))
        if hint:
            print(f"{tr(lang, 'hint')}: {hint}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
