# Security

## Network exposure

`mediavault serve` binds to `127.0.0.1` by default. The API has no authentication until you
set `--api-key` or `MVD_API_KEY`. Set a key before you bind to another address or publish a
port.

Rate limiting (`--api-rate-limit N`) counts requests per minute per client address.

`/api/files` only serves paths inside the output folder. Other paths return `403`.

## Secrets

- Telegram token, webhook secret and proxy are hidden in `config export`.
- Webhook secrets, backup passwords and cloud tokens are read from environment variables or
  command arguments. MediaVault does not store them in config or logs.
- Webhook requests can be signed with HMAC-SHA256. Verify `X-MediaVault-Signature` on the
  receiver.
- Error messages and logs redact sensitive config keys.

## Encryption

Encryption uses AES-GCM with a key derived by PBKDF2-HMAC-SHA256 (600,000 iterations by
default, random 16 byte salt per file). Each chunk has its own nonce and additional data,
and the final chunk is marked so cuts and reordering are detected.

- The password is not stored. If you lose it, the file cannot be restored.
- Use a strong password and keep it in a password manager.
- `cryptography` is an optional package. Without it, `encrypt` and `decrypt` stop with a clear
  message.
- Encryption protects file content. It does not hide file names or sizes.

## Dependencies and updates

- Keep `yt-dlp` current: `pip install -U yt-dlp`.
- `mediavault update --app` saves a backup of the running version and rolls back if the new
  version fails to import.
- Optional extras (`crypto`, `cloud`, `tray`, `gui`, `whisper`) are only needed when you use
  those features.

## Protected build

`tools/obfuscate.py` protects core modules with marshal bytecode and an encoded author record.
This makes copying harder. It is not a security boundary and does not replace a license.

## Reporting

Report security problems to the author privately (see the GitHub profile) before public
disclosure.
