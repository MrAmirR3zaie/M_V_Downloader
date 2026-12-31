# Examples

## Download a podcast feed

```bash
MVD_ENCRYPTION_PASSWORD=x mediavault rss add "https://example.com/feed.xml" --dir podcasts
mediavault rss check --limit 2
```

```python
from mediavault import FeedManager, FeedStore

store = FeedStore("feeds.json")
entry = store.add("https://example.com/feed.xml", output_dir="podcasts")
report = FeedManager(store).check(entry["id"], download=True, limit=2)
print([item["title"] for item in report[0]["downloaded"]])
```

## Keep a playlist folder up to date

```bash
mediavault sync add "https://www.youtube.com/playlist?list=XXXX" -t music --interval 120
mediavault sync run
```

## Send events to a webhook

```python
from mediavault import MVDownloader, WebhookSender

dl = MVDownloader(webhook=WebhookSender("https://example.com/hook", secret="s3cret"))
dl.video("https://www.youtube.com/watch?v=XXXX")
```

## Async download with progress

```python
import asyncio
from mediavault import AsyncMVDownloader

async def main():
    async with AsyncMVDownloader(output_dir="downloads") as dl:
        dl.on("download_progress", lambda e: print(e.data.get("downloaded_bytes")))
        async for status in dl.iter_progress("https://www.youtube.com/watch?v=XXXX"):
            pass

asyncio.run(main())
```

## Backup downloads to a WebDAV share

```bash
MVD_BACKUP_PASSWORD=secret mediavault backup run ./downloads \
  --provider webdav --url https://dav.example.com/remote.php/dav/files/me --user me
```

## Encrypt a folder before upload

```bash
export MVD_ENCRYPTION_PASSWORD=secret
mediavault encrypt ./downloads/private
mediavault decrypt ./downloads/private.zip.mvd
```

## Convert a batch with a preset

```bash
mediavault presets save podcast_64 --ext mp3 --args=-c:a,libmp3lame,-b:a,64k --audio-only
mediavault convert ./downloads/*.mp4 --preset podcast_64 -o ./small -j 2
```

## Clean old temp files

```bash
mediavault storage report ./downloads
mediavault storage cleanup ./downloads --older-than 24 --yes
```

## Client for the async REST job API

```bash
curl -X POST http://127.0.0.1:8765/api/download \
  -H "X-API-Key: my-key" -H "Content-Type: application/json" \
  -d '{"url":"https://www.youtube.com/watch?v=XXXX","type":"music","async":true}'
```

## Use a quality profile

```python
from mediavault import MVDownloader

dl = MVDownloader(output_dir="downloads", quality_profile="android")
dl.video("https://www.youtube.com/watch?v=XXXX")
```
