# MV Downloader

`mv-downloader` is a Python library and command line tool for downloading media from
YouTube and every site supported by [yt-dlp](https://github.com/yt-dlp/yt-dlp).

Author: **MrAmirRezaie** · GitHub: [MrAmirR3zaie](https://github.com/MrAmirR3zaie)

## Install

```bash
pip install mv-downloader
```

ffmpeg is needed for audio extraction, merging, GIF and video edits. Optional Whisper
transcription needs `pip install "mv-downloader[whisper]"`.

## Quick start

```python
from mv_downloader import MVDownloader

dl = MVDownloader(output_dir="downloads", progress_hook=None)
print(dl.music("https://www.youtube.com/watch?v=XXXX", fmt="mp3").path)
```

```bash
mv-downloader video "URL" -r 1080 --embed-subs --sub-langs en,fa
mv-downloader playlist "URL" -f mp3 --items 1:10 --match-title python
mv-downloader queue add "URL1" "URL2" -t music -f mp3
mv-downloader queue run -n 3 --retry-failed
mv-downloader dry-run video "URL"
```

## New in 2.2.0

See the sections below and the CLI `--help` output for every command.

- Terminal progress bar and `--dry-run`
- Playlist range (`--items`) and filters (`--match-title`, `--min-duration`, `--max-duration`)
- Channel downloads
- Persistent download queue with resume: `queue add / list / run / clear / remove / retry`
- Live stream recording: `live`
- GIF: `gif`, and local ffmpeg edits: `edit speed|crop|watermark|loudnorm|...`
- Lyrics (LRCLIB): `lyrics`
- Subtitle translation: `translate-subs`
- Speech to text: `transcript` (Whisper)
- Comments: `comments`
- Notifications: desktop and Telegram (`--notify-system`, `--telegram`)
- Proxy and User-Agent rotation (`--proxies`, `--user-agents`)
- Better error hints, auto update of yt-dlp (`update`), optional ffmpeg install (`update --ffmpeg`)
- Plugins: `mv-downloader plugins`
- Simple desktop window: `gui`; local web page and REST API: `serve`
- CI workflow and docs
