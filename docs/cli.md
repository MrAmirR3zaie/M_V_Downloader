# Command line reference

Run `mediavault --help` or `mediavault <command> --help` for every option.

## Download commands

`music`, `video`, `playlist`, `channel`, `subtitles`, `translate-subs`, `preview`,
`clip`, `gif`, `live`, `chapters`, `thumbnail`, `search`, `formats`, `lyrics`,
`comments`, `transcript`, `batch`, `info`.

Common options include `--quality-profile NAME`, `--webhook URL`,
`--webhook-secret SECRET`, `--convert-to EXT`, `--dry-run`, `--json`.

## Queue

```bash
mediavault queue add URL... -t music -f mp3 --priority 5 --at "2026-12-31 22:00:00"
mediavault queue list
mediavault queue run -n 3 --retry-failed
mediavault queue remove --id ID
mediavault queue clear --all
```

## Local edits

```bash
mediavault edit speed clip.mp4 1.5
mediavault edit cut movie.mp4 --segments 0-10,20-30 [--remove]
mediavault edit aspect movie.mp4 --ratio 9:16
mediavault edit social movie.mp4 --platform tiktok
mediavault edit fade movie.mp4 --fade-in 1 --fade-out 2
mediavault edit convert-codec movie.mp4 --video-codec libx264 --audio-codec aac
mediavault edit detect-silence audio.mp3
mediavault edit watermark video.mp4 logo.png --watermark-scale 120
```

## Subtitle tools

```bash
mediavault subs convert film.srt --to vtt
mediavault subs resync film.srt --offset 1.5
mediavault subs batch ./subs --to ass -o ./out
```

## RSS and podcast feeds

```bash
mediavault rss add "https://example.com/feed.xml" --dir downloads/podcasts --interval 60
mediavault rss list
mediavault rss check
mediavault rss due
mediavault rss history
mediavault rss remove --id ID
mediavault rss start --poll 60
```

`--no-download` shows new episodes without saving them.

## Playlist and channel sync

```bash
mediavault sync add "https://www.youtube.com/playlist?list=XXXX" -t music --interval 120
mediavault sync list
mediavault sync run
mediavault sync due
mediavault sync history
mediavault sync remove --id ID
mediavault sync start --poll 30
```

Sync remembers seen items. Only new items are downloaded. One failed item does not stop the
rest.

## Storage manager

```bash
mediavault storage report ./downloads
mediavault storage duplicates ./downloads
mediavault storage large ./downloads --min-size 100
mediavault storage temp ./downloads
mediavault storage cleanup ./downloads            # preview only
mediavault storage cleanup ./downloads --yes      # delete temp files
mediavault storage cleanup ./downloads --yes --partial
```

`cleanup` is a preview unless you add `--yes`. Partial files (`.part`, `.ytdl`) need
`--partial`.

## Backup

```bash
mediavault backup providers
MVD_BACKUP_PASSWORD=secret mediavault backup run ./downloads \
  --provider webdav --url https://dav.example.com/remote.php/dav/files/me --user me
mediavault backup list
mediavault backup history
```

Providers: `webdav`, `dropbox`, `gdrive`, `s3`. Dropbox and Google Drive read an access token
from `MVD_CLOUD_TOKEN` (or `--token-env`). S3 needs `pip install "mediavault[cloud]"`.
Passwords and tokens are read from environment variables, not saved.

## Encryption

```bash
MVD_ENCRYPTION_PASSWORD=secret mediavault encrypt movie.mp4
MVD_ENCRYPTION_PASSWORD=secret mediavault decrypt movie.mp4.mvd
MVD_ENCRYPTION_PASSWORD=secret mediavault encrypt ./folder
```

Encrypted files end with `.mvd`. Folder backup makes `.zip.mvd` and restores the folder on
decrypt. Needs `pip install "mediavault[crypto]"`.

## Conversion presets

```bash
mediavault presets list
mediavault presets save my_mp3 --ext mp3 --args=-c:a,libmp3lame,-b:a,192k --audio-only
mediavault convert ./downloads/*.mp4 --preset mp3_320 -o ./audio
mediavault presets delete my_mp3
```

Built-in presets: `mp3_128`, `mp3_320`, `aac`, `wav`, `flac`, `mp4_h264`, `mp4_h265`,
`webm`, `audio_extract`.

## Autostart

```bash
mediavault autostart enable
mediavault autostart status
mediavault autostart disable
```

On Linux it writes `~/.config/autostart/mediavault.desktop`. On macOS it writes a
LaunchAgent plist. On Windows it writes the `HKCU\...\Run` key.

## Server

```bash
mediavault serve --host 127.0.0.1 --port 8765 --api-key SECRET --api-rate-limit 60
```

## Update

```bash
mediavault update --check
mediavault update
mediavault update --app
mediavault update --ffmpeg
```

`update --app` keeps your settings. It saves a backup, installs the new version and rolls
back when the new version does not work.
