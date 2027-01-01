# MediaVault

`mediavault` is a Python library and command line tool for downloading music, video,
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
- Progress bar, dry run, playlist range and filters, channel download and a resumable queue.
- Live streams, GIF, local ffmpeg edits, lyrics, subtitle translation, Whisper transcripts,
  comments and notifications.
- Desktop window with live progress, queue, history and settings; optional drag and drop
  and system tray.
- Smart quality profiles, RSS/podcast feeds, playlist and channel sync, storage manager.
- Event system, signed webhooks, retry policy, async library API.
- AES-GCM encryption, cloud backup (WebDAV, Dropbox, Google Drive, S3), config export/import.
- Local web page and REST API with API key auth, rate limit, OpenAPI and async jobs.
- SQLite database, media library with ffprobe metadata and covers, and a full web dashboard
  with live WebSocket progress (3.0).
- Multi-user auth with roles, hashed tokens, device pairing, audit log and SSRF guard (3.0).
- Time-window scheduler, parallel SQLite queue, direct HTTP downloads with resume and
  optional torrent support (`mediavault[torrent]`, 3.0).
- Media tools: scene detection, smart compression, delogo, conversion queue with platform
  presets, more extractors (Spotify metadata, TikTok, Twitter/X) (3.0).
- Distributed workers, typed plugins with trust rules, OAuth for Google Drive and Dropbox,
  analytics reports, verified ZIP backups (3.0).
- Desktop themes, library tab, ffplay-based player tab and tray progress (3.0).
- Self update of MediaVault with backup and rollback.
- Ships `py.typed` for type checkers.
- Optional marshal-based protection build for core modules (`tools/obfuscate.py`).

## Installation

```bash
pip install mediavault
```

ffmpeg is needed for audio extraction, merging and compression. The library checks for it
and raises `FFmpegNotFoundError` when it is missing. Set `FFMPEG_BINARY` or pass
`ffmpeg_location` if ffmpeg is not on `PATH`.

Optional extras:

```bash
pip install "mediavault[crypto]"   # encryption (cryptography)
pip install "mediavault[tray]"     # system tray icon (pystray, Pillow)
pip install "mediavault[cloud]"    # S3 backup (boto3)
pip install "mediavault[gui]"      # drag and drop (tkinterdnd2)
pip install "mediavault[whisper]"  # speech to text (faster-whisper)
pip install "mediavault[torrent]"  # BitTorrent (libtorrent)
pip install "mediavault[all]"      # all optional runtime extras
```

WebDAV, Dropbox and Google Drive backup need no extra.

For development:

```bash
pip install -e ".[dev]"
```

## Library usage

```python
from mediavault import MVDownloader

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
from mediavault import Config, MVDownloader

dl = MVDownloader.from_config(Config(), retries=5)
```

## Command line

```bash
mediavault music "URL" -f mp3 -o downloads
mediavault video "URL" -r 1080 -f mp4 --embed-subs --sub-langs en,fa
mediavault video "URL" --embed-thumbnail --sponsorblock --write-info-json
mediavault playlist "URL" -f mp3
mediavault subtitles "URL" -l en,fa
mediavault preview "URL" -d 10
mediavault clip "URL" --start 1:30 --end 2:00 -r 1080
mediavault chapters "URL"
mediavault thumbnail "URL" --convert jpg
mediavault search "query" -n 5
mediavault formats "URL"
mediavault batch -a urls.txt -t music -j 4
mediavault history -n 10
mediavault info "URL"
mediavault doctor
mediavault config show
mediavault config set audio_format flac
mediavault menu        # old interactive menu
```

Common options: `-o/--output-dir`, `--proxy`, `--retries`, `--rate-limit`,
`--cookies-from-browser`, `--cookiefile`, `--concurrent-fragments`, `--ffmpeg-location`,
`--download-archive`, `--history-file`, `--user-agent`, `-H/--header KEY:VALUE`,
`--socket-timeout`, `--no-overwrites`, `--restrict-filenames`, `--no-playlist`,
`--config-file`, `--no-config`, `-q/--quiet`, `-v/--verbose`, `--json`, `--version`.

You can also run `python -m mediavault ...`. The old script still works:
`python Downloader.py`.

## Settings file

`Config` stores settings in JSON:

- Linux: `~/.config/mediavault/config.json`
- macOS: `~/Library/Application Support/mediavault/config.json`
- Windows: `%APPDATA%\mediavault\config.json`

