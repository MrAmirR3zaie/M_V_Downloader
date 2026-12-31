# Configuration

Settings live in one JSON file:

- Linux: `~/.config/mediavault/config.json`
- macOS: `~/Library/Application Support/mediavault/config.json`
- Windows: `%APPDATA%\mediavault\config.json`

Use `--config-file PATH` to pick another file.

## Common keys

| Key | Default | Meaning |
| --- | --- | --- |
| `output_dir` | `.` | Default output folder |
| `audio_format` | `mp3` | Audio format |
| `audio_quality` | `320` | Audio quality |
| `video_format` | `mp4` | Video format |
| `video_quality` | `best` | Video quality |
| `retries` | `3` | Attempts per download |
| `quality_profile` | `null` | Smart quality profile |
| `retry_base_delay` | `0.5` | First retry delay in seconds |
| `retry_max_delay` | `8.0` | Largest retry delay in seconds |
| `webhook_url` | `null` | Webhook URL for download events |
| `webhook_secret` | `null` | Webhook signing secret (hidden in exports) |
| `min_free_space_mb` | `0` | Warn when free space is lower (0 = off) |
| `rss_interval` | `60` | Default minutes between feed checks |
| `sync_interval` | `60` | Default minutes between sync runs |
| `backup_provider` | `null` | `webdav`, `dropbox`, `gdrive` or `s3` |
| `backup_url` | `null` | WebDAV base URL |
| `backup_user` | `null` | WebDAV user name |
| `backup_remote_dir` | `""` | Remote folder |
| `minimize_to_tray` | `false` | Hide the window to the tray icon |
| `language` | `en` | `en` or `fa` |

Secrets (`telegram_token`, `webhook_secret`, `proxy`) are never written to logs or config
exports in clear text.

## Export and import

```bash
mediavault config export --out settings.json
mediavault config import --in settings.json
```

`import` applies known keys, reports unknown keys, keeps local secrets when the imported
value is `***` or empty, and reports conflicts with a different local value.

## Other files

- `feeds.json` and `rss_history.jsonl` for RSS feeds
- `sync_jobs.json` and `sync_history.jsonl` for playlist sync
- `quality_presets.json` for saved quality profiles
- `conversion_presets.json` for saved conversion presets
- `backup_index.json` and `backup_history.jsonl` for cloud backup

These files sit next to the config file unless you pass another path.
