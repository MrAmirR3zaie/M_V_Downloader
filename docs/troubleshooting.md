# Troubleshooting

## `mediavault doctor` and `mediavault health`

Start here. `doctor` shows Python, yt-dlp, ffmpeg and optional packages. `health` runs checks
and prints warnings.

## ffmpeg not found

Install ffmpeg and make sure it is on `PATH`, or run `mediavault update --ffmpeg`, or set
`FFMPEG_BINARY`.

## Download fails with 403 or "Sign in"

The site wants cookies or a login. Use `--cookies-from-browser chrome` or `--cookiefile`.
You can store cookie files encrypted with `mediavault vault save NAME cookies.txt` and pass
`--cookiefile vault://NAME`.

## Private or unavailable video

These errors are permanent. MediaVault does not retry them. Check the URL or use cookies.

## Network errors and timeouts

Transient errors (timeouts, 429, 5xx, connection resets) are retried with exponential backoff.
Change `retry_base_delay` and `retry_max_delay` in the config. Use `--proxy` or `--proxies`
when the network needs a proxy.

## Webhook does not arrive

- Check the URL starts with `http://` or `https://`.
- MediaVault retries 5xx, 408 and 429. Other 4xx responses are treated as permanent.
- Check the receiver verifies `X-MediaVault-Signature` with the same secret and the raw body.
- Run `mediavault doctor` to check the config.

## Encryption errors

- `Encryption needs the 'cryptography' package`: run `pip install "mediavault[crypto]"`.
- `No encryption password`: set the environment variable named by `--password-env`
  (default `MVD_ENCRYPTION_PASSWORD`).
- `Wrong password, or the encrypted file was changed`: the password is wrong or the file was
  edited. There is no recovery without the password.

## Cloud backup fails

- WebDAV: check URL, user name and password from `MVD_BACKUP_PASSWORD`.
- Dropbox and Google Drive: check the access token in `MVD_CLOUD_TOKEN`. The token must be
  valid and have upload permission.
- S3: install `pip install "mediavault[cloud]"` and set AWS credentials.
- If the remote size does not match, the upload is reported as failed and not saved to the
  index.

## RSS or sync does not download new items

- Feeds and sync jobs remember seen items. Use `rss list` or `sync list` to check state.
- The interval must pass before `due` returns a job. Use `check` or `run` to force it.
- A failing item is recorded in history. It is not marked as seen, so the next run tries it
  again.

## Storage cleanup does not delete files

`storage cleanup` is a preview by default. Add `--yes`. Partial files need `--partial`.

## Port already in use

```bash
mediavault serve --port 8766
```

## GUI does not open

Tkinter must be installed with Python. On Linux you may need the `python3-tk` package. On a
server without a display, use the CLI or the web page.

## Reset settings

```bash
mediavault config reset
```

## Report an issue

```bash
mediavault report-issue "Title" --error "message"
```
