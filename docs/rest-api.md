# REST API

```bash
mediavault serve --host 127.0.0.1 --port 8765
```

The server binds to `127.0.0.1` by default. It serves a small web page on `/` and a JSON API
under `/api/`.

## Authentication

Off by default for local use. Turn it on with `--api-key` or `MVD_API_KEY`:

```bash
mediavault serve --api-key SECRET
```

Send the key in one of these headers:

- `X-API-Key: SECRET`
- `Authorization: Bearer SECRET`

`GET /api/health` and `/openapi.json` stay open so health checks work. Other `/api/*` routes
return `401` with code `unauthorized` when the key is missing or wrong.

## Rate limit

```bash
mediavault serve --api-rate-limit 120
```

The limit is requests per minute per client address (sliding window). Over the limit returns
`429` with code `rate_limit` and a `Retry-After` header.

## OpenAPI

`GET /openapi.json` returns an OpenAPI 3.1 description of the API, including the API key
security scheme.

## Endpoints

| Method | Path | Meaning |
| --- | --- | --- |
| GET | `/` | Web page with live progress and settings |
| GET | `/api/health` | Service, version, auth and rate limit status |
| GET | `/api/history?limit=20&offset=0` | Download history with `total`, `limit`, `offset` |
| GET | `/api/config` | Saved settings as a JSON object |
| POST | `/api/config` | Change settings |
| GET | `/api/queue` | Queue items with pagination |
| POST | `/api/queue/add` | Add URLs (`urls`, `format`, `priority`, `scheduled_for`) |
| POST | `/api/queue/run` | Run due jobs (`limit`) |
| POST | `/api/queue/retry` | Reset failed jobs to pending |
| POST | `/api/queue/clear` | Clear jobs (`all: true`) |
| DELETE | `/api/queue/{id}` | Remove one job |
| POST | `/api/download` | Download a URL |
| GET | `/api/downloads` | Async download jobs |
| GET | `/api/downloads/{id}` | One async job and its result |
| DELETE | `/api/downloads/{id}` | Remove an async job record |
| POST | `/api/downloads/{id}/cancel` | Cancel an async job |
| POST | `/api/download/pause` | Pause active downloads |
| POST | `/api/download/resume` | Resume active downloads |
| POST | `/api/download/cancel` | Cancel active downloads |
| GET | `/api/progress` | Live progress of active downloads |
| GET | `/api/files?path=` | List files in the output folder |
| GET | `/api/rss` | RSS feed list |
| POST | `/api/rss/add` | Add a feed (`url`, `output_dir`, `media_type`, `interval_minutes`) |
| POST | `/api/rss/check` | Check feeds (`feed_id`, `download`, `limit`) |
| DELETE | `/api/rss/{id}` | Remove a feed |
| GET | `/api/sync` | Sync jobs and history |
| POST | `/api/sync/add` | Add a sync job (`url`, `kind`, `media_type`, `interval_minutes`) |
| POST | `/api/sync/run` | Run one job (`job_id`) or due jobs |
| DELETE | `/api/sync/{id}` | Remove a sync job |
| GET | `/ws` | WebSocket stream of live progress |

## Async download

```bash
curl -X POST http://127.0.0.1:8765/api/download \
  -H "Content-Type: application/json" \
  -d '{"url":"https://www.youtube.com/watch?v=XXXX","type":"music","async":true}'
# {"ok": true, "id": "abcd1234", "status": "running"}

curl http://127.0.0.1:8765/api/downloads/abcd1234
# {"ok": true, "item": {"id": "abcd1234", "status": "completed", "result": {...}}}
```

## Errors

Errors use one shape:

```json
{"ok": false, "error": "url is required", "code": "bad_request"}
```

Codes: `bad_request`, `unauthorized`, `forbidden`, `not_found`, `rate_limit`,
`server_error`.

`/api/files` only reads inside the output folder. A path outside it returns `403`.

## Pagination

`/api/history`, `/api/queue` and `/api/sync` accept `limit` and `offset` and return `total`,
`limit` and `offset` next to `items`.