```python
from mediavault import Config

cfg = Config()
cfg.set("audio_format", "flac")
print(cfg.get("proxy"))
```

## Old functions

`mediavault.compat` (and `Downloader.py`) still expose the version 1 functions such as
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

## New in 3.0.1

- **Parallel queue run**: `mediavault queue run -j 4` uses several workers (default from
  `queue_concurrency`).
- **Per-job speed limit**: `mediavault queue add URL --rate-limit 2M` keeps the limit with
  the job. REST: `POST /api/queue/add` with `speed_limit`.
- **Queue time window**: `mediavault queue run --window "23:00-06:00"` or config
  `queue_window`. Jobs do not start outside the window.
- **Automatic retry**: `mediavault queue run --max-attempts 3` (or config
  `queue_max_attempts`) retries failed jobs until the limit.
- **Power off after the queue**: `mediavault queue run --shutdown` turns off the computer
  when the queue finishes on Windows, macOS or Linux.
- **REST API**: `POST /api/queue/run` accepts `concurrency`, `max_attempts` and `retry_failed`.
- **Windows fix**: `tzdata` is installed on Windows and UTC time zones work without a
  system time zone database.

## New in 3.0.0

- **SQLite library and database**: `mediavault db init`, `migrate`, `backup`, `restore`;
  `mediavault library scan --dir ~/Videos`, `library list --query ...`, covers, rename and delete.
- **Web dashboard**: `mediavault serve --db ... --scheduler` serves a full dashboard with live
  WebSocket progress, queue, library, analytics, conversions, backups, scheduler, users,
  devices, tokens, plugins and audit log. See [docs/phase2.md](docs/phase2.md).
- **Multi-user auth**: roles (`admin`, `editor`, `viewer`), hashed tokens, device pairing,
  audit log and SSRF guard; old API key and no-user local mode still work.
- **Scheduler and queue**: `mediavault schedule set --windows "mon-fri 02:00-06:00" --tz Asia/Tehran`,
  parallel SQLite queue, retries and priorities.
- **Direct and torrent**: `mediavault direct URL --parts 4 --recover`; optional
  `mediavault torrent add MAGNET` needs `pip install "mediavault[torrent]"`.
- **Media tools**: `mediavault media scenes|split|silence|compress|cover|delogo`,
  `mediavault conversions add FILE --preset telegram_small` and `conversions run`.
- **More extractors**: YouTube, Instagram, TikTok, Twitter/X, yt-dlp sites and metadata-only
  Spotify (oEmbed/Web API, no DRM bypass).
- **Workers, plugins, OAuth**: `mediavault workers register`, `mediavault worker`, plugin
  types and trust rules, `mediavault oauth login google|dropbox` with your own client IDs.
- **Analytics and backups**: `mediavault analytics summary|export`, `mediavault dbbackup create|verify|restore`.
- **Desktop window**: light/dark/system themes, Library tab, ffplay Player tab (pause, stop,
  fullscreen, seek, speed, volume, subtitles) and tray progress.

## New in 2.4.0

- **Desktop window**: `mediavault gui` has Download, Queue, History and Settings tabs. It
  shows size, speed, ETA and percent for each download and can pause, resume and cancel
  downloads. Drag and drop needs `mediavault[gui]`; the tray icon needs `mediavault[tray]`.
- **Smart quality**: `--quality-profile best|compatible|smallest|iphone|android|tablet|desktop|audio_only`
  or a saved preset. Library: `mediavault.quality`.
- **RSS and podcasts**: `mediavault rss add URL --dir podcasts`, `rss check`, `rss due`,
  `rss history`, `rss start`. RSS 2.0, RSS 1.0 and Atom are supported.
- **Playlist and channel sync**: `mediavault sync add URL -t music --interval 120`,
  `sync run`, `sync due`, `sync history`, `sync start`. Only new items are downloaded.
- **Events and webhooks**: `EventBus` emits start, progress, completed, failed, paused,
  resumed, cancelled and conversion events. `WebhookSender` signs requests with HMAC-SHA256
  and retries with backoff. CLI: `--webhook URL --webhook-secret SECRET`.
- **Retry policy**: transient errors are retried with exponential backoff; permanent errors
  (403, private video, invalid URL, ...) fail at once. Config: `retry_base_delay`,
  `retry_max_delay`.
- **Async API**: `AsyncMVDownloader` runs download methods in worker threads and supports
  `parallel`, `iter_progress` and cancel on task cancellation.
