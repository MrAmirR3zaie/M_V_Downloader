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
