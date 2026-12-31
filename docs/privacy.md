# Privacy policy

MV Downloader runs on your own computer. It does not collect telemetry, analytics or
personal data, and the author does not receive any information about your downloads.

## Data stored on your computer

- Settings: `~/.config/mv-downloader/config.json` (macOS: `~/Library/Application Support/mv-downloader/`).
- Download history: the file you choose with `--history-file`, or none by default.
- Download queue: the queue file you choose, or `queue.json` next to the settings file.
- Cookie vault: `vault.json` next to the settings file. Contents are encrypted with the
  password from `MVD_VAULT_PASSWORD`. Keep the password safe; it cannot be recovered.
- Downloaded media, subtitles, thumbnails and `.part` files in your output folder.

## Network requests

MV Downloader contacts these services only when you use the matching feature:

- The site of the URL you download (through yt-dlp).
- LRCLIB (`lrclib.net`) for `lyrics`.
- MyMemory, LibreTranslate or Lingva for `translate-subs` (subtitle text is sent).
- PyPI for `update --check` and `health --network`.
- Telegram API or your SMTP server only when you enable notifications.

## Local server

`mv-downloader serve` binds to `127.0.0.1` by default and has no password. Use it only on
a trusted computer. Do not bind it to a public address.

## Third parties

Your use of YouTube and other sites is also covered by their own privacy policies.

Contact: MrAmirRezaie — MrAmirRezaie70@gmail.com — https://github.com/MrAmirR3zaie
