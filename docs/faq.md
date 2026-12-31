# FAQ

## Does MediaVault work on Windows, macOS and Linux?

Yes. The library, CLI, server and Docker file run on all three. Tests run on all three in
CI.

## Do I need ffmpeg?

Not for plain video downloads. You need it for audio extraction, merging, GIF, local edits and
conversion presets.

## Which sites are supported?

Every site supported by yt-dlp. Run `mediavault update` to get the newest site support.

## Can I use it without a GUI?

Yes. The CLI, the library and the REST API do not need a display. The GUI is optional.

## Is the API safe on my local network?

The server binds to `127.0.0.1` and has no auth until you set `--api-key`. Set a key and a
rate limit before you expose it.

## Where is my data?

Settings, queue, history, feeds, sync jobs, presets and backup index are JSON files next to
the config file. Downloads go to the output folder you choose.

## Does encryption work without `cryptography`?

No. Install `pip install "mediavault[crypto]"`. Other features do not need it.

## Which cloud providers are supported?

WebDAV (standard library), Dropbox and Google Drive (access token), and S3 (optional
`boto3`). Dropbox and Google Drive do not run the OAuth login flow for you; create a token
in their developer console and pass it through the environment.

## Does `update --app` keep my settings?

Yes. Settings live outside the package. The update saves a backup of the running version and
rolls back if the new version fails to import.

## Is there a Telegram bot?

No. Telegram notifications send one message per download.

## Can I add a new language?

Yes. Use `i18n.register_language(code, catalog, name)` or put `<code>.json` catalogs in a
folder and call `i18n.load_catalog_dir(folder)`. Missing keys fall back to English.

## How do I report a bug?

```bash
mediavault report-issue "Short title" --error "the error text"
```

## License

MediaVault Attribution License (MVAL). Keep the author credit: MrAmirRezaie,
https://github.com/MrAmirR3zaie.