- **Encryption**: `mediavault encrypt FILE|FOLDER` and `decrypt` use AES-GCM with
  PBKDF2-HMAC-SHA256. The password comes from `MVD_ENCRYPTION_PASSWORD` or `--password-env`.
- **Cloud backup**: `mediavault backup run ./downloads --provider webdav --url ... --user ...`.
  Providers: `webdav`, `dropbox`, `gdrive`, `s3`. Unchanged files are skipped and the remote
  size is checked.
- **Storage manager**: `mediavault storage report|duplicates|large|temp|cleanup PATH`.
  `cleanup` is a preview unless you add `--yes`.
- **Config sync**: `mediavault config export --out file.json` and `config import --in file.json`.
  Secrets are written as `***` and local secrets are kept on import.
- **Conversion presets**: `mediavault presets list|save|delete` and
  `mediavault convert FILES --preset NAME -o DIR -j 2`.
- **Subtitle tools**: `mediavault subs convert|resync|batch` between SRT, VTT and ASS.
- **More ffmpeg edits**: `edit cut`, `edit aspect`, `edit social`, `edit fade`,
  `edit convert-codec`, `edit detect-silence`, and `--watermark-scale`.
- **Autostart**: `mediavault autostart enable|disable|status` on Linux, macOS and Windows.
- **Self update**: `mediavault update --app` backs up the current version, installs the new
  one and rolls back if it fails to import. Your settings stay.
- **REST API**: `serve --api-key` (or `MVD_API_KEY`) turns on `X-API-Key` / Bearer auth;
  `--api-rate-limit` sets requests per minute; `GET /openapi.json` describes the API.
  Async jobs use `POST /api/download` with `"async": true` and `GET /api/downloads`. Lists
  support `limit`, `offset` and `total`. `GET /api/files` only reads the output folder.
- **Docker**: `Dockerfile`, `docker-compose.yml` and `docs/docker.md`.
- **Docs**: full pages under `docs/`, see [docs/](docs/index.md).

## New in 2.2.0

- **Progress bar**: `TerminalProgress` shows a live bar with size, speed and ETA.
  Disable it with `--no-progress`.
- **Dry run**: `--dry-run` or `MVDownloader(dry_run=True)` checks the URL and options without
  writing files.
- **Playlist range and filters**: `--items 1:5`, `--match-title REGEX`, `--min-duration`,
  `--max-duration`. Also in the library: `dl.playlist(..., items="1:5")`.
- **Channel download**: `mediavault channel URL --items 1:10` or `dl.channel(url)`.
- **Download queue**: `queue add URL... -t music -f mp3`, `queue list`, `queue run -n 3
  --retry-failed`, `queue clear --all`, `queue remove --id ID`. Jobs that were running when the
  program stopped go back to pending, so `queue run` continues the same queue. Library:
  `DownloadQueue(path).add(...)`, `.run(downloader)`.
- **Live streams**: `mediavault live URL -d 600` or `dl.live(url, duration=600)`.
- **GIF**: `mediavault gif URL --start 10 -d 3 --width 480` or `dl.gif(url, ...)`.
- **Local ffmpeg edits**: `mediavault edit speed|crop|watermark|loudnorm|remove-audio|
  extract-audio|merge-audio|split-audio|gif SRC [DST]`. Library module: `mediavault.ffmpeg_tools`.
- **Lyrics**: `mediavault lyrics URL` finds lyrics on LRCLIB and saves a `.lrc` file.
- **Subtitle translation**: `mediavault translate-subs URL --to fa` (MyMemory API).
  You can pass your own translator in the library.
- **Speech to text**: `mediavault transcript URL --model base` uses Whisper; install it with
  `pip install "mediavault[whisper]"`.
- **Comments**: `mediavault comments URL -n 20`.
- **Notifications**: `--notify-system`, `--telegram TOKEN:CHAT_ID`, or email via `notify()`.
- **Proxy and User-Agent rotation**: `--proxies URL1,URL2`, `--user-agents UA1,UA2`.
- **Better errors**: failed results include a `hint` with a likely fix.
- **Maintenance**: `mediavault update` updates yt-dlp, `update --check` compares the
  installed version with PyPI, `update --ffmpeg` installs a local ffmpeg build if needed.
- **Plugins**: files in `~/.config/mediavault/plugins/` or `./mediavault_plugins/` can define
  `before_download`, `after_download`, `on_error` and `register` hooks.
- **Desktop window**: `mediavault gui` (needs Tkinter).
- **Local web page and REST API**: `mediavault serve --host 127.0.0.1 --port 8765`.
  Endpoints: `GET /`, `GET /api/health`, `GET /api/history`, `POST /api/download`.
