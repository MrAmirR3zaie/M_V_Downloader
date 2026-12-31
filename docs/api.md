# Library API

## Main class

`mv_downloader.MVDownloader` has these download methods:

`music`, `audio`, `video`, `compressed_video`, `playlist`, `channel`, `subtitles`,
`translated_subtitles`, `preview`, `clip`, `chapters`, `thumbnail`, `live`, `gif`,
`transcript`, `batch`, `parallel`, `schedule`.

Helpers: `info`, `formats`, `search`, `lyrics`, `comments`, `history`, `cancel`.

Every download method returns `DownloadResult(url, ok, path, title, error, hint, info)`.

## Constructor options added in 2.2.0

| Argument | Meaning |
| --- | --- |
| `proxies` | List of proxies, used one after another. |
| `user_agents` | List of User-Agent strings, used one after another. |
| `max_filesize` | Skip files larger than this size in bytes. |
| `dry_run` | Check the URL and options without downloading. |
| `resume` | Continue partial files (default True). |
| `notify` | Dict with `system`, `telegram_token`, `telegram_chat_id`, email keys. |
| `plugins` | A `PluginManager` or a list of plugin objects. |

## Modules

- `mv_downloader.progress` — `TerminalProgress`, `progress_line`
- `mv_downloader.queue` — `DownloadQueue`, `default_queue_path`
- `mv_downloader.subtitles` — `parse_srt`, `clean_srt`, `shift_srt`, `translate_srt`, `translate_srt_file`
- `mv_downloader.ffmpeg_tools` — `make_gif`, `change_speed`, `crop_video`, `add_watermark`, `loudnorm_audio`, `remove_audio`, `extract_audio`, `merge_audio`, `split_audio`
- `mv_downloader.extras` — `fetch_lyrics`, `save_lyrics`, `transcribe_audio`, `write_transcript`
- `mv_downloader.notify` — `notify`, `system_notify`, `send_telegram`, `send_email`
- `mv_downloader.updater` — `check_for_update`, `update_ytdlp`, `ensure_ffmpeg`
- `mv_downloader.plugins` — `PluginManager`
- `mv_downloader.gui` — `launch_gui`
- `mv_downloader.server` — `create_server`, `serve`
- `mv_downloader.i18n` — `tr`, `normalize_language`
- `mv_downloader.chunks` — `download_in_chunks`
- `mv_downloader.summarize` — `summarize_text`, `build_chapters`, `chapters_to_text`
- `mv_downloader.suggest` — `suggest_title_description`
- `mv_downloader.output` — `colorize`, `render_table`, `MultiTerminalProgress`
- `mv_downloader.completion` — `completion_script`
- `mv_downloader.vault` — `CookieVault`, `encrypt_bytes`, `decrypt_bytes`
- `mv_downloader.health` — `health_check`, `collect_issue_body`, `report_issue_url`

## Downloader additions in 2.3.0

| Method / option | Meaning |
| --- | --- |
| `convert_to` | Convert the output after download, e.g. `"mp3"`. |
| `video(..., format_id=...)` | Force one yt-dlp format id. |
| `clip(..., mode="audio")` | Clip only the sound or only the picture (`"video"`). |
| `channel(..., items=..., title_filter=...)` | Channel download with range and filters. |
| `summary(url)` | Summary and chapters from subtitles. |
| `suggest(url)` | Suggested title, description and tags. |
| `search_history(query)` | Search saved history. |
| `chunked(url, parts=4)` | Parallel ranged download over proxies. |
| `cookiefile="vault://name"` | Decrypt stored cookies for one download. |
| `queue.add(..., priority=5, scheduled_for="YYYY-MM-DD HH:MM:SS")` | Priority and schedule. |
| `queue.ordered_pending()`, `queue.next_scheduled()` | Due jobs in run order. |

## Plugins

A plugin is a file in `~/.config/mv-downloader/plugins/` or `./mv_plugins/` (or a
package listed in the `mv_downloader.plugins` entry point group). It can define:

```python
def register(downloader): ...
def before_download(downloader, url, media_type): ...
def after_download(downloader, result): ...
def on_error(downloader, result): ...
```

Plugin errors are logged and do not stop downloads.

## Local API server

```bash
mv-downloader serve --host 127.0.0.1 --port 8765
```

- `GET /` — small web form
- `GET /api/health`
- `GET /api/history?limit=20`
- `POST /api/download` with JSON `{"url": "...", "media_type": "video", "format": "mp4", "quality": "720"}`

The server binds to localhost by default.
