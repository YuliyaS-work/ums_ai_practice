# Development

## Prerequisites

- [uv](https://docs.astral.sh/uv/). It installs Python 3.12 itself.
- Docker, running.

## Start

```bash
docker compose up -d --wait        # PostgreSQL on 5433, Redis on 6380, Mailpit on 1025, S3 on 7070
uv sync
export UMS_JWT_SECRET="$(uv run python -c 'import secrets; print(secrets.token_urlsafe(48))')"
uv run alembic upgrade head
uv run python -m app.cli create-super-admin --email you@example.com --first-name A --last-name B
uv run uvicorn --factory app.main:create_app --reload --no-access-log
uv run arq app.worker.CriticalWorker   # outbox relay
uv run arq app.worker.DefaultWorker    # emails and maintenance crons
```

PowerShell: set variables with `$env:UMS_JWT_SECRET = "..."`.
On a Windows console that is not UTF-8, `lint-imports` needs `PYTHONUTF8=1`.

## Email

Both workers must run for an email to arrive: one relays the outbox, the other sends. Locally,
Mailpit catches everything; read it at <http://localhost:8025>.

| Setting | Default | Meaning |
|:---|:---|:---|
| `UMS_APP_BASE_URL` | `http://localhost:3000` | Client application that serves `/set-password`, `/reset-password`, `/verify-email`. Must be `https` unless the host is local, and must not be local with a remote SMTP server |
| `UMS_EMAIL_FROM` | `no-reply@ums.localhost` | Sender address |
| `UMS_SMTP_HOST`, `UMS_SMTP_PORT` | `localhost`, `1025` | SMTP server |
| `UMS_SMTP_STARTTLS` | `false` | Must be `true` for any host that is not local |
| `UMS_SMTP_USERNAME`, `UMS_SMTP_PASSWORD` | unset | Credentials, if the server needs them. Set both or neither |

## File storage

Uploads go to S3-compatible storage through signed URLs. Locally, `compose.yaml` runs versitygw
with the buckets `ums` and `ums-test`.

| Setting | Default | Meaning |
|:---|:---|:---|
| `UMS_S3_ENDPOINT_URL` | `http://localhost:7070` | Empty for AWS itself. Must be `https` unless the host is local |
| `UMS_S3_BUCKET` | `ums` | Bucket name |
| `UMS_S3_REGION` | `us-east-1` | Region |
| `UMS_S3_ACCESS_KEY`, `UMS_S3_SECRET_KEY` | unset | Set both or neither; empty counts as unset. Unset: the built-in local key for a local endpoint, otherwise the instance role. Without any credentials the application does not start |
| `UMS_UPLOAD_URL_TTL_SECONDS` | `300` | Lifetime of an upload URL, 1 to 604800 |
| `UMS_DOWNLOAD_URL_TTL_SECONDS` | `900` | Lifetime of a download URL, 1 to 604800 |
| `UMS_UPLOAD_LIMIT` | `20/hour` | Upload tickets per user |

A deployment must configure on the bucket:

- private bucket, encryption at rest;
- CORS allowing `PUT` and `GET` from the client application's origin;
- a lifecycle rule that deletes objects under `uploads/` after one day (abandoned uploads).

## Checks

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest --cov
uv run pip-audit
```

## Settings

Read from the process environment only, prefix `UMS_`. Defaults in `app/core/config.py` match
`compose.yaml`. `UMS_JWT_SECRET` (32 characters or more) has no default. Tune
`UMS_PASSWORD_TIME_COST` with `uv run python -m scripts.benchmark_password_hashing`.
`UMS_REGISTER_LIMIT_PER_IP` (default `60/hour`) limits registration and ShareLink redemption per
caller address.

## Behind a proxy

Rate limits (including login) and stored client hashes use the caller's address. Behind a reverse
proxy or load balancer that is the proxy's address, so all callers share one login limit. Start
uvicorn with the proxy's own address or network:

```bash
uv run uvicorn --factory app.main:create_app --no-access-log \
  --proxy-headers --forwarded-allow-ips=10.0.0.10
```

By default only `127.0.0.1` and `::1` are trusted. Do not use `*`: uvicorn then takes the first
entry of `X-Forwarded-For`, which the caller can set to anything, and the per-address limit can be
bypassed. The proxy must append to, or replace, `X-Forwarded-For`.
