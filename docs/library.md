# Library and async API

## Sync API

```python
from mediavault import MVDownloader

dl = MVDownloader(output_dir="downloads", quality_profile="iphone", retry_base_delay=0.5)
result = dl.video("https://www.youtube.com/watch?v=XXXX")
print(result.ok, result.path)
```

New constructor options in 2.4.0:

| Option | Meaning |
| --- | --- |
| `events` | An `EventBus` for download events |
| `webhook` | `WebhookSender` or dict with `url`, `secret`, `timeout`, `max_attempts` |
| `retry_policy` | A `RetryPolicy` (overrides `retries` and delays) |
| `retry_base_delay`, `retry_max_delay` | Backoff delays in seconds |
| `quality_profile` | Smart quality profile name |
| `quality_overrides` | Dict that changes profile fields for this downloader |

Download control: `dl.pause()`, `dl.resume()`, `dl.is_paused()`, `dl.cancel()`, `dl.on(event, handler)`.

## Async API

`AsyncMVDownloader` runs blocking work in worker threads, so an asyncio loop does not block.

```python
import asyncio
from mediavault import AsyncMVDownloader

async def main():
    async with AsyncMVDownloader(output_dir="downloads") as dl:
        result = await dl.music("https://www.youtube.com/watch?v=XXXX")
        print(result.ok)
        results = await dl.parallel(
            ["https://www.youtube.com/watch?v=A", "https://www.youtube.com/watch?v=B"],
            max_workers=2,
        )

asyncio.run(main())
```

Every download method of `MVDownloader` has an async version: `download`, `music`, `audio`,
`video`, `playlist`, `channel`, `subtitles`, `preview`, `clip`, `gif`, `chapters`,
`translated_subtitles`, `thumbnail`, `live`, `batch`, `schedule`, `info`, `formats`,
`search`, `lyrics`, `comments`, `summary`, `suggest`, `chunked`, `parallel`.

If an asyncio task is cancelled, the wrapped downloader is cancelled too. `iter_progress()`
yields throttled progress and stops when the download ends.

## Events

```python
from mediavault import EventBus, EventType, MVDownloader

bus = EventBus()
dl = MVDownloader(events=bus)

bus.on(EventType.DOWNLOAD_STARTED, lambda e: print("start", e.data["url"]))
bus.on("download_completed", lambda e: print("done", e.data["path"]), once=True)

def on_progress(event):
    print(event.data.get("downloaded_bytes"))

dl.on(EventType.DOWNLOAD_PROGRESS, on_progress)
```

Event types: `download_started`, `download_progress`, `download_completed`,
`download_failed`, `download_paused`, `download_resumed`, `download_cancelled`,
`conversion_started`, `conversion_completed`, `conversion_failed`, `sync_started`,
`sync_completed`.

Handlers can be normal functions or coroutines. A failing handler is logged and saved in
`bus.errors`; it never stops a download. Unknown event names raise `ValueError`.

## Webhooks

```python
from mediavault import MVDownloader, WebhookSender

sender = WebhookSender("https://example.com/hook", secret="my-secret")
dl = MVDownloader(webhook=sender)
```

Each request is JSON with `id`, `event`, `created_at`, `timestamp` and `data`. With a
secret, the header `X-MediaVault-Signature` is `sha256=HMAC(secret, timestamp + "." + body)`.
Other headers: `X-MediaVault-Event`, `X-MediaVault-Delivery`, `X-MediaVault-Timestamp`.
5xx, 408 and 429 responses are retried with backoff. Other 4xx responses stop.

Verify on the receiver:

```python
from mediavault.webhook import verify_signature

ok = verify_signature(secret, body, headers["X-MediaVault-Timestamp"], headers["X-MediaVault-Signature"])
```

## Retry policy

```python
from mediavault.retry import RetryPolicy, classify_error, is_transient_error

policy = RetryPolicy(max_attempts=4, base_delay=1.0, max_delay=30.0, jitter=0.25)
result = policy.run(some_function, sleep=my_sleep)
```

