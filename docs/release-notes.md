# Release notes

## 3.0.1

### New features

- **Queue download upgrades**:
  - Parallel queue runs from the CLI: `queue run -j 4` (default from `queue_concurrency`).
  - Per-job speed limit: `queue add URL --rate-limit 2M` (also `speed_limit` in `POST /api/queue/add`).
  - Queue time window: `queue run --window "23:00-06:00"` or config `queue_window`; jobs do
    not start outside the window.
  - Automatic retry in one run: `queue run --max-attempts 3` or config `queue_max_attempts`;
    failed jobs return to pending until they reach the limit.
  - Power off after the queue finishes: `queue run --shutdown` (Windows, macOS, Linux).
  - REST API `POST /api/queue/run` accepts `concurrency`, `max_attempts` and `retry_failed`.
- **Windows fix**: added `tzdata` as a Windows dependency and a UTC fallback in `resolve_tz`,
  so time zones work on Windows (fixes CI failures).

### Notes

- `--shutdown` turns the computer off only after the queue runs at least one job. It is off
  by default and not stored in the config.

## 3.0.0

### New features

- **SQLite database**: `Database` and `open_database` with tables for queue, history, sync,
  library, users, tokens, devices, audit, analytics, conversions, workers, jobs, settings
  and schedule; JSON migration with backup; backup/restore; integrity checks; `db` CLI.
- **Media library**: `MediaLibrary` scan with ffprobe metadata, source detection, hashes,
  duplicate detection, search/filter/sort, rename, delete, cover images and stats.
- **Web dashboard**: new tab UI at `/` with live WebSocket progress, queue, library,
  analytics, conversions, backups, scheduler, users, devices, API keys, plugins, audit and
  settings; expanded REST endpoints and OpenAPI document.
- **Multi-user auth**: PBKDF2-SHA256 passwords, roles (`admin`, `editor`, `viewer`), hashed
  session and API tokens, device pairing codes and device tokens, audit log, login/logout
  and user management endpoints; legacy API key and no-user local mode stay compatible.
- **SSRF guard**: private, loopback and metadata URLs are blocked for remote/device requests.
- **Time-window scheduler**: day lists and ranges, overnight windows, IANA time zones,
  next-start calculation, check/run/daemon CLI and server endpoint; scheduler integrated
  into `serve --scheduler`.
- **Queue upgrades**: SQLite-backed queue, priorities, retries, leases, parallel workers
  (`run_parallel`) and job claiming; legacy JSON queue remains the default.
- **Direct downloads**: HTTP Range resume, parallel parts, speed limit, retries, checksum
  verification, network monitor and recovery of partial files (`direct` command).
- **Torrents (optional)**: `TorrentEngine` with `libtorrent`, magnet/torrent files, file
  selection, limits, pause/resume, seeding off by default, 16 KB/s upload cap.
- **Media tools**: scene detection and splitting, silence analysis, smart compression
  profiles (`podcast`, `lecture`, `voice`, `music-safe`, `trailer`), smart thumbnail/cover
  selection with text, delogo to a new file, conversion queue with platform presets
  (`youtube_1080`, `instagram_reels`, `telegram_small` and more), persistent jobs.
- **Extractors**: registry for YouTube, Instagram, TikTok, Twitter/X, generic yt-dlp sites
  and metadata-only Spotify (oEmbed/Web API; no DRM circumvention).
- **Plugins**: plugin types, trust rules for default folders, API version checks, enable/
  disable, description and entry-point loading.
- **Distributed workers**: worker registration, worker tokens, server queue, lease claim,
  result reporting, `workers` and `worker` CLI and API.
- **OAuth**: Google Drive and Dropbox authorization code with PKCE and local callback;
  encrypted token storage when `cryptography` is installed; cloud provider bridge.
- **Analytics**: download totals, bytes, formats, sources, quality and daily/weekly/monthly
  reports, errors, conversions, disk usage; CSV and JSON export; server endpoints.
- **Backups**: verified ZIP backups (manifest + SHA-256) of database and config, restore
  with verification, retention pruning, scheduled backups.
- **Desktop window**: light/dark/system themes, font size and Persian font fallback;
  Library tab; ffplay-based Player tab with pause, stop, fullscreen, seek, speed, volume
  and subtitles; tray progress icon and tooltip with open-downloads-folder action.
- **CLI**: new `db`, `users`, `library`, `direct`, `schedule`, `media`, `conversions`,
  `analytics`, `dbbackup`, `worker`, `workers`, `oauth`, `torrent`, `extractors` commands
  and `serve --db/--no-db/--scheduler`.
