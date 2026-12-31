# Release notes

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
