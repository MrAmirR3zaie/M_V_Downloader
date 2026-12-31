# Migration guide

## From 2.3.x to 2.4.0

No action is needed for most users. Existing commands, Python calls, settings files and API
routes still work.

### One change to know

`MVDownloader.resume` was a boolean attribute for the partial file option, and 2.4.0 adds a
`resume()` method to continue paused downloads. The boolean is now `resume_partial`. The
constructor option is the same: `MVDownloader(resume=False)`.

If your code reads `dl.resume`, use `dl.resume_partial`. If your code calls `dl.resume()`,
it now works as a method.

### New optional extras

Nothing new is installed by default. Add extras only for the features you use:

```bash
pip install "mediavault[crypto]"   # encrypt / decrypt
pip install "mediavault[cloud]"    # S3 backup
pip install "mediavault[tray]"     # tray icon
pip install "mediavault[gui]"      # drag and drop
pip install "mediavault[all]"      # all of them
```

### API auth

The local server still starts without auth. To turn auth on, pass `--api-key` or set
`MVD_API_KEY`. Requests then need `X-API-Key` or `Authorization: Bearer`.

### Config export

`config export` hides secrets with `***`. Use `--include-secrets` when you really need them
in the file.

## From 2.2.x to 2.3.x

No breaking changes. New commands and options were added.

## From old `Downloader.py`

`mediavault.compat` still exposes the old functions. Move new code to `MVDownloader`:

```python
# old
from Downloader import download_music

# new
from mediavault import MVDownloader

result = MVDownloader().music(url)
```