- **Tests**: new tests for every module (`test_v300.py`), GUI/player helpers
  (`test_gui_helpers.py`) and real ffmpeg media tools (`test_media_ffmpeg.py`).

### Notes

- Optional extras: `torrent` (`libtorrent`). OAuth needs your own client IDs. Playback
  needs `ffplay` from ffmpeg.
- Torrent and real-provider OAuth flows were not exercised in automated tests; GUI changes
  were compiled and unit-tested but not viewed on a desktop.

## 2.4.0

### New features

- **Desktop window**: Tkinter window with Download, Queue, History and Settings tabs, live
  progress table (size, speed, ETA, percent), pause/resume/cancel, multi-link paste, optional
  drag and drop (`mediavault[gui]`), optional system tray (`mediavault[tray]`), keyboard
  shortcuts and Persian RTL layout.
- **Clipboard and drag and drop**: `extract_urls` reads links from free text. The GUI uses it
  for paste and drag and drop.
- **Self update**: `mediavault update --app` backs up the running version, installs the new
  version from PyPI and rolls back when it fails to import.
- **Smart quality profiles**: `best`, `compatible`, `smallest`, `iphone`, `android`, `tablet`,
  `desktop`, `audio_only`, `custom`, plus saved presets.
- **RSS and podcast**: RSS 2.0, RSS 1.0 and Atom parsing, feed store, new episode check,
  download with resume and JSON lines history.
- **Playlist and channel sync**: jobs with interval, seen item ids, per item error isolation,
  history and a background scheduler.
- **API key auth, rate limit and OpenAPI**: `--api-key`/`MVD_API_KEY`, `X-API-Key` or Bearer,
  sliding window rate limit, `GET /openapi.json`.
- **Async jobs**: `POST /api/download` with `"async": true` and `/api/downloads` endpoints.
- **Pagination**: `limit`, `offset` and `total` on history, queue and sync lists.
- **Files endpoint**: `GET /api/files` limited to the output folder.
- **Events**: `EventBus` with sync and async handlers, once handlers, error isolation.
- **Webhooks**: JSON event delivery with HMAC-SHA256 signing and retries.
- **Retry policy**: error classification and exponential backoff with jitter.
- **Async library API**: `AsyncMVDownloader` with thread offloading, `parallel`,
  `iter_progress` and cancel on task cancellation.
- **Encryption**: AES-GCM files and encrypted zip folders (`.mvd`, `.zip.mvd`) with
  PBKDF2-HMAC-SHA256. Optional `mediavault[crypto]`.
- **Cloud backup**: WebDAV, Dropbox, Google Drive and S3 (optional `boto3`) with index,
  duplicate skip and remote size check.
- **Storage manager**: disk usage, duplicates, large files, temp and partial files, safe
  cleanup.
- **Config sync**: `config export` and `config import` with secret redaction and conflict
  report.
- **Conversion presets**: built-in and custom ffmpeg presets and batch conversion.
- **Subtitle tools**: SRT/VTT/ASS conversion, resync and batch conversion.
- **ffmpeg additions**: cut segments, aspect ratio, social presets, fade, codec conversion,
  silence detection, watermark scaling.
- **Autostart**: Linux desktop entry, macOS LaunchAgent, Windows Run key.
- **i18n**: language registration, catalog folders, missing key report, more Persian keys.
- **Docker**: Dockerfile, compose file and health check.
- **Docs**: new pages for install, quick start, CLI, GUI, REST API, library, async API,
  configuration, security, troubleshooting, FAQ, examples, Docker, migration and release
  notes.

### Upgrade notes

- Old constructor options, CLI commands, config keys and REST routes are unchanged.
- New optional extras: `crypto`, `tray`, `cloud`, `gui`, `all`.
- `MVDownloader.resume()` is now a method. The old constructor option `resume=True` still
  works and sets partial file resume.

## 2.3.0

- Priority and scheduled queue jobs, parallel chunk download over proxies, `--convert-to`,
  clip modes, burned subtitles, silence removal, text overlay, resize, rotate, GPU compress,
  summaries and chapters, subtitle translation with memory, language detection, subtitle
  search, title suggestions, history search, full web page with WebSocket progress, shell
  completion, interactive format pick, encrypted cookie vault, health check and issue report.

## 2.2.0

- Terminal progress bar, dry run, playlist range and filters, channel downloads, persistent
  queue, live streams, GIF, local ffmpeg edits, lyrics, subtitle translation, Whisper
  transcripts, comments, notifications, proxy and User-Agent rotation, error hints, updater,
  plugins, GUI, local web server.

## 2.1.0

- Clips, chapters, thumbnails, search, formats, batch, parallel download, history and
  configuration.
