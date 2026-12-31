# MediaVault 3.0: media library, dashboard and more

MediaVault 3.0 adds a SQLite database, a web dashboard, multi-user auth, a media library,
media tools, a scheduler, direct and torrent downloads, distributed workers, plugins,
OAuth, analytics, backups and new desktop features. Everything new is optional: the old
CLI commands, JSON config and API key behaviour stay the same.

## Database and migration

```bash
mediavault db init                         # create the SQLite database
mediavault db info                         # path, schema version, table counts
mediavault db check                        # integrity check
mediavault db migrate                      # import old JSON queue/history/sync/settings
mediavault db migrate --source ~/.config/mediavault
mediavault db backup --output backup.db
mediavault db restore --output backup.db
```

`open_database(path, migrate=True)` creates tables and imports old JSON files with a backup
copy. `MVD_DB_PATH` selects the database file. Without a database the server and queue keep
the old JSON files.

## Web dashboard and REST API

```bash
mediavault serve --port 8080 --db ~/.config/mediavault/mediavault.db --scheduler
```

Open `http://127.0.0.1:8080/` for the dashboard: downloads with live WebSocket progress,
queue, library, analytics charts, conversions, backups, scheduler, users, devices, API keys
and the plugin list. The dashboard uses no external CDN.

New API groups (also in `/openapi.json`): `/api/auth/*`, `/api/users`, `/api/tokens`,
`/api/devices`, `/api/library/*`, `/api/analytics/*`, `/api/backups/*`,
`/api/conversions/*`, `/api/scheduler`, `/api/workers`, `/api/extractors`, `/api/oauth/*`,
`/api/plugins`, `/api/audit`, `/api/settings`.

### Auth and roles

- Roles: `admin`, `editor` (download, queue, library, convert), `viewer` (read) and device
  tokens limited to `download`, `queue` and `read`.
- When the database has no users, the server keeps the old behaviour: `--api-key` or no key
  for local admin. Once a user exists, login (`POST /api/auth/login`) or a user/API token is
  required.
- Passwords use PBKDF2-SHA256 with per-user salt. Login tokens are random and stored hashed.
- Device pairing: `POST /api/devices/code`, then `POST /api/devices/pair` and check the
  device in `/api/devices`.
- Audit log: login, user, token, device and admin actions are stored in `audit_log`.
- SSRF guard: private, loopback and metadata addresses are blocked when the server is bound
  to a non-local address or when device tokens resolve URLs; localhost is allowed for local
  admin use.

## Media library

```bash
mediavault library scan --dir ~/Videos
mediavault library scan --dir ~/Videos --thumbnails
mediavault library list --query tutorial --fmt mp4 --source youtube --limit 20
mediavault library info 12
mediavault library cover 12 --width 640
mediavault library rename 12 "New name"
mediavault library delete 12 --yes
mediavault library refresh
```

The library stores metadata from `ffprobe` (duration, size, codec, width/height, hashes),
detects the source site, finds duplicates by hash, makes cover images and lets the dashboard
search, filter, rename, delete and open files. Files stay where they are; MediaVault only
reads and moves/renames them when you ask.

## Media tools

```bash
mediavault media scenes movie.mp4 --threshold 0.3
mediavault media split movie.mp4 --threshold 0.3 --out out/
mediavault media silence talk.m4a --min-silence 0.5
mediavault media compress talk.m4a --profile podcast --out compressed.m4a
mediavault media compress talk.m4a --profile music-safe --preview
mediavault media cover movie.mp4 --title "My movie" --format jpg --width 640
mediavault media delogo movie.mp4 --x 10 --y 10 --w 120 --h 60 --out clean.mp4
```

- Scene detection uses the ffmpeg scene score; the `split` action writes one file per scene.
- `mediavault media probe` lives in the Python API (`mediavault.probe_media`); the library
  scan fills the same fields in the database.
- The Python API (`mediavault.mediapro`) also has `smart_compress`, `analyze_silence`,
  `remove_watermark`; `ffmpeg_tools` has subtitle burn, aspect ratio, cut and audio export
  helpers used by the server and library.
- Smart compress profiles: `podcast`, `lecture`, `voice`, `music-safe` and `trailer`.
  Silences are detected with `silencedetect`; `music-safe` only removes silences after
  explicit confirmation.
- Delogo writes a **new** file with a blurred region; the original is never changed.
- Batch conversion queue:

```bash
mediavault conversions profiles
mediavault conversions add movie.mp4 --preset telegram_small
mediavault conversions run
```

Presets include `youtube_1080`, `youtube_720`, `instagram_reels`, `telegram_small`,
`tiktok_vertical`, `audio_mp3`, `audio_m4a`.

FFmpeg builds differ: text overlays (`drawtext`) and `delogo` need those filters. When
`drawtext` is missing, covers are still made without text and the result says so.

## Scheduler and queue

