# Quick start

## Download with the command line

```bash
mediavault music "https://www.youtube.com/watch?v=XXXX" -f mp3 -o downloads
mediavault video "https://www.youtube.com/watch?v=XXXX" -r 1080 -f mp4
mediavault playlist "https://www.youtube.com/playlist?list=XXXX" -f mp3 --items 1:10
mediavault subtitles "https://www.youtube.com/watch?v=XXXX" -l en,fa
```

Common options: `-o/--output-dir`, `--proxy`, `--retries`, `--rate-limit`,
`--quality-profile`, `--webhook`, `--json`, `--config-file`, `-q/--quiet`.

## Download with Python

```python
from mediavault import MVDownloader

dl = MVDownloader(output_dir="downloads")
result = dl.music("https://www.youtube.com/watch?v=XXXX", fmt="mp3")
print(result.ok, result.path)
```

## Smart quality profiles

```bash
mediavault video "URL" --quality-profile iphone
mediavault video "URL" --quality-profile smallest
```

Profiles: `best`, `compatible`, `smallest`, `iphone`, `android`, `tablet`, `desktop`,
`audio_only`, `custom`. Save your own:

```bash
mediavault video "URL" --quality-profile my_phone   # after saving a preset
```

```python
from mediavault import quality

quality.save_preset("my_phone", {"max_height": 720, "container": "mp4", "note": "small"})
profile = quality.resolve_profile("my_phone")
print(profile["selector"])
```

## Options and defaults

```bash
mediavault config show
mediavault config set audio_format flac
mediavault config export --out my-settings.json
mediavault config import --in my-settings.json
```

Export hides secrets (`telegram_token`, `webhook_secret`, `proxy`) with `***`. Import keeps
your local secret values for redacted or empty entries.

## Desktop window

```bash
mediavault gui
```

See [Desktop window](gui.md).

## Local server and REST API

```bash
mediavault serve --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/` for the web page. REST details are in [REST API](rest-api.md).

## Next steps

- [CLI reference](cli.md)
- [Library and async API](library.md)
- [Configuration](configuration.md)
- [Examples](examples.md)