`classify_error` returns `transient`, `permanent` or `unknown`. Permanent errors such as
`Invalid URL`, `403`, `private video`, `video unavailable` are not retried. `backoff_delays`
returns the exponential delays with optional jitter.

## Subtitles

Text helpers: `detect_subtitle_format`, `parse_vtt`, `parse_ass`, `to_vtt`, `to_ass`,
`convert_subtitle_text`. File helpers: `convert_subtitle_file`, `resync_subtitle_file`,
`batch_convert_subtitles`.

## RSS and podcast

```python
from mediavault import FeedManager, FeedStore, parse_feed

store = FeedStore("feeds.json")
entry = store.add("https://example.com/feed.xml", output_dir="podcasts", interval_minutes=60)
manager = FeedManager(store)
report = manager.check(entry["id"], download=True, limit=2)
```

`parse_feed` reads RSS 2.0, RSS 1.0 (RDF) and Atom. `FeedManager.check_due` downloads items
whose interval has passed. History is in JSON lines.

## Playlist and channel sync

```python
from mediavault import MVDownloader, SyncManager

manager = SyncManager("sync_jobs.json")
job = manager.add("https://www.youtube.com/playlist?list=XXXX", kind="playlist", media_type="music")
report = manager.sync(job["id"], MVDownloader(output_dir="music"))
print(report["downloaded"])
```

`SyncManager` keeps seen item ids, isolates per-item errors and writes JSON lines history.

## Storage manager

```python
from mediavault import storage

print(storage.report("downloads"))
groups = storage.find_duplicates("downloads")
print(storage.cleanup("downloads", dry_run=True))
```

`cleanup` defaults to `dry_run=True`. Pass `dry_run=False` to delete temp files and
`remove_partial=True` to include `.part` and `.ytdl` files.

## Encryption

```python
from mediavault.crypto import decrypt_file, encrypt_archive, encrypt_file, decrypt_archive

encrypt_file("movie.mp4", "password")
decrypt_file("movie.mp4.mvd", "password")
encrypt_archive("folder", "password")
```

AES-GCM with a key from PBKDF2-HMAC-SHA256 (600,000 iterations by default). Each chunk has
its own nonce and additional data. Needs `pip install "mediavault[crypto]"`. Passwords come
from an argument or `MVD_ENCRYPTION_PASSWORD`; they are not stored.

## Cloud backup

```python
from mediavault import CloudBackup, WebDAVProvider

provider = WebDAVProvider("https://dav.example.com/files/me", "user", "password")
backup = CloudBackup(provider, remote_prefix="mediavault")
print(backup.upload_file("downloads/song.mp3"))
```

Providers: `WebDAVProvider`, `DropboxProvider(access_token)`, `GoogleDriveProvider(access_token)`,
`S3Provider(bucket)` (needs `boto3`). `CloudBackup` skips unchanged files, checks the remote
size and keeps an index and history.

## Conversion presets

```python
from mediavault import list_presets, save_preset, apply_preset, batch_convert

print(list_presets().keys())
save_preset("my_mp3", "mp3", ["-c:a", "libmp3lame", "-b:a", "192k"], audio_only=True)
apply_preset("video.mp4", "my_mp3")
batch_convert(["a.mp4", "b.mp4"], "mp3_320", output_dir="audio", max_workers=2)
```

## ffmpeg helpers

New in 2.4.0: `cut_segments`, `change_aspect_ratio`, `social_preset`, `fade`,
`convert_codec`, `detect_silence`, `probe_duration`, `add_watermark(..., scale=...)`.

## Autostart

```python
from mediavault import enable_autostart, disable_autostart, autostart_status

enable_autostart(["gui"])
print(autostart_status())
disable_autostart()
```

## Configuration export and import

```python
from mediavault import export_config, import_config, redact_config

export_config("settings.json")
result = import_config("settings.json")
print(result["applied"], result["preserved"], result["unknown"])
```

Secrets (`telegram_token`, `webhook_secret`, `proxy`) are written as `***` unless
`include_secrets=True`. Import keeps local secrets for `***` or empty values.
