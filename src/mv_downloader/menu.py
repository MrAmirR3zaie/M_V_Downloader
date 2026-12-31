"""Interactive menu for MV Downloader."""

from __future__ import annotations

import logging

from .downloader import MVDownloader
from .models import MediaType

logger = logging.getLogger("mv_downloader")

MENU = """
Welcome to MV Downloader! (author: MrAmirRezaie - https://github.com/MrAmirR3zaie)
 1. Download a single track
 2. Download a playlist
 3. Download a video
 4. Download subtitles
 5. Download multiple tracks in parallel
 6. Download video with embedded subtitles
 7. Download audio from a video
 8. Download video with custom quality
 9. Download video with resume support
10. Download with a speed limit
11. Download video with advanced settings
12. Download subtitles in multiple languages
13. Schedule a download
14. Download a video preview
15. Download a compressed video
16. Exit
17. Download a clip (time range)
18. Download a thumbnail
19. Search YouTube
"""


def _ask(prompt: str, default: str = "") -> str:
    value = input(prompt).strip()
    return value or default


def _ask_common() -> tuple:
    url = _ask("Enter the URL: ")
    proxy = _ask("Proxy (leave blank for none): ") or None
    output_dir = _ask("Output directory [Default: current directory]: ", ".")
    return url, proxy, output_dir


def _report(result) -> None:
    if result.ok:
        print(f"Success! File: {result.path}")
    else:
        print(f"Failed: {result.error}")


def interactive_menu() -> None:
    """Run the old-style interactive menu."""
    while True:
        print(MENU)
        choice = input("Enter your choice (1-19, 16 to exit): ").strip()
        if choice == "16":
            print("Exiting...")
            return
        try:
            _handle(choice)
        except KeyboardInterrupt:
            print("\nDownload cancelled by the user.")
        except Exception as exc:  # keep the menu alive
            print(f"An error occurred: {exc}")


def _handle(choice: str) -> None:
    if choice == "1":
        url, proxy, out = _ask_common()
        fmt = _ask("Output format (mp3/m4a/wav/aac/flac/ogg) [Default: mp3]: ", "mp3")
        _report(MVDownloader(out, proxy=proxy).music(url, fmt=fmt))
    elif choice == "2":
        url, proxy, out = _ask_common()
        fmt = _ask("Output format [Default: mp3]: ", "mp3")
        _report(MVDownloader(out, proxy=proxy).playlist(url, fmt=fmt))
    elif choice == "3":
        url, proxy, out = _ask_common()
        quality = _ask("Video quality (1080/720/480) [Default: best]: ", "best")
        fmt = _ask("Format (mp4/mkv/webm) [Default: mp4]: ", "mp4")
        _report(MVDownloader(out, proxy=proxy).video(url, quality=quality, fmt=fmt))
    elif choice == "4":
        url, proxy, out = _ask_common()
        _report(MVDownloader(out, proxy=proxy).subtitles(url))
    elif choice == "5":
        urls = input("Enter URLs separated by space: ").split()
        proxy = _ask("Proxy (leave blank for none): ") or None
        out = _ask("Output directory [Default: current directory]: ", ".")
        results = MVDownloader(out, proxy=proxy).parallel(urls, MediaType.MUSIC)
        for result in results:
            _report(result)
    elif choice == "6":
        url, proxy, out = _ask_common()
        quality = _ask("Video quality [Default: best]: ", "best")
        _report(MVDownloader(out, proxy=proxy).video(url, quality=quality, embed_subs=True))
    elif choice == "7":
        url, proxy, out = _ask_common()
        fmt = _ask("Audio format [Default: mp3]: ", "mp3")
        _report(MVDownloader(out, proxy=proxy).audio(url, fmt=fmt))
    elif choice == "8":
        url, proxy, out = _ask_common()
        quality = _ask("Video quality [Default: best]: ", "best")
        _report(MVDownloader(out, proxy=proxy).video(url, quality=quality))
    elif choice == "9":
        url, proxy, out = _ask_common()
        quality = _ask("Video quality [Default: best]: ", "best")
        dl = MVDownloader(out, proxy=proxy)
        _report(dl.video(url, quality=quality, continuedl=True))
    elif choice == "10":
        url, proxy, out = _ask_common()
        limit = _ask("Speed limit (e.g. 1M) [Default: 1M]: ", "1M")
        _report(MVDownloader(out, proxy=proxy, rate_limit=limit).music(url))
    elif choice == "11":
        url, proxy, out = _ask_common()
        quality = _ask("Video quality [Default: best]: ", "best")
        codec = _ask("Codec (h264/vp9) [Default: h264]: ", "h264")
        fps = _ask("Max framerate [Default: 30]: ", "30")
        _report(
            MVDownloader(out, proxy=proxy).video(
                url, quality=quality, codec=codec, framerate=fps
            )
        )
    elif choice == "12":
        url, proxy, out = _ask_common()
        langs = _ask("Languages (comma separated) [Default: en]: ", "en")
        _report(
            MVDownloader(out, proxy=proxy).subtitles(
                url, languages=[lang.strip() for lang in langs.split(",") if lang.strip()]
            )
        )
    elif choice == "13":
        url, proxy, out = _ask_common()
        when = _ask("Scheduled time (YYYY-MM-DD HH:MM:SS), blank for now: ")
        _report(MVDownloader(out, proxy=proxy).schedule(url, when or None))
    elif choice == "14":
        url, proxy, out = _ask_common()
        duration = int(_ask("Preview duration in seconds [Default: 10]: ", "10"))
        _report(MVDownloader(out, proxy=proxy).preview(url, duration=duration))
    elif choice == "15":
        url, proxy, out = _ask_common()
        crf = int(_ask("Compression level 0-51 [Default: 23]: ", "23"))
        _report(MVDownloader(out, proxy=proxy).compressed_video(url, crf=crf))
    elif choice == "17":
        url, proxy, out = _ask_common()
        start = _ask("Start time (e.g. 1:30): ", "0")
        end = _ask("End time (e.g. 2:00, blank for the end): ")
        quality = _ask("Video quality [Default: best]: ", "best")
        _report(
            MVDownloader(out, proxy=proxy).clip(
                url, start=start, end=end or None, quality=quality
            )
        )
    elif choice == "18":
        url, proxy, out = _ask_common()
        _report(MVDownloader(out, proxy=proxy).thumbnail(url))
    elif choice == "19":
        query = _ask("Search query: ")
        limit = int(_ask("Number of results [Default: 5]: ", "5"))
        for index, item in enumerate(MVDownloader(quiet=True).search(query, limit=limit), 1):
            print(f"{index}. {item.get('title')} - {item.get('url')}")
    else:
        print("Invalid choice. Please try again.")
