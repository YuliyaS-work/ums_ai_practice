# Development

## Prerequisites

- [uv](https://docs.astral.sh/uv/). It installs Python 3.12 itself.
- Docker, running.

## Start

```bash
docker compose up -d --wait        # PostgreSQL on 5433, Redis on 6380
uv sync
export UMS_JWT_SECRET="$(uv run python -c 'import secrets; print(secrets.token_urlsafe(48))')"
uv run alembic upgrade head
uv run python -m app.cli create-super-admin --email you@example.com --first-name A --last-name B
uv run uvicorn --factory app.main:create_app --reload --no-access-log
uv run arq app.worker.CriticalWorker   # outbox relay
uv run arq app.worker.DefaultWorker    # maintenance crons
```

PowerShell: set variables with `$env:UMS_JWT_SECRET = "..."`.
On a Windows console that is not UTF-8, `lint-imports` needs `PYTHONUTF8=1`.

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