```bash
mediavault schedule set --windows "mon-fri 02:00-06:00; sat,sun 00:00-23:00" --tz Asia/Tehran --enable
mediavault schedule status
mediavault schedule check
mediavault schedule run --once
mediavault schedule daemon --poll 30
```

Windows support day ranges, overnight ranges (`23:00-02:00`) and IANA time zones. The queue
can use SQLite (`DownloadQueue(db=...)`) with priorities, retries and parallel workers
(`run_parallel(n)`).

## Direct downloads, recovery and torrent

```bash
mediavault direct https://example.com/file.zip --parts 4 --speed-limit 2000000 -o ~/Downloads
mediavault direct https://example.com/file.zip --checksum <sha256> --recover
mediavault torrent add "magnet:?xt=..." --dir ~/Downloads --download-limit 2048
mediavault torrent list
```

- Direct downloads use HTTP Range with resume, optional parallel parts, speed limit, retry,
  checksum verification and a network monitor that waits for a connection.
- `RecoveryManager` and `direct --recover` find `.part` files and resume them after a
  network loss; the queue also resumes partial downloads after a restart.
- Torrent needs the optional `libtorrent` package (`pip install "mediavault[torrent]"`).
  Seeding is off by default and upload is limited to 16 KB/s when enabled. Without
  libtorrent the command stops with a clear message.

## Extractors, plugins and OAuth

- Extractors: YouTube, Instagram, TikTok, Twitter/X, generic yt-dlp sites and Spotify.
  Spotify uses oEmbed/Web API metadata only; it does **not** download Spotify audio or
  bypass DRM.
- Plugins: entry points and explicit plugin folders. Plugin modules in the default folder
  need `trusted_plugins` in config or `MVD_TRUST_PLUGINS=1`. Types: extractor, hook,
  storage, notifier; API version checks are applied. See `mediavault plugins` (CLI) and
  `GET /api/plugins` (dashboard/API).
- OAuth: `mediavault oauth login google|dropbox`, `mediavault oauth status`,
  `mediavault oauth revoke google`, `mediavault oauth set-client google --client-id ...`.
  Client IDs come from `MVD_<PROVIDER>_CLIENT_ID` or server settings. Tokens are stored in
  `oauth_<provider>.json` with mode 0600 and encrypted with Fernet when `cryptography` is
  installed. You need your own OAuth app for real use.

## Distributed workers

```bash
mediavault workers register my-laptop --server http://127.0.0.1:8080 --token <admin-token>
mediavault workers submit https://youtu.be/... --server http://127.0.0.1:8080 --token <admin-token>
mediavault worker --server http://127.0.0.1:8080 --token <worker-token> --name my-laptop
mediavault workers list --server http://127.0.0.1:8080 --token <admin-token>
```

Workers register against the server, claim jobs from a shared queue, download and report
results. Job claims use leases so a dead worker's job returns to the queue.

## Analytics and backups

```bash
mediavault analytics summary
mediavault analytics daily --days 30
mediavault analytics errors
mediavault analytics export --report daily --format csv --output daily.csv
mediavault dbbackup create
mediavault dbbackup list
mediavault dbbackup verify <backup.zip>
mediavault dbbackup restore <backup.zip>
```

Analytics reports downloads, bytes, formats, sources, quality and daily totals with CSV/JSON
export. Backups are ZIP files with a manifest and SHA-256 checksums; restore validates
first and keeps the current files when verification fails.

## Desktop window

- Light, dark and system themes, adjustable font size and Persian-capable font fallback
  (Vazirmatn, Vazir, IRANSans, Sahel, Tahoma).
- Library tab with search, scan, open folder, play, cover, rename and delete.
- Player tab that opens files in ffplay (comes with ffmpeg) with pause/continue, stop,
  fullscreen, seek, speed, volume and subtitle file selection. Pause uses process signals on
  macOS and Linux; on Windows use Stop.
- Tray icon shows progress in the icon and tooltip and adds "Open downloads folder".
- Requires `ffplay` for playback; without it the player tab explains what to install.

## Security notes

- Keep the server on `127.0.0.1` unless you use TLS behind a reverse proxy.
- Use strong passwords and separate tokens per device; revoke unused tokens.
- OAuth tokens and API keys are never written to logs; `mediavault config export` redacts
  secrets.
- Delogo and compression never delete the source file. Library delete asks for
  confirmation and needs `--yes` in non-interactive mode.

## Known limits

- GUI changes (themes, library, player, tray) compile and their helpers are tested, but were
  not viewed on a real desktop in this release's automated checks.
- Torrent support was not run against real libtorrent in CI.
- OAuth flows were tested against a local fake server, not real provider accounts.
- Installer builds (Windows MSI/EXE, macOS DMG, Linux AppImage/deb) are produced by the
  PyInstaller workflow artifacts, not signed installers.
