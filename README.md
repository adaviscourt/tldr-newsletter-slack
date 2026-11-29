# TLDR newsletter services

Two independently deployed services share this repository:

| Service | Source and image build | Deployment | Documentation |
| --- | --- | --- | --- |
| Newsletter API and Slack delivery | [`tldr_newsletter_slack/`](tldr_newsletter_slack/), [`build-and-publish.yaml`](.github/workflows/build-and-publish.yaml) | [`docker-compose.yml`](docker-compose.yml), [`Slack Unraid template`](unraid/tldr-newsletter-slack.xml) | Setup below |
| Personalized Kindle digest | [`kindle_digest/`](kindle_digest/), [`build-kindle-image.yaml`](.github/workflows/build-kindle-image.yaml) | [`docker-compose.kindle.yml`](docker-compose.kindle.yml), [`Kindle Unraid template`](unraid/tldr-kindle-digest.xml) | [`KINDLE.md`](KINDLE.md) |

The newsletter service collects TLDR articles and exposes them through its HTTP
API, with optional Slack delivery and SQLite caching. The Kindle service reads
that API, selects relevant articles using a signed-in Codex CLI, builds an EPUB,
and sends it through SMTP. Each service has its own image, configuration,
scheduler, persistent storage, and Unraid template.

The current directory names and Slack build context are preserved so existing
deployments and release builds continue using the same paths. Runtime credentials,
personal settings, and generated digests belong in local configuration or server
appdata, outside Git and image builds.

![alt text](image.png)

### Docker setup

The container runs both the API and the daily newsletter schedule.

1. Create a Slack bot and copy its bot token.
2. Create Slack channels matching `#tldr-newsletter-{newsletter}`, for example `#tldr-newsletter-data`.
3. Copy `.env.example` to `.env` and set `SLACK_API_TOKEN`.
4. Start the app:

```
docker compose up -d
```

By default, the container posts `data,tech,devops,product,ai` at `06:00` in `America/Los_Angeles`. Change these env vars to customize it:

| Variable | Default | Purpose |
| --- | --- | --- |
| `TZ` | `America/Los_Angeles` | Container timezone for `SCHEDULE_TIME` |
| `SCHEDULER_ENABLED` | `true` | Enables the built-in daily scheduler |
| `SCHEDULER_RUN_ON_START` | `false` | Posts once when the container starts |
| `SCHEDULE_TIME` | `06:00` | Daily run time in `HH:MM` |
| `NEWSLETTERS` | `data,tech,devops,product,ai` | Comma-separated newsletter list |
| `SLACK_CHANNEL_PREFIX` | `tldr-newsletter-` | Prefix for default Slack channels |
| `ENABLE_CACHE` | `false` | Enables the persistent SQLite article cache |
| `CACHE_DATABASE_PATH` | `/data/tldr_cache.db` | SQLite cache path inside the container |

### Unraid setup

Use `unraid/tldr-newsletter-slack.xml` as the Unraid template. Required values are `SLACK_API_TOKEN`, `TZ`, `SCHEDULE_TIME`, and `NEWSLETTERS`.

To enable a persistent local cache in Unraid, set `ENABLE_CACHE=true` and keep the template default `CACHE_DATABASE_PATH=/data/tldr_cache.db`. The template mounts `/mnt/user/appdata/tldr-newsletter-slack` to `/data`, so the SQLite file persists across container restarts, image updates, and server reboots.

### Helpers

Interact with the API directly:

```
curl -X GET http://localhost:5000/articles?newsletter=data
```

### Debugging

Inspect the SQLite cache from inside the container console:

```
python - <<'PY'
import sqlite3

conn = sqlite3.connect("/data/tldr_cache.db")

print("tables:")
for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
    print(row[0])

print("\ncache rows:")
for row in conn.execute("""
    SELECT cache_key, newsletter_type, date, created_at
    FROM article_cache
    ORDER BY created_at DESC
    LIMIT 20
"""):
    print(row)

conn.close()
PY
```

Count cached rows:

```
python - <<'PY'
import sqlite3

conn = sqlite3.connect("/data/tldr_cache.db")
print(conn.execute("SELECT COUNT(*) FROM article_cache").fetchone()[0])
conn.close()
PY
```

Inspect one cached payload:

```
python - <<'PY'
import json
import sqlite3

conn = sqlite3.connect("/data/tldr_cache.db")
row = conn.execute("SELECT cache_key, articles_json FROM article_cache LIMIT 1").fetchone()
print(row[0])
print(json.dumps(json.loads(row[1]), indent=2)[:4000])
conn.close()
PY
```
