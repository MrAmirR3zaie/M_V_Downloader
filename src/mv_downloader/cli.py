"""Command line interface for MV Downloader."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Any, List, Optional, Sequence

from . import __version__
from .config import Config, DEFAULTS, default_config_path
from .downloader import MVDownloader
from .exceptions import MVDError
from .models import MediaType
from .utils import check_ffmpeg, find_ffmpeg, format_bytes, parse_headers, parse_languages


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-o", "--output-dir", help="Directory for downloaded files.")
    parser.add_argument("--proxy", help="Proxy URL, e.g. socks5://host:port.")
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
    parser.add_argument("--no-overwrites", action="store_true", help="Never overwrite files.")
    parser.add_argument("--restrict-filenames", action="store_true", help="ASCII file names only.")
    parser.add_argument("--no-playlist", action="store_true", help="Download only one item.")
    parser.add_argument("--config-file", help="Use a custom config file.")
    parser.add_argument("--no-config", action="store_true", help="Ignore the config file.")
    parser.add_argument("-q", "--quiet", action="store_true", help="Show no progress output.")
    parser.add_argument("-v", "--verbose", action="store_true", help="Show debug messages.")
    parser.add_argument("--json", action="store_true", help="Print results as JSON.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mv-downloader",
        description="Download music, video, audio and subtitles with yt-dlp.",
    )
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
    _add_common_options(video)

    playlist = sub.add_parser("playlist", help="Download a playlist.")
    playlist.add_argument("url")
    playlist.add_argument("-f", "--format", help="Audio format (default: mp3).")
    playlist.add_argument("--audio-quality", default=None)
    playlist.add_argument("--no-metadata", action="store_true")
    _add_common_options(playlist)

    subs = sub.add_parser("subtitles", help="Download subtitles only.")
    subs.add_argument("url")
    subs.add_argument("-l", "--languages", help="Comma separated languages.")
    subs.add_argument("-f", "--format", help="Subtitle format (default: srt).")
    subs.add_argument("--no-auto", action="store_true", help="Skip auto-generated subtitles.")
    _add_common_options(subs)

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

    batch = sub.add_parser("batch", help="Download many URLs from a file or arguments.")
    batch.add_argument("urls", nargs="*")
    batch.add_argument("-a", "--batch-file", help="Text file with one URL per line.")
    batch.add_argument("-t", "--type", choices=["music", "video", "audio"], default="video")
    batch.add_argument("-f", "--format", default=None, help="Output format.")
    batch.add_argument("-r", "--quality", default=None, help="Video quality.")
    batch.add_argument("-j", "--jobs", type=int, default=1, help="Parallel downloads.")
    _add_common_options(batch)

    history = sub.add_parser("history", help="Show saved download history.")
    history.add_argument("--file", help="History file (default: from config).")
    history.add_argument("-n", "--limit", type=int, default=20, help="Number of entries.")
    history.add_argument("--json", action="store_true", help="Print results as JSON.")

    info = sub.add_parser("info", help="Show metadata for a URL.")
    info.add_argument("url")
    _add_common_options(info)

    config = sub.add_parser("config", help="Show or change saved settings.")
    config.add_argument("action", choices=["show", "set", "get", "reset"], nargs="?", default="show")
    config.add_argument("key", nargs="?")
    config.add_argument("value", nargs="?")
    config.add_argument("--config-file", help="Use a custom config file.")

    doctor = sub.add_parser("doctor", help="Show environment and dependency status.")

    sub.add_parser("menu", help="Start the interactive menu.")
    return parser


def _cfg(config: Optional[Config], key: str, default: Any = None) -> Any:
    if config is None:
        return DEFAULTS.get(key, default)
    return config.get(key, default)


def _make_downloader(args: argparse.Namespace, config: Optional[Config]) -> MVDownloader:
    retries = args.retries if getattr(args, "retries", None) is not None else _cfg(config, "retries", 3)
    timeout = (
        args.socket_timeout
        if getattr(args, "socket_timeout", None) is not None
        else _cfg(config, "socket_timeout", 30)
    )
    return MVDownloader(
        output_dir=args.output_dir or _cfg(config, "output_dir", "."),
        proxy=args.proxy if getattr(args, "proxy", None) is not None else _cfg(config, "proxy"),
        retries=int(retries),
        quiet=getattr(args, "quiet", False),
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
    )


def _print_results(results: List[Any], as_json: bool) -> int:
    if as_json:
        print(json.dumps([r.as_dict() for r in results], ensure_ascii=False, indent=2))
    else:
        for result in results:
            if result.ok:
                print(f"OK: {result.path}")
            else:
                print(f"FAILED: {result.url} - {result.error}", file=sys.stderr)
    return 0 if all(r.ok for r in results) else 1


def _run_command(args: argparse.Namespace) -> int:
    if args.command == "config":
        return _run_config(args)
    if args.command == "doctor":
        return _run_doctor()
    if args.command == "menu":
        from .menu import interactive_menu

        interactive_menu()
        return 0

    config: Optional[Config] = None
    if not getattr(args, "no_config", False):
        config = Config(getattr(args, "config_file", None))

    if args.command == "history":
        history_file = getattr(args, "file", None) or _cfg(config, "history_file")
        entries: List[dict] = []
        if history_file:
            entries = MVDownloader(history_file=history_file).history(limit=args.limit)
        if args.json:
            print(json.dumps(entries, ensure_ascii=False, indent=2))
        else:
            for item in entries:
                status = "OK" if item.get("ok") else "FAILED"
                target = item.get("path") or item.get("url")
                print(f"{item.get('timestamp', '?')}  {status}  {target}")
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
            for row in rows:
                size = format_bytes(row.get("filesize"))
                print(
                    f"{row.get('format_id') or '?':>6}  {row.get('ext') or '?':<5}  "
                    f"{row.get('resolution'):<12}  {str(row.get('vcodec'))[:8]:<8}  "
                    f"{size:>9}  {row.get('note') or ''}"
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
        media_type = MediaType.VIDEO
    elif args.command == "playlist":
        results = [
            dl.playlist(
                args.url,
                fmt=args.format or _cfg(config, "audio_format", "mp3"),
                quality=args.audio_quality or _cfg(config, "audio_quality", "320"),
                metadata=not args.no_metadata,
            )
        ]
        return _print_results(results, json_output)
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
        return _print_results(results, json_output)
    elif args.command == "preview":
        return _print_results([dl.preview(args.url, duration=args.duration)], json_output)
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
        )
    elif args.command == "chapters":
        return _print_results(
            [dl.chapters(args.url, quality=args.quality, fmt=args.format)], json_output
        )
    elif args.command == "thumbnail":
        return _print_results(
            [
                dl.thumbnail(
                    args.url, all_thumbnails=args.all_thumbnails, convert=args.convert
                )
            ],
            json_output,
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
        return _print_results(results, json_output)
    else:
        raise MVDError(f"Unknown command: {args.command}")

    jobs = getattr(args, "jobs", 1) or 1
    if len(args.urls) > 1 and jobs > 1:
        results = dl.parallel(args.urls, media_type=media_type, max_workers=jobs, **kwargs)
    else:
        results = [dl.download(url, media_type=media_type, **kwargs) for url in args.urls]
    return _print_results(results, json_output)


def _run_config(args: argparse.Namespace) -> int:
    config = Config(getattr(args, "config_file", None))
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


def _run_doctor() -> int:
    try:
        import yt_dlp

        ytdlp_version = getattr(yt_dlp.version, "__version__", "unknown")
    except Exception as exc:  # pragma: no cover - depends on environment
        ytdlp_version = f"missing ({exc})"
    ffmpeg = find_ffmpeg()
    print(f"mv-downloader : {__version__}")
    print("author        : MrAmirRezaie (https://github.com/MrAmirR3zaie)")
    print(f"python        : {sys.version.split()[0]}")
    print(f"yt-dlp        : {ytdlp_version}")
    print(f"ffmpeg        : {ffmpeg or 'not found'}")
    print(f"ffmpeg works  : {'yes' if check_ffmpeg() else 'no'}")
    print(f"config file   : {default_config_path()}")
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
    try:
        return _run_command(args)
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    except (MVDError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