- **Persian CLI messages**: `mediavault --lang fa ...` or `config set language fa`.
- **CI and docs**: `.github/workflows/ci.yml`, `docs/` and `mkdocs.yml`.

### New in 2.3.0

- **Queue priority and time**: `queue add URL --priority 5 --at "2026-12-31 22:00:00"`.
  Higher priority runs first; jobs wait for their time. `queue partial` shows unfinished
  `*.part` files and their size, so you can see partial progress after closing the CLI.
  `queue run` continues the same files (resume).
- **Parallel parts over proxies**: `mediavault chunks URL --parts 4 --proxies "http://p1,http://p2"`
  downloads a direct link in byte ranges with a different proxy per part. Library:
  `dl.chunked(url, parts=4)` or `download_in_chunks(...)`.
- **Temporary link renewal**: every retry starts a new yt-dlp extraction, so expired
  signed links get a fresh URL.
- **Automatic conversion**: `--convert-to mp3|mp4|...` converts the result with ffmpeg
  after download. Library: `MVDownloader(convert_to="mp3")`.
- **Clip modes**: `clip --mode audio|video|both` keeps only the sound or only the picture.
- **Join files**: `mediavault concat out.mp4 part1.mp4 part2.mp4`.
- **More ffmpeg edits**: `edit burn-subs --subs file.srt`, `edit remove-silence`,
  `edit resize-image --width --height --quality`, `edit add-text --text` (fade-in),
  `edit resize-video`, `edit rotate-video`, `edit compress --crf --preset --gpu`
  (hardware encoder if available).
- **Summaries and chapters**: `mediavault summarize URL` writes a short summary and a
  chapter list from the subtitles. Library: `summarize_text`, `build_chapters`.
- **Title and description help**: `mediavault suggest URL`.
- **Translation fallback and memory**: `translate-subs` tries MyMemory, LibreTranslate and
  Lingva in turn. `--memory` is not needed on the CLI: use
  `translate_srt_file(..., service="auto", memory="memory.json")` in the library.
- **Language detection and subtitle search**: `detect_language(text)` and
  `mediavault search-subs "words" -d folder`.
- **History search**: `mediavault history --search "song"`.
- **Web UI upgrade**: live progress through WebSocket (`/ws`), queue controls, settings
  editor (`GET/POST /api/config`), queue API and `/api/progress`.
- **Shell completion**: `mediavault completion bash|zsh|fish`.
- **Interactive format picker**: `mediavault pick URL` lists formats and asks for one.
- **Encrypted cookie vault**: `mediavault vault save NAME cookies.txt`, `list`,
  `export NAME --out cookies.txt`, `remove NAME`. Set `MVD_VAULT_PASSWORD`. Use the
  cookies with `--cookiefile vault://NAME` on the CLI or `cookiefile="vault://NAME"` in
  the library. Cookies are decrypted to a temporary file and removed after the download.
- **Health and bug report**: `mediavault health`, `mediavault report-issue "Title" --error "..."`.
- **Release automation**: `.github/workflows/publish.yml` (PyPI on tag),
  `.github/workflows/build-apps.yml` (PyInstaller app for Linux, macOS, Windows),
  `.github/workflows/docs.yml` (GitHub Pages).
- **Docs online**: `docs/fa/index.md`, `docs/privacy.md`, `docs/legal.md` and `mkdocs.yml`.

### Common options added in 2.2.0

`--dry-run`, `--no-progress`, `--max-filesize`, `--no-resume`, `--proxies`, `--user-agents`,
`--notify-system`, `--telegram TOKEN:CHAT_ID`, `--items`, `--match-title`, `--min-duration`,
`--max-duration`.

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

The package name `mediavault` must be available on PyPI. If it is taken, change `name`
in `pyproject.toml`.

## License

**MediaVault Attribution License 1.0** (`LICENSE`). This is a source-available license.
Every copy, fork, modification and published version must keep the author name
**MrAmirRezaie** and a link to **https://github.com/MrAmirR3zaie**. Publishing the
project or a derivative without that attribution is not allowed. The license is not an
OSI-approved open source license.

## Contact

- Author: MrAmirRezaie
- Email: MrAmirRezaie70@gmail.com
- Telegram: [@MrAmirRezaie](https://t.me/MrAmirRezaie)
- GitHub: [MrAmirR3zaie](https://github.com/MrAmirR3zaie)
