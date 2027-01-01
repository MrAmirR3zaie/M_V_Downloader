# MediaVault

`mediavault` is a Python library and command line tool for downloading media from
YouTube and every site supported by [yt-dlp](https://github.com/yt-dlp/yt-dlp).

Author: **MrAmirRezaie** · GitHub: [MrAmirR3zaie](https://github.com/MrAmirR3zaie)

## Install

```bash
pip install mediavault
```

Optional extras: `mediavault[crypto]`, `mediavault[cloud]`, `mediavault[tray]`,
`mediavault[gui]`, `mediavault[whisper]`, `mediavault[all]`.
See [Installation](installation.md).

## Quick start

```python
from mediavault import MVDownloader

dl = MVDownloader(output_dir="downloads")
print(dl.music("https://www.youtube.com/watch?v=XXXX", fmt="mp3").path)
```

```bash
mediavault video "URL" -r 1080 --quality-profile iphone
mediavault playlist "URL" -f mp3 --items 1:10 --match-title python
mediavault queue add "URL1" "URL2" -t music -f mp3
mediavault queue run -n 3 --retry-failed
mediavault gui
mediavault serve --host 127.0.0.1 --port 8765
```

## New in 3.0.1

- Parallel queue run (`queue run -j 4`), per-job speed limit (`queue add --rate-limit`)
- Queue time window (`queue run --window`), automatic retry (`--max-attempts`) and
  power off after the queue (`--shutdown`)
- REST queue run accepts `concurrency` and `max_attempts`
- Windows time zone fix (`tzdata` dependency)

## New in 3.0.0

- SQLite database, media library and `db`/`library` commands
- Web dashboard with live WebSocket progress and expanded REST API
- Multi-user auth, roles, device pairing, audit log and SSRF guard
- Time-window scheduler, parallel queue, direct downloads and optional torrents
- Media tools (scenes, smart compress, delogo, covers, conversion queue)
- More extractors, plugins, distributed workers, OAuth, analytics and verified backups
- Desktop themes, Library tab, ffplay Player tab and tray progress

See [Dashboard and 3.0 features](phase2.md) for commands and examples.

## New in 2.4.0

- Desktop window with live progress, queue, history, settings, optional drag and drop and
  tray icon
- Smart quality profiles and saved presets
- RSS and podcast subscriptions with scheduled checks
- Playlist and channel sync that downloads only new items
- Event system, webhooks with HMAC signing, retry policy with backoff
- Async library API (`AsyncMVDownloader`)
- AES-GCM file and folder encryption (optional `cryptography`)
- Cloud backup to WebDAV, Dropbox, Google Drive and S3 (optional `boto3`)
- Storage manager: disk usage, duplicates, large and temp files
- Config export and import with secret redaction
- REST API auth, rate limit, OpenAPI, pagination, async jobs, files endpoint
- Conversion presets, subtitle format conversion, extra ffmpeg edits
- Autostart on Linux, macOS and Windows
- Self update of MediaVault (`mediavault update --app`) with rollback
- Dockerfile and compose file, more docs, more tests

See [Release notes](release-notes.md) for the full list and [Migration](migration.md) for
upgrade notes.

## More

- [Quick start](quickstart.md)
- [CLI reference](cli.md)
- [Library and async API](library.md)
- [REST API](rest-api.md)
- [Configuration](configuration.md)
- [Examples](examples.md)
- [Docker](docker.md)
- [FAQ](faq.md)
- [Troubleshooting](troubleshooting.md)
- [فارسی](fa/index.md)
