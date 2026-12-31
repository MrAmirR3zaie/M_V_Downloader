# Docker

The repository has a `Dockerfile` and a `docker-compose.yml`. The image has ffmpeg, runs as
a non-root user and starts `mediavault serve` on port 8765.

## Build and run

```bash
docker build -t mediavault .
docker run --rm -p 127.0.0.1:8765:8765 \
  -v "$PWD/downloads:/data/downloads" \
  -v "$PWD/config:/data/config" \
  mediavault
```

Open `http://127.0.0.1:8765/`.

## Docker Compose

```bash
MVD_API_KEY=change-me docker compose up -d
```

The compose file publishes the port on `127.0.0.1` only and mounts `./downloads` and
`./config`.

## Environment

| Variable | Meaning |
| --- | --- |
| `MVD_API_KEY` | API key for `/api/*` (empty = no auth) |
| `MVD_CLOUD_TOKEN` | Dropbox or Google Drive access token for backup |
| `MVD_BACKUP_PASSWORD` | WebDAV backup password |
| `MVD_ENCRYPTION_PASSWORD` | Password for `encrypt` and `decrypt` |

Do not put secrets in the Dockerfile or compose file. Export them in your shell.

## Run CLI commands in the container

```bash
docker compose run --rm mediavault music "URL" -o /data/downloads
docker compose run --rm mediavault doctor
```

## Health check

The image checks `http://127.0.0.1:8765/api/health` every 30 seconds.

## Notes

- The image installs the source package. Use the protected wheel from `dist/` if you build
  your own image from a release.
- The config folder is `XDG_CONFIG_HOME=/data/config`, so all JSON files stay in the mounted
  volume.
