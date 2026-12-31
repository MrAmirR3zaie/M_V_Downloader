# MV Downloader

`mv-downloader` is a Python library and command line tool for downloading music, video,
audio, subtitles, playlists, clips, thumbnails and chapters from YouTube and every other
site supported by [yt-dlp](https://github.com/yt-dlp/yt-dlp).

Author: **MrAmirRezaie** · GitHub: [MrAmirR3zaie](https://github.com/MrAmirR3zaie)

- Clean, typed library API with one `MVDownloader` class.
- Full command line interface with subcommands, batch files, search and JSON output.
- Persistent user settings (format, proxy, output directory, quality, headers and more).
- Automatic retries, rate limits, proxy, cookies, custom headers, download archive and
  download history.
- Audio tags and cover art for MP3, M4A, MP4, FLAC, OGG and Opus.
- Clip a time range, split by chapters, download thumbnails, search YouTube, list formats.
- SponsorBlock removal, embedded subtitles and embedded cover art for videos.
- Backwards compatible with the old `Downloader.py` functions.
- Ships `py.typed` for type checkers.
- Optional marshal-based protection build for core modules (`tools/obfuscate.py`).

## Installation

```bash
pip install mv-downloader
```

ffmpeg is needed for audio extraction, merging and compression. The library checks for it
and raises `FFmpegNotFoundError` when it is missing. Set `FFMPEG_BINARY` or pass
`ffmpeg_location` if ffmpeg is not on `PATH`.

For development:

```bash
pip install -e ".[dev]"
```

## Library usage

```python
from mv_downloader import MVDownloader

dl = MVDownloader(output_dir="downloads", retries=3)

# Audio track as MP3 (320 kbps) with tags and cover art
result = dl.music("https://www.youtube.com/watch?v=XXXX", fmt="mp3")
print(result.ok, result.path)

# Video up to 1080p, MP4 container, embedded English subtitles and cover art
dl.video("https://www.youtube.com/watch?v=XXXX", quality=1080, fmt="mp4",
         embed_subs=True, subtitle_languages=["en"], embed_thumbnail=True)

# Remove sponsor segments and save the metadata JSON
dl.video("https://www.youtube.com/watch?v=XXXX", sponsorblock=True, write_info_json=True)

# Audio extracted from a video
dl.audio("https://www.youtube.com/watch?v=XXXX", fmt="flac")

# Subtitles only (no media download)
dl.subtitles("https://www.youtube.com/watch?v=XXXX", languages=["en", "fa"])

# Whole playlist
dl.playlist("https://www.youtube.com/playlist?list=XXXX", fmt="mp3")

# First 10 seconds of a video
dl.preview("https://www.youtube.com/watch?v=XXXX", duration=10)

# A clip from 1:30 to 2:00
dl.clip("https://www.youtube.com/watch?v=XXXX", start="1:30", end="2:00", quality=1080)

# Split a video into one file per chapter
dl.chapters("https://www.youtube.com/watch?v=XXXX")

# Cover image only
dl.thumbnail("https://www.youtube.com/watch?v=XXXX", convert="jpg")

# Compressed video (CRF 0-51, lower is better quality)
dl.compressed_video("https://www.youtube.com/watch?v=XXXX", quality=720, crf=28)

# Metadata without downloading
info = dl.info("https://www.youtube.com/watch?v=XXXX")
print(info["title"], info["duration"])

# Search YouTube (no download)
for item in dl.search("python tutorial", limit=5):
    print(item["title"], item["url"])

# List available formats of a URL
for row in dl.formats("https://www.youtube.com/watch?v=XXXX"):
    print(row["format_id"], row["resolution"], row["ext"])

# Several URLs at the same time
results = dl.parallel(
    ["https://www.youtube.com/watch?v=A", "https://www.youtube.com/watch?v=B"],
    max_workers=4,
)

# Batch from a list and/or a text file (one URL per line, '#' comments allowed)
results = dl.batch(urls=["https://www.youtube.com/watch?v=A"],
                   urls_file="urls.txt", media_type="music", max_workers=3)

# Schedule for a later time (use dl.cancel() from another thread to stop)
dl.schedule("https://www.youtube.com/watch?v=XXXX", "2026-12-31 20:00:00")
```

Every download method returns a `DownloadResult` with `ok`, `path`, `title`, `error` and
`info`. Errors do not raise by default, so batch jobs can continue.

Useful constructor arguments:

| Argument | Meaning |
| --- | --- |
| `output_dir` | Default output directory. |
| `proxy` | Proxy URL, e.g. `socks5://user:pass@host:port`. |
| `retries` | Retries per download (default 3). |
| `rate_limit` | Speed limit, e.g. `"1M"`. |
| `cookies_from_browser` | Load cookies from `chrome`, `firefox`, ... |
| `cookiefile` | Path of a Netscape cookie file. |
| `concurrent_fragments` | Parallel fragment downloads. |
| `progress_hook` | Callable that receives yt-dlp progress dicts. |
| `ffmpeg_location` | Path of the ffmpeg binary. |
| `headers` | Extra HTTP headers as a dict. |
| `user_agent` | HTTP User-Agent. |
| `download_archive` | File that records finished videos to skip them next time. |
| `history_file` | JSON lines file with every result; read it with `dl.history()`. |
| `no_overwrites` | Never overwrite an existing file. |
| `restrict_filenames` | ASCII-only file names. |
| `socket_timeout` | Network timeout in seconds. |
| `filename_template` | Default output name template, e.g. `"%(title)s.%(ext)s"`. |
| `quiet` | Hide yt-dlp output. |

You can also create a downloader from saved settings:

```python
from mv_downloader import Config, MVDownloader

dl = MVDownloader.from_config(Config(), retries=5)
```

## Command line

```bash
mv-downloader music "URL" -f mp3 -o downloads
mv-downloader video "URL" -r 1080 -f mp4 --embed-subs --sub-langs en,fa
mv-downloader video "URL" --embed-thumbnail --sponsorblock --write-info-json
mv-downloader playlist "URL" -f mp3
mv-downloader subtitles "URL" -l en,fa
mv-downloader preview "URL" -d 10
mv-downloader clip "URL" --start 1:30 --end 2:00 -r 1080
mv-downloader chapters "URL"
mv-downloader thumbnail "URL" --convert jpg
mv-downloader search "query" -n 5
mv-downloader formats "URL"
mv-downloader batch -a urls.txt -t music -j 4
mv-downloader history -n 10
mv-downloader info "URL"
mv-downloader doctor
mv-downloader config show
mv-downloader config set audio_format flac
mv-downloader menu        # old interactive menu
```

Common options: `-o/--output-dir`, `--proxy`, `--retries`, `--rate-limit`,
`--cookies-from-browser`, `--cookiefile`, `--concurrent-fragments`, `--ffmpeg-location`,
`--download-archive`, `--history-file`, `--user-agent`, `-H/--header KEY:VALUE`,
`--socket-timeout`, `--no-overwrites`, `--restrict-filenames`, `--no-playlist`,
`--config-file`, `--no-config`, `-q/--quiet`, `-v/--verbose`, `--json`, `--version`.

You can also run `python -m mv_downloader ...`. The old script still works:
`python Downloader.py`.

## Settings file

`Config` stores settings in JSON:

- Linux: `~/.config/mv-downloader/config.json`
- macOS: `~/Library/Application Support/mv-downloader/config.json`
- Windows: `%APPDATA%\mv-downloader\config.json`

```python
from mv_downloader import Config

cfg = Config()
cfg.set("audio_format", "flac")
print(cfg.get("proxy"))
```

## Old functions

`mv_downloader.compat` (and `Downloader.py`) still expose the version 1 functions such as
`download_music`, `download_video`, `download_subtitles`, `download_playlist`,
`download_parallel`, `scheduled_download` and `download_compressed_video`. New helpers:
`download_clip`, `download_thumbnail`, `search_videos`, `download_batch`, `list_formats`.

## Protected build

`tools/obfuscate.py` builds a protected copy of the package:

```bash
python tools/obfuscate.py --branding-only      # refresh the encoded author record
python tools/obfuscate.py --wheel              # marshal mode, wheel in dist/
python tools/obfuscate.py --mode source --wheel
```

- The author identity in `_branding.py` is a compressed marshal record. It is checked on
  import; removing or replacing the author name raises `BrandingError`.
- Core modules (`downloader`, `metadata`, `utils`, `config`, `cli`, `menu`) are stored as
  compressed marshal bytecode behind a small loader. Plain source of those modules is not
  in the protected wheel.
- Marshal bytecode depends on the Python version that runs the tool. Build the protected
  wheel with the oldest Python version you want to support.
- Obfuscation raises the cost of copying code. It is not a security boundary.
- Publish wheels from `dist/` after building from the protected staging folder. Keep the
  readable source tree for maintenance and for source distributions.

## Limitations

- Automatic ffmpeg installation was removed. Install ffmpeg with your package manager.
- Downloading may break when a site changes. Keep `yt-dlp` up to date:
  `pip install -U yt-dlp`.
- Download only content you have the right to download.

## Publish to PyPI

```bash
python tools/obfuscate.py --wheel
twine check dist/*
twine upload dist/*
```

The package name `mv-downloader` must be available on PyPI. If it is taken, change `name`
in `pyproject.toml`.

## License

**MV Downloader Attribution License 1.0** (`LICENSE`). This is a source-available license.
Every copy, fork, modification and published version must keep the author name
**MrAmirRezaie** and a link to **https://github.com/MrAmirR3zaie**. Publishing the
project or a derivative without that attribution is not allowed. The license is not an
OSI-approved open source license.

## Contact

- Author: MrAmirRezaie
- Email: MrAmirRezaie70@gmail.com
- Telegram: [@MrAmirRezaie](https://t.me/MrAmirRezaie)
- GitHub: [MrAmirR3zaie](https://github.com/MrAmirR3zaie)
