# Epic-01 Phase 0 and First Identity Slices Implementation Plan

**Task:** TASK-001

> **For Claude:** Use `git-worktrees` to create isolated workspace, then implement with `coder` skill.

**Goal:** Build the platform foundation (Phase 0) and the first three identity slices: login and sessions, audit and feature flags, and authorization with tenant scopes.

**Architecture:** A FastAPI modular monolith, layered route -> service -> repository, on one PostgreSQL database, with API and ARQ worker processes sharing one composition root. Side effects go through a transactional outbox; every route declares its access rule, and tenant scope is resolved once per request.

**Tech Stack:** Python 3.12, uv, FastAPI 0.170, Pydantic v2, SQLAlchemy 2.0 async, Alembic, PostgreSQL 16, Redis 7, ARQ, argon2-cffi, zxcvbn, PyJWT, limits, uuid-utils, pytest, ruff, mypy, import-linter.

**Sources:** [design](brainstorm-design.md), [requirements](requirements-analyst-requirements.md), [architecture](../../specs/architect-architecture.md), [API spec](../../specs/api-designer-spec.md), [Conventions](../../Task/Epics/00_Backend_Conventions.md).

---

## Before you start

- Start Docker Desktop. The services come from `compose.yaml` (Task 1).
- PostgreSQL is published on **5433**, because a local PostgreSQL already holds 5432 on the development machine.
- The repository has no application code and is not a git repository. Task 1 initialises it.
- An existing `.venv` built with Python 3.14 is replaced by `uv sync` with 3.12.
- Run all commands from the repository root. Work through the tasks in order.
- A "Modify" block is a unified diff against the file as the earlier tasks left it.
- Copy code as written. The tasks were replayed in a fresh directory: each task's tests failed before its code and passed after it, with ruff, format, mypy, and the import contracts clean.

**Limits of that replay:** it ran on Windows with PostgreSQL 17.6 and a `fakeredis` TCP server in place of Redis 7. `compose.yaml`, PostgreSQL 16, real Redis, and the CI workflow have **not** been run. Treat Task 1 Step 2 and the first CI run as their first test.

## Findings that need a decision

| # | Finding | What the plan does | Who decides |
|:---:|:---|:---|:---|
| F1 | On a 16-core development machine one argon2id verification with the epic's parameters (`time_cost=3`) took about 40 ms, below the required 100 ms | Adds `UMS_PASSWORD_TIME_COST` (default 3, minimum 3). Tune it on the target hardware | Whoever owns deployment |
| F2 | On the same machine, measured throughput was about 45 verifications/s at `time_cost=3`, 26/s at 5 (72-91 ms), and 16/s at 8 (155 ms). At the 100 ms floor this is well under the 50 logins/s target (NFR-001) | Does not weaken hashing (G-13) | Client |

## Choices made while planning

These differ from, or add to, the specs. Change them in review if they are wrong.

- **Audit comes before login.** Refresh-token reuse must write an audit row.
- **All identity graph tables are one migration** (Task 9), not spread over later slices.
- **`GET /me` is part of this plan**, as the first authenticated route.
- The idempotency guard lives in `app/services/`, not `app/core/` (architecture section 2), because it queries a table.
- Response `email` fields are `str`, not `EmailStr`, and password fields carry no `StringConstraints`: `SecretStr` is never stripped.
- `create_audit_partitions` runs daily and at worker start, not monthly.
- The `retention` database role is created but has no grants until Epic-07 adds pruning.
- Access tokens carry no `act` claim yet; the impersonation slice adds it.

---


## Phase 0: foundation

### Task 1: Project skeleton

Creates the repository, the toolchain, and the local services. There is no application code yet.

**Files:**
- Create: `pyproject.toml`, `compose.yaml`, `docker/postgres-init.sql`, `DEVELOPMENT.md`

**Step 1: Initialise the repository** (it is not one yet)

```bash
git init -b main
git add .
git commit -m "chore: baseline specs, epics, and agent framework"
git switch -c feature/task-001-phase0-identity
```

**Step 2: Write the files**

Create these as empty files: `app/__init__.py`, `app/core/__init__.py`, `app/db/__init__.py`, `app/models/__init__.py`, `app/repositories/__init__.py`, `app/services/__init__.py`, `app/services/ports/__init__.py`, `app/integrations/__init__.py`, `app/jobs/__init__.py`, `app/api/__init__.py`, `app/api/v1/__init__.py`, `app/api/v1/identity/__init__.py`, `scripts/__init__.py`, `tests/__init__.py`, `tests/unit/__init__.py`, `tests/integration/__init__.py`, `tests/e2e/__init__.py`.

**Create `pyproject.toml`**

```toml
[project]
name = "ums"
version = "0.1.0"
description = "Multi-tenant sports-training platform backend"
requires-python = ">=3.12,<3.13"
dependencies = [
    "alembic>=1.14",
    "argon2-cffi>=23.1",
    "arq>=0.26",
    "asyncpg>=0.30",
    "fastapi>=0.170",
    "gunicorn>=23.0; sys_platform != 'win32'",
    "limits==5.8.0",
    "pydantic[email]>=2.10",
    "pydantic-settings>=2.6",
    "pyjwt>=2.10",
    "redis>=5.2,<6",
    "sqlalchemy[asyncio]>=2.0.36",
    "structlog>=24.4",
    "uuid-utils==1.3.0",
    "uvicorn[standard]>=0.32",
    "zxcvbn==4.5.0",
]

[dependency-groups]
dev = [
    "httpx>=0.28",
    "import-linter>=2.1",
    "mypy>=1.13",
    "pip-audit>=2.7",
    "pytest>=8.3",
    "pytest-asyncio>=0.25",
    "pytest-cov>=6.0",
    "ruff>=0.8",
]

[tool.uv]
package = false

[tool.ruff]
line-length = 100
target-version = "py312"
extend-exclude = [".claude", "Task", "specs", "tasks"]

[tool.ruff.lint]
select = ["E", "F", "I", "UP", "B", "ASYNC", "S", "SIM", "RUF"]

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S101", "S105", "S106", "S107", "S608"]

[tool.ruff.lint.flake8-bugbear]
extend-immutable-calls = ["fastapi.Depends", "fastapi.Query", "fastapi.Header"]

[tool.mypy]
python_version = "3.12"
strict = true
plugins = ["pydantic.mypy"]

[[tool.mypy.overrides]]
module = ["limits.*", "zxcvbn.*"]
ignore_missing_imports = true

[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]
addopts = "--strict-markers"
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "session"
asyncio_default_test_loop_scope = "session"

[tool.coverage.run]
branch = true
source = ["app"]
concurrency = ["thread", "greenlet"]
```

**Create `compose.yaml`**

```yaml
services:
  postgres:
    image: postgres:16
    environment:
      POSTGRES_PASSWORD: postgres
    ports: ["127.0.0.1:5433:5432"]
    volumes:
      - ./docker/postgres-init.sql:/docker-entrypoint-initdb.d/init.sql:ro
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres -d ums_test"]
      interval: 2s
      retries: 30
  redis:
    image: redis:7
    ports: ["127.0.0.1:6379:6379"]
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 2s
      retries: 30
```

**Create `docker/postgres-init.sql`**

```sql
-- Local development and CI only. Production passwords come from the deployment.
CREATE ROLE migrator LOGIN PASSWORD 'migrator';
CREATE ROLE app LOGIN PASSWORD 'app';
CREATE ROLE retention LOGIN PASSWORD 'retention';
CREATE DATABASE ums OWNER migrator;
CREATE DATABASE ums_test OWNER migrator;
```

**Create `DEVELOPMENT.md`**

````markdown
# Development

## Prerequisites

- [uv](https://docs.astral.sh/uv/). It installs Python 3.12 itself.
- Docker, running.

## Start

```bash
docker compose up -d --wait        # PostgreSQL on 5433, Redis on 6379
uv sync
export UMS_JWT_SECRET="$(uv run python -c 'import secrets; print(secrets.token_urlsafe(48))')"
uv run alembic upgrade head
uv run python -m app.cli create-super-admin --email you@example.com --first-name A --last-name B
uv run uvicorn --factory app.main:create_app --reload --no-access-log
uv run arq app.worker.CriticalWorker   # outbox relay
uv run arq app.worker.DefaultWorker    # maintenance crons
```

PowerShell: set variables with `$env:UMS_JWT_SECRET = "..."`.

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
````

**Create `tests/conftest.py`**

```python
"""Defaults match compose.yaml. Unit tests need no services; the other tiers do."""

import os

os.environ.setdefault("UMS_JWT_SECRET", "test-secret-test-secret-test-secret-123")
os.environ.setdefault("UMS_DATABASE_URL", "postgresql+asyncpg://app:app@localhost:5433/ums_test")
os.environ.setdefault(
    "UMS_MIGRATION_DATABASE_URL",
    "postgresql+asyncpg://migrator:migrator@localhost:5433/ums_test",
)
os.environ.setdefault("UMS_REDIS_URL", "redis://localhost:6379/1")
```

**Step 3: Verify**

```bash
uv sync
docker compose up -d --wait
uv run ruff check .
```

Expected: `uv.lock` is created, both containers report healthy, and ruff prints `All checks passed!`

**Step 4: Commit** (run `/verify` first)

```bash
git add pyproject.toml compose.yaml docker/postgres-init.sql DEVELOPMENT.md app/__init__.py app/core/__init__.py app/db/__init__.py app/models/__init__.py app/repositories/__init__.py app/services/__init__.py app/services/ports/__init__.py app/integrations/__init__.py app/jobs/__init__.py app/api/__init__.py app/api/v1/__init__.py app/api/v1/identity/__init__.py scripts/__init__.py tests/__init__.py tests/unit/__init__.py tests/integration/__init__.py tests/e2e/__init__.py tests/conftest.py uv.lock
git commit -m "chore: project skeleton with uv, ruff, mypy, pytest, and compose services"
```

### Task 2: Core utilities

Errors, clock, ids, settings, logging with redaction, pagination, and money. Domain code never calls `datetime.now()`; it takes a `Clock`.

**Files:**
- Create: `app/core/errors.py`, `app/core/clock.py`, `app/core/ids.py`, `app/core/config.py`, `app/core/request_context.py`, `app/core/logging.py`, `app/core/pagination.py`, `app/core/money.py`
- Test: `tests/support.py`, `tests/unit/test_core.py`

**Step 1: Write the failing tests**

**Create `tests/support.py`**

```python
from datetime import datetime, timedelta

PASSWORD = "correct-horse-battery-staple"


class FakeClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: float) -> None:
        self._now += timedelta(**kwargs)
```

**Create `tests/unit/test_core.py`**

```python
import pytest

from app.core.errors import UnprocessableError
from app.core.ids import new_id
from app.core.logging import redact
from app.core.money import Money
from app.core.pagination import decode_cursor, encode_cursor, paginate


def test_new_id_is_time_ordered_uuid7() -> None:
    ids = [new_id() for _ in range(100)]
    assert ids == sorted(ids)
    assert ids[0].version == 7


def test_redact_masks_sensitive_keys_when_nested() -> None:
    event = redact(None, "info", {"email": "a@b.co", "ctx": {"Password": "x", "id": "1"}})
    assert event == {"email": "[redacted]", "ctx": {"Password": "[redacted]", "id": "1"}}


def test_cursor_round_trips() -> None:
    value = new_id()
    assert decode_cursor(encode_cursor(value)) == value


def test_decode_cursor_rejects_garbage() -> None:
    with pytest.raises(UnprocessableError):
        decode_cursor("not-a-cursor")


def test_paginate_reports_more_when_extra_row_selected() -> None:
    rows = [new_id() for _ in range(3)]
    page = paginate(rows, 2, key=lambda row: row)
    assert page.items == rows[:2]
    assert page.has_more
    assert page.next_cursor == encode_cursor(rows[1])


def test_paginate_has_no_cursor_on_last_page() -> None:
    rows = [new_id()]
    page = paginate(rows, 2, key=lambda row: row)
    assert (page.has_more, page.next_cursor) == (False, None)


def test_money_adds_cents_and_rejects_floats() -> None:
    assert Money(150) + Money(250) == Money(400)
    with pytest.raises(TypeError):
        Money(1.5)  # type: ignore[arg-type]
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/test_core.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.core.errors'`.

**Step 3: Write the implementation**

**Create `app/core/errors.py`**

```python
"""Domain exceptions. `app/api/errors.py` is the only place that turns them into responses."""

from collections.abc import Mapping


class AppError(Exception):
    status_code = 500
    code = "INTERNAL_ERROR"
    message = "Internal server error"

    def __init__(
        self,
        code: str | None = None,
        message: str | None = None,
        *,
        details: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self.code = code or type(self).code
        self.message = message or type(self).message
        self.details = dict(details or {})
        self.headers = dict(headers or {})
        super().__init__(f"{self.code}: {self.message}")


class NotAuthenticatedError(AppError):
    status_code, code, message = 401, "NOT_AUTHENTICATED", "Authentication required"


class PaymentRequiredError(AppError):
    status_code, code, message = 402, "PAYMENT_REQUIRED", "Payment required"


class PermissionDeniedError(AppError):
    status_code, code, message = 403, "FORBIDDEN", "Not allowed"


class NotFoundError(AppError):
    status_code, code, message = 404, "NOT_FOUND", "Resource not found"


class ConflictError(AppError):
    status_code, code, message = 409, "CONFLICT", "Conflict"


class UnprocessableError(AppError):
    status_code, code, message = 422, "VALIDATION_ERROR", "Validation failed"


class RateLimitedError(AppError):
    status_code, code, message = 429, "RATE_LIMITED", "Too many requests"


class ExternalServiceError(AppError):
    status_code, code, message = 502, "EXTERNAL_SERVICE_ERROR", "Upstream service failed"


class ServiceUnavailableError(AppError):
    status_code, code, message = 503, "SERVICE_UNAVAILABLE", "Service temporarily unavailable"
```

**Create `app/core/clock.py`**

```python
from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)
```

**Create `app/core/ids.py`**

```python
"""The only module that imports `uuid_utils`."""

from uuid import UUID

from uuid_utils.compat import uuid7


def new_id() -> UUID:
    return uuid7()
```

**Create `app/core/config.py`**

```python
from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the process environment only. No env file is loaded."""

    model_config = SettingsConfigDict(env_prefix="UMS_", frozen=True)

    database_url: str = "postgresql+asyncpg://app:app@localhost:5433/ums"
    migration_database_url: str = "postgresql+asyncpg://migrator:migrator@localhost:5433/ums"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: SecretStr = Field(min_length=32)

    access_token_ttl_seconds: int = 900
    refresh_token_ttl_days: int = 30
    password_hash_workers: int = Field(default=4, ge=1)
    password_time_cost: int = Field(default=3, ge=3)
    db_pool_size: int = 10
    db_max_overflow: int = 10

    login_limit_per_ip: str = "10/minute"
    login_limit_per_identifier: str = "5/minute"
    default_limit: str = "300/minute"


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

**Create `app/core/request_context.py`**

```python
from contextvars import ContextVar

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
```

**Create `app/core/logging.py`**

```python
import logging
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog

REDACTED_KEYS = frozenset(
    {
        "authorization",
        "birth_date",
        "code",
        "email",
        "identifier",
        "password",
        "phone",
        "refresh_token",
        "access_token",
        "share_code",
        "token",
        "username",
    }
)


def redact(
    _logger: object, _method: str, event: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    for key, value in event.items():
        if key.lower() in REDACTED_KEYS:
            event[key] = "[redacted]"
        elif isinstance(value, MutableMapping):
            event[key] = redact(_logger, _method, dict(value))
    return event


def configure_logging() -> None:
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            redact,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
```

**Create `app/core/pagination.py`**

```python
"""Keyset pagination. The cursor is the last id of a page; UUIDv7 ids sort by creation time."""

import base64
import binascii
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from app.core.errors import UnprocessableError


@dataclass(frozen=True)
class CursorPage[T]:
    items: list[T]
    next_cursor: str | None
    has_more: bool


def encode_cursor(last_id: UUID) -> str:
    return base64.urlsafe_b64encode(last_id.bytes).decode().rstrip("=")


def decode_cursor(cursor: str) -> UUID:
    try:
        return UUID(bytes=base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (ValueError, binascii.Error) as err:
        raise UnprocessableError(message="Invalid cursor") from err


def paginate[T](rows: Sequence[T], limit: int, key: Callable[[T], UUID]) -> CursorPage[T]:
    """`rows` must have been selected with `limit + 1`."""
    has_more = len(rows) > limit
    items = list(rows[:limit])
    next_cursor = encode_cursor(key(items[-1])) if has_more else None
    return CursorPage(items=items, next_cursor=next_cursor, has_more=has_more)
```

**Create `app/core/money.py`**

```python
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Money:
    amount_cents: int
    currency: Literal["usd"] = "usd"

    def __post_init__(self) -> None:
        if not isinstance(self.amount_cents, int) or isinstance(self.amount_cents, bool):
            raise TypeError("amount_cents must be an int")
        if self.amount_cents < 0:
            raise ValueError("amount_cents must not be negative")

    def __add__(self, other: "Money") -> "Money":
        return Money(self.amount_cents + other.amount_cents, self.currency)
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/unit/test_core.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run pytest
```

Expected: all pass. The full suite has 7 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/support.py tests/unit/test_core.py app/core/errors.py app/core/clock.py app/core/ids.py app/core/config.py app/core/request_context.py app/core/logging.py app/core/pagination.py app/core/money.py
git commit -m "feat(core): errors, clock, ids, settings, logging, pagination, money"
```

### Task 3: Database, unit of work, and migrations

The outermost `transaction()` commits and nested calls join it. Migrations run as `migrator`; the application connects as `app`, which cannot change the schema.

**Files:**
- Create: `app/db/base.py`, `app/db/engine.py`, `app/db/unit_of_work.py`, `app/models/system.py`, `alembic.ini`, `app/db/alembic/env.py`, `app/db/alembic/script.py.mako`, `app/db/alembic/versions/0001_system.py`
- Modify: `app/models/__init__.py`
- Test: `tests/fixtures_db.py`, `tests/integration/test_migrations.py`, `tests/integration/test_unit_of_work.py`, `tests/conftest.py`

**Step 1: Write the failing tests**

**Create `tests/fixtures_db.py`**

```python
"""Real PostgreSQL and Redis, wiped before each test that asks for them."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.config import Config
from arq.connections import ArqRedis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

import app.models  # noqa: F401  (the truncate list comes from Base.metadata)
from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.engine import create_engine
from app.db.unit_of_work import Database
from tests.support import FakeClock


@pytest.fixture(scope="session")
def settings() -> Settings:
    settings = get_settings()
    # The fixtures below truncate every table.
    assert settings.database_url.endswith("_test"), "refusing to wipe a non-test database"
    return settings


@pytest.fixture(scope="session")
async def migrated(settings: Settings) -> None:
    await asyncio.to_thread(command.upgrade, Config("alembic.ini"), "head")


@pytest.fixture(scope="session")
async def owner_engine(settings: Settings, migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(settings.migration_database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(datetime.now(UTC))


@pytest.fixture
async def clean(owner_engine: AsyncEngine) -> None:
    tables = list(Base.metadata.tables)
    async with owner_engine.begin() as connection:
        # audit_log rejects TRUNCATE; only its owner can lift the trigger.
        if "audit_log" in tables:
            await connection.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        await connection.execute(text(f"TRUNCATE {', '.join(tables)} CASCADE"))
        if "audit_log" in tables:
            await connection.execute(text("ALTER TABLE audit_log ENABLE TRIGGER USER"))


@pytest.fixture
async def db(settings: Settings, clean: None) -> AsyncIterator[Database]:
    engine = create_engine(settings)
    yield Database(engine)
    await engine.dispose()


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[ArqRedis]:
    client: ArqRedis = ArqRedis.from_url(settings.redis_url)
    await client.flushdb()
    yield client
    await client.aclose()
```

**Create `tests/integration/test_migrations.py`**

```python
import asyncio

import pytest
from alembic import command
from alembic.config import Config


@pytest.mark.usefixtures("migrated")
async def test_migrations_downgrade_upgrade_and_match_the_models() -> None:
    config = Config("alembic.ini")
    await asyncio.to_thread(command.downgrade, config, "base")
    await asyncio.to_thread(command.upgrade, config, "head")
    await asyncio.to_thread(command.check, config)
```

**Create `tests/integration/test_unit_of_work.py`**

```python
import pytest
from sqlalchemy import func, select

from app.core.ids import new_id
from app.db.unit_of_work import Database
from app.models.system import OutboxJob


def row(name: str) -> OutboxJob:
    return OutboxJob(id=new_id(), queue="default", job_name=name, payload={})


async def count(db: Database) -> int:
    async with db.transaction() as session:
        return await session.scalar(select(func.count()).select_from(OutboxJob)) or 0


async def test_nested_transaction_shares_the_session(db: Database) -> None:
    async with db.transaction() as outer, db.transaction() as inner:
        assert inner is outer
        assert db.in_transaction
    assert not db.in_transaction


async def test_nested_transaction_rolls_back_with_the_outer_one(db: Database) -> None:
    with pytest.raises(RuntimeError):
        async with db.transaction():
            async with db.transaction() as inner:
                inner.add(row("noop"))
            raise RuntimeError("boom")
    assert await count(db) == 0
```

**Modify `tests/conftest.py`**

```diff
--- a/tests/conftest.py
+++ b/tests/conftest.py
@@ -9,3 +9,5 @@
     "postgresql+asyncpg://migrator:migrator@localhost:5433/ums_test",
 )
 os.environ.setdefault("UMS_REDIS_URL", "redis://localhost:6379/1")
+
+pytest_plugins = ["tests.fixtures_db"]
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/integration/test_migrations.py tests/integration/test_unit_of_work.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.models.system'` (or `app.db.base`) while loading the fixtures.

**Step 3: Write the implementation**

**Create `app/db/base.py`**

```python
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, MetaData, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Timestamps:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


def pg_enum(enum: type[StrEnum], name: str) -> Enum:
    """A native PostgreSQL enum storing the member values, not the member names."""
    return Enum(enum, name=name, values_callable=lambda members: [m.value for m in members])
```

**Create `app/db/engine.py`**

```python
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
    )
```

**Create `app/db/unit_of_work.py`**

```python
"""The outermost `transaction()` commits; nested calls join the same session.

Never start concurrent tasks inside a transaction: they would inherit and share the session.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker


class Database:
    def __init__(self, engine: AsyncEngine) -> None:
        self._sessions = async_sessionmaker(engine, expire_on_commit=False)
        self._current: ContextVar[AsyncSession | None] = ContextVar("session", default=None)

    @property
    def in_transaction(self) -> bool:
        return self._current.get() is not None

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        current = self._current.get()
        if current is not None:
            yield current
            return
        async with self._sessions() as session, session.begin():
            token = self._current.set(session)
            try:
                yield session
            finally:
                self._current.reset(token)
```

**Create `app/models/system.py`**

```python
from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Index, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class OutboxJob(Base):
    __tablename__ = "outbox_jobs"
    __table_args__ = (
        Index(
            "ix_outbox_jobs_pending",
            "available_at",
            postgresql_where=text("dispatched_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    queue: Mapped[str]
    job_name: Mapped[str]
    payload: Mapped[dict[str, str]] = mapped_column(JSONB)
    dedup_key: Mapped[str | None] = mapped_column(unique=True)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(primary_key=True)
    principal_id: Mapped[UUID] = mapped_column(primary_key=True)
    endpoint: Mapped[str]
    request_hash: Mapped[str]
    response_status: Mapped[int | None]
    response_body: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    claimed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
```

**Create `alembic.ini`**

```ini
[alembic]
script_location = app/db/alembic
prepend_sys_path = .
path_separator = os

[loggers]
keys = root

[handlers]
keys = console

[formatters]
keys = generic

[logger_root]
level = WARNING
handlers = console

[handler_console]
class = StreamHandler
args = (sys.stderr,)
formatter = generic

[formatter_generic]
format = %(levelname)s [%(name)s] %(message)s
```

**Create `app/db/alembic/env.py`**

```python
import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401  (registers tables on Base.metadata)
from app.core.config import get_settings
from app.db.base import Base

if context.config.config_file_name:
    fileConfig(context.config.config_file_name, disable_existing_loggers=False)


def include_object(obj: object, name: str | None, type_: str, *_: object) -> bool:
    # Monthly audit partitions exist only in the database.
    return not (type_ == "table" and name is not None and name.startswith("audit_log_"))


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection, target_metadata=Base.metadata, include_object=include_object
    )
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    engine = create_async_engine(get_settings().migration_database_url)
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
    await engine.dispose()


asyncio.run(main())
```

**Create `app/db/alembic/script.py.mako`**

```mako
"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
"""

import sqlalchemy as sa
from alembic import op
${imports if imports else ""}
revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = ${repr(branch_labels)}
depends_on = ${repr(depends_on)}


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
```

**Create `app/db/alembic/versions/0001_system.py`**

```python
"""extensions, application grants, outbox_jobs, idempotency_keys

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def timestamptz(name: str, *, nullable: bool = False, default: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=sa.func.now() if default else None,
    )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    # Everything migrator creates from here on is usable by the application role.
    op.execute("GRANT USAGE ON SCHEMA public TO app")
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app"
    )

    op.create_table(
        "outbox_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("queue", sa.String(), nullable=False),
        sa.Column("job_name", sa.String(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("dedup_key", sa.String(), nullable=True),
        timestamptz("available_at", default=True),
        timestamptz("dispatched_at", nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        timestamptz("created_at", default=True),
        sa.PrimaryKeyConstraint("id", name="pk_outbox_jobs"),
        sa.UniqueConstraint("dedup_key", name="uq_outbox_jobs_dedup_key"),
    )
    op.create_index(
        "ix_outbox_jobs_pending",
        "outbox_jobs",
        ["available_at"],
        postgresql_where=sa.text("dispatched_at IS NULL"),
    )

    op.create_table(
        "idempotency_keys",
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("principal_id", sa.Uuid(), nullable=False),
        sa.Column("endpoint", sa.String(), nullable=False),
        sa.Column("request_hash", sa.String(), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_body", postgresql.JSONB(), nullable=True),
        timestamptz("claimed_at"),
        timestamptz("created_at", default=True),
        sa.PrimaryKeyConstraint("key", "principal_id", name="pk_idempotency_keys"),
    )
    op.create_index("ix_idempotency_keys_created_at", "idempotency_keys", ["created_at"])


def downgrade() -> None:
    op.drop_table("idempotency_keys")
    op.drop_table("outbox_jobs")
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        "REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM app"
    )
    op.execute("REVOKE USAGE ON SCHEMA public FROM app")
```

**Modify `app/models/__init__.py`**

```diff
--- a/app/models/__init__.py
+++ b/app/models/__init__.py
@@ -0,0 +1,5 @@
+"""Importing this package registers every table on `Base.metadata`."""
+
+from app.models import system
+
+__all__ = ["system"]
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/integration/test_migrations.py tests/integration/test_unit_of_work.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run pytest
```

Expected: all pass. The full suite has 10 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/fixtures_db.py tests/integration/test_migrations.py tests/integration/test_unit_of_work.py tests/conftest.py app/db/base.py app/db/engine.py app/db/unit_of_work.py app/models/system.py alembic.ini app/db/alembic/env.py app/db/alembic/script.py.mako app/db/alembic/versions/0001_system.py app/models/__init__.py
git commit -m "feat(db): unit of work, alembic, outbox and idempotency tables"
```

### Task 4: Transactional outbox

A service writes an `outbox_jobs` row in the same transaction as its change; a relay moves due rows to ARQ. Delivery is at-least-once.

**Files:**
- Create: `app/db/outbox.py`, `app/services/ports/job_queue.py`, `app/integrations/arq_queue.py`, `app/services/outbox_relay.py`
- Test: `tests/integration/test_outbox.py`

**Step 1: Write the failing tests**

**Create `tests/integration/test_outbox.py`**

```python
from collections.abc import Mapping

from arq.connections import ArqRedis
from sqlalchemy import func, select

from app.db.outbox import QueueName, add_job
from app.db.unit_of_work import Database
from app.integrations.arq_queue import ArqJobQueue
from app.models.system import OutboxJob
from app.services.outbox_relay import OutboxRelay
from tests.support import FakeClock


class FakeQueue:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[tuple[str, str, str]] = []

    async def enqueue(
        self, queue: str, job_name: str, payload: Mapping[str, str], job_id: str
    ) -> None:
        if self.fail:
            raise ConnectionError
        self.sent.append((queue, job_name, job_id))


async def add(db: Database, queue: QueueName = QueueName.DEFAULT, **kwargs: str) -> None:
    async with db.transaction() as session:
        await add_job(session, queue, "noop", {"user_id": "1"}, **kwargs)  # type: ignore[arg-type]


async def test_add_job_ignores_a_repeated_dedup_key(db: Database) -> None:
    await add(db, dedup_key="once")
    await add(db, dedup_key="once")
    async with db.transaction() as session:
        assert await session.scalar(select(func.count()).select_from(OutboxJob)) == 1


async def test_relay_dispatches_each_row_once(db: Database, clock: FakeClock) -> None:
    queue = FakeQueue()
    relay = OutboxRelay(db, queue, clock)
    await add(db, QueueName.CRITICAL)
    clock.advance(seconds=1)
    assert await relay.relay() == 1
    assert await relay.relay() == 0
    assert queue.sent[0][:2] == ("critical", "noop")


async def test_relay_backs_off_when_the_queue_is_down(db: Database, clock: FakeClock) -> None:
    queue = FakeQueue(fail=True)
    relay = OutboxRelay(db, queue, clock)
    await add(db)
    clock.advance(seconds=1)
    assert await relay.relay() == 0
    queue.fail = False
    assert await relay.relay() == 0  # not due yet
    clock.advance(seconds=2)
    assert await relay.relay() == 1


async def test_real_queue_accepts_a_relayed_job(
    db: Database, redis: ArqRedis, clock: FakeClock
) -> None:
    await add(db)
    clock.advance(seconds=1)
    assert await OutboxRelay(db, ArqJobQueue(redis), clock).relay() == 1
    assert await redis.zcard("arq:queue:default") == 1
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/integration/test_outbox.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.db.outbox'`.

**Step 3: Write the implementation**

**Create `app/db/outbox.py`**

```python
from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import new_id
from app.models.system import OutboxJob


class QueueName(StrEnum):
    CRITICAL = "critical"
    DEFAULT = "default"


async def add_job(
    session: AsyncSession,
    queue: QueueName,
    job_name: str,
    payload: Mapping[str, str],
    *,
    dedup_key: str | None = None,
    available_at: datetime | None = None,
) -> None:
    """Insert in the caller's transaction. Payloads carry ids only."""
    values: dict[str, object] = {
        "id": new_id(),
        "queue": queue.value,
        "job_name": job_name,
        "payload": dict(payload),
        "dedup_key": dedup_key,
    }
    if available_at is not None:
        values["available_at"] = available_at
    await session.execute(
        insert(OutboxJob).values(values).on_conflict_do_nothing(index_elements=["dedup_key"])
    )
```

**Create `app/services/ports/job_queue.py`**

```python
from collections.abc import Mapping
from typing import Protocol


class JobQueue(Protocol):
    async def enqueue(
        self, queue: str, job_name: str, payload: Mapping[str, str], job_id: str
    ) -> None: ...
```

**Create `app/integrations/arq_queue.py`**

```python
"""The only producer-side module that knows ARQ."""

from collections.abc import Mapping

from arq.connections import ArqRedis


def queue_key(queue: str) -> str:
    return f"arq:queue:{queue}"


class ArqJobQueue:
    def __init__(self, redis: ArqRedis) -> None:
        self._redis = redis

    async def enqueue(
        self, queue: str, job_name: str, payload: Mapping[str, str], job_id: str
    ) -> None:
        await self._redis.enqueue_job(
            job_name, dict(payload), _job_id=job_id, _queue_name=queue_key(queue)
        )
```

**Create `app/services/outbox_relay.py`**

```python
from datetime import timedelta

import structlog
from sqlalchemy import select

from app.core.clock import Clock
from app.db.unit_of_work import Database
from app.models.system import OutboxJob
from app.services.ports.job_queue import JobQueue

log = structlog.get_logger()


class OutboxRelay:
    def __init__(self, db: Database, queue: JobQueue, clock: Clock) -> None:
        self._db, self._queue, self._clock = db, queue, clock

    async def relay(self, batch_size: int = 100) -> int:
        """Dispatch due rows. The enqueue happens under the row lock on purpose: if the process
        dies before commit, the row is sent again with the same job id (at-least-once)."""
        sent = 0
        async with self._db.transaction() as session:
            now = self._clock.now()
            rows = await session.scalars(
                select(OutboxJob)
                .where(OutboxJob.dispatched_at.is_(None), OutboxJob.available_at <= now)
                .order_by(OutboxJob.available_at, OutboxJob.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
            for job in rows:
                try:
                    await self._queue.enqueue(job.queue, job.job_name, job.payload, str(job.id))
                except Exception:
                    job.attempts += 1
                    job.available_at = now + timedelta(seconds=min(2**job.attempts, 300))
                    log.exception("outbox_enqueue_failed", job_id=str(job.id))
                else:
                    job.dispatched_at = now
                    sent += 1
        return sent
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/integration/test_outbox.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run pytest
```

Expected: all pass. The full suite has 14 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/integration/test_outbox.py app/db/outbox.py app/services/ports/job_queue.py app/integrations/arq_queue.py app/services/outbox_relay.py
git commit -m "feat(db): transactional outbox, JobQueue protocol, and relay"
```

### Task 5: Idempotency guard

Used by later epics for money and capacity endpoints. It must be the outermost call, because the claim commits before the operation runs.

**Files:**
- Create: `app/services/idempotency.py`
- Test: `tests/integration/test_idempotency.py`

**Step 1: Write the failing tests**

**Create `tests/integration/test_idempotency.py`**

```python
import asyncio
from collections.abc import Awaitable, Callable, Mapping
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.core.errors import ConflictError
from app.core.ids import new_id
from app.db.unit_of_work import Database
from app.models.system import IdempotencyKey
from app.services.idempotency import IdempotencyGuard, StoredResponse
from tests.support import FakeClock

PRINCIPAL = new_id()


async def count(db: Database) -> int:
    async with db.transaction() as session:
        return await session.scalar(select(func.count()).select_from(IdempotencyKey)) or 0


async def run_once(
    guard: IdempotencyGuard,
    operation: Callable[[], Awaitable[StoredResponse]],
    *,
    key: str = "k1",
    principal_id: UUID = PRINCIPAL,
    request: Mapping[str, object] | None = None,
) -> StoredResponse:
    return await guard.run(
        key=key,
        principal_id=principal_id,
        endpoint="POST /x",
        request=request or {},
        operation=operation,
    )


async def ok() -> StoredResponse:
    return StoredResponse(200, {})


async def test_idempotent_operation_runs_once_and_replays(db: Database, clock: FakeClock) -> None:
    guard = IdempotencyGuard(db, clock)
    calls: list[int] = []

    async def operation() -> StoredResponse:
        calls.append(1)
        return StoredResponse(201, {"id": "a"})

    first = await run_once(guard, operation, request={"a": 1})
    again = await run_once(guard, operation, request={"a": 1})
    assert first == again
    assert len(calls) == 1
    with pytest.raises(ConflictError) as err:
        await run_once(guard, operation, request={"a": 2})
    assert err.value.code == "IDEMPOTENCY_KEY_REUSED"


async def test_idempotency_key_in_progress_is_refused(db: Database, clock: FakeClock) -> None:
    guard = IdempotencyGuard(db, clock)
    started, release = asyncio.Event(), asyncio.Event()

    async def slow() -> StoredResponse:
        started.set()
        await release.wait()
        return StoredResponse(200, {})

    running = asyncio.create_task(run_once(guard, slow))
    await started.wait()
    with pytest.raises(ConflictError) as err:
        await run_once(guard, slow)
    assert (err.value.code, err.value.headers["Retry-After"]) == ("REQUEST_IN_PROGRESS", "5")
    release.set()
    await running


async def test_idempotency_claim_is_released_on_failure_and_purged_after_48h(
    db: Database, clock: FakeClock
) -> None:
    guard = IdempotencyGuard(db, clock)

    async def failing() -> StoredResponse:
        raise ConflictError()

    with pytest.raises(ConflictError):
        await run_once(guard, failing)
    await run_once(guard, ok)
    clock.advance(hours=49)
    await guard.purge_expired()
    assert await count(db) == 0
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/integration/test_idempotency.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.services.idempotency'`.

**Step 3: Write the implementation**

**Create `app/services/idempotency.py`**

```python
"""Replay protection for endpoints that move money or consume capacity."""

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from app.core.clock import Clock
from app.core.errors import ConflictError
from app.db.unit_of_work import Database
from app.models.system import IdempotencyKey

STALE_CLAIM = timedelta(seconds=60)
RETENTION = timedelta(hours=48)


@dataclass(frozen=True)
class StoredResponse:
    status: int
    body: dict[str, object]


class IdempotencyGuard:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db, self._clock = db, clock

    async def run(
        self,
        *,
        key: str,
        principal_id: UUID,
        endpoint: str,
        request: Mapping[str, object],
        operation: Callable[[], Awaitable[StoredResponse]],
    ) -> StoredResponse:
        if self._db.in_transaction:
            raise RuntimeError("IdempotencyGuard must be the outermost call")
        request_hash = hashlib.sha256(
            json.dumps(request, sort_keys=True, default=str).encode()
        ).hexdigest()
        replay = await self._claim(key, principal_id, endpoint, request_hash)
        if replay is not None:
            return replay

        match = (IdempotencyKey.key == key, IdempotencyKey.principal_id == principal_id)
        try:
            response = await operation()
        except Exception:
            async with self._db.transaction() as session:
                await session.execute(delete(IdempotencyKey).where(*match))
            raise
        async with self._db.transaction() as session:
            await session.execute(
                update(IdempotencyKey)
                .where(*match)
                .values(response_status=response.status, response_body=response.body)
            )
        return response

    async def purge_expired(self) -> None:
        async with self._db.transaction() as session:
            await session.execute(
                delete(IdempotencyKey).where(
                    IdempotencyKey.created_at < self._clock.now() - RETENTION
                )
            )

    async def _claim(
        self, key: str, principal_id: UUID, endpoint: str, request_hash: str
    ) -> StoredResponse | None:
        """Return the stored response for a replay, or None once this caller holds the claim."""
        now = self._clock.now()
        async with self._db.transaction() as session:
            inserted = await session.scalar(
                insert(IdempotencyKey)
                .values(
                    key=key,
                    principal_id=principal_id,
                    endpoint=endpoint,
                    request_hash=request_hash,
                    claimed_at=now,
                )
                .on_conflict_do_nothing()
                .returning(IdempotencyKey.key)
            )
            if inserted is not None:
                return None
            row = await session.scalar(
                select(IdempotencyKey)
                .where(IdempotencyKey.key == key, IdempotencyKey.principal_id == principal_id)
                .with_for_update()
            )
            if row is None:  # the holder failed and released it between our two statements
                raise _in_progress()
            if (row.endpoint, row.request_hash) != (endpoint, request_hash):
                raise ConflictError("IDEMPOTENCY_KEY_REUSED", "Key used for a different request")
            if row.response_status is not None:
                return StoredResponse(row.response_status, row.response_body or {})
            if now - row.claimed_at < STALE_CLAIM:
                raise _in_progress()
            row.claimed_at = now
            return None


def _in_progress() -> ConflictError:
    return ConflictError(
        "REQUEST_IN_PROGRESS", "Request is still being processed", headers={"Retry-After": "5"}
    )
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/integration/test_idempotency.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run pytest
```

Expected: all pass. The full suite has 17 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/integration/test_idempotency.py app/services/idempotency.py
git commit -m "feat(core): idempotency guard"
```

### Task 6: Rate limiter

Fixed window with `limits`, using `implementation="redispy"` so no second Redis client is installed. Login and public writes fail closed when Redis is down; everything else fails open.

**Files:**
- Create: `app/core/rate_limit.py`
- Test: `tests/integration/test_rate_limit.py`

**Step 1: Write the failing tests**

**Create `tests/integration/test_rate_limit.py`**

```python
import pytest
from arq.connections import ArqRedis

from app.core.config import Settings
from app.core.errors import RateLimitedError, ServiceUnavailableError
from app.core.rate_limit import RateLimiter


async def test_refuses_the_call_over_the_limit(settings: Settings, redis: ArqRedis) -> None:
    limiter = RateLimiter(settings.redis_url)
    for _ in range(2):
        await limiter.check("2/minute", "t", "key")
    with pytest.raises(RateLimitedError) as err:
        await limiter.check("2/minute", "t", "key")
    assert 1 <= int(err.value.headers["Retry-After"]) <= 60


async def test_fails_open_or_closed_when_redis_is_down() -> None:
    limiter = RateLimiter("redis://localhost:1/0")
    await limiter.check("1/minute", "t", "key")
    with pytest.raises(ServiceUnavailableError):
        await limiter.check("1/minute", "t", "key", fail_closed=True)
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/integration/test_rate_limit.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.core.rate_limit'`.

**Step 3: Write the implementation**

**Create `app/core/rate_limit.py`**

```python
"""The only module that imports `limits`."""

import math
import time

import structlog
from limits import parse
from limits.aio.storage import RedisStorage
from limits.aio.strategies import FixedWindowRateLimiter

from app.core.errors import RateLimitedError, ServiceUnavailableError

log = structlog.get_logger()


class RateLimiter:
    def __init__(self, redis_url: str) -> None:
        self._storage = RedisStorage(f"async+{redis_url}", implementation="redispy")
        self._strategy = FixedWindowRateLimiter(self._storage)

    async def check(self, rule: str, scope: str, key: str, *, fail_closed: bool = False) -> None:
        """Count one request. `fail_closed` is for login and public writes (architecture §9)."""
        item = parse(rule)
        try:
            if await self._strategy.hit(item, scope, key):
                return
            reset_at = (await self._strategy.get_window_stats(item, scope, key)).reset_time
        except Exception as err:
            log.error("rate_limit_store_unavailable", scope=scope, error=type(err).__name__)
            if fail_closed:
                raise ServiceUnavailableError() from err
            return
        retry_after = max(1, math.ceil(reset_at - time.time()))
        raise RateLimitedError(headers={"Retry-After": str(retry_after)})
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/integration/test_rate_limit.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run pytest
```

Expected: all pass. The full suite has 19 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/integration/test_rate_limit.py app/core/rate_limit.py
git commit -m "feat(core): Redis rate limiter"
```

### Task 7: HTTP walking skeleton

Composition root, error envelope, correlation id, health endpoint, and the guard that every route declares who may call it. FastAPI 0.170 does not flatten included routers, so the guard walks `iter_route_contexts`; iterating `.routes` would silently check nothing.

**Files:**
- Create: `app/bootstrap.py`, `app/api/errors.py`, `app/api/middleware.py`, `app/api/v1/health.py`, `app/api/deps.py`, `app/main.py`
- Test: `tests/fixtures_app.py`, `tests/e2e/test_health.py`, `tests/conftest.py`, `tests/unit/test_route_access.py`

**Step 1: Write the failing tests**

**Create `tests/fixtures_app.py`**

```python
"""The composed application: a container for service tests, a client for HTTP tests."""

from collections.abc import AsyncIterator

import httpx
import pytest

from app.bootstrap import Container, build_container
from app.core.config import Settings
from app.main import create_app
from tests.support import FakeClock


@pytest.fixture
async def app_client(
    settings: Settings, clean: None, clock: FakeClock
) -> AsyncIterator[tuple[httpx.AsyncClient, Container]]:
    app = create_app(settings, clock)
    container: Container = app.state.container
    await container.redis.flushdb()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, container
    await container.aclose()


@pytest.fixture
def client(app_client: tuple[httpx.AsyncClient, Container]) -> httpx.AsyncClient:
    return app_client[0]


@pytest.fixture
def container(app_client: tuple[httpx.AsyncClient, Container]) -> Container:
    return app_client[1]


@pytest.fixture
async def bare_container(
    settings: Settings, clean: None, clock: FakeClock
) -> AsyncIterator[Container]:
    container = build_container(settings, clock)
    await container.redis.flushdb()
    yield container
    await container.aclose()
```

**Create `tests/e2e/test_health.py`**

```python
import httpx


async def test_health_reports_ok_and_sets_a_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health", headers={"X-Request-ID": "trace-12345"})
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Request-ID"] == "trace-12345"


async def test_unknown_path_uses_the_error_envelope(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
```

**Modify `tests/conftest.py`**

```diff
--- a/tests/conftest.py
+++ b/tests/conftest.py
@@ -10,4 +10,4 @@
 )
 os.environ.setdefault("UMS_REDIS_URL", "redis://localhost:6379/1")
 
-pytest_plugins = ["tests.fixtures_db"]
+pytest_plugins = ["tests.fixtures_db", "tests.fixtures_app"]
```

**Create `tests/unit/test_route_access.py`**

```python
"""Guards tenancy: every route states who may call it (architecture section 6)."""

from collections.abc import Iterator

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts

from app.api.deps import AccessRule
from app.main import api_router


def walk(dependant: Dependant) -> Iterator[Dependant]:
    for child in dependant.dependencies:
        yield child
        yield from walk(child)


def routes() -> list[RouteContext]:
    # Included routers are not flattened into `.routes`, so walk the effective route contexts.
    return [
        context
        for context in iter_route_contexts(api_router().routes)
        if isinstance(context.original_route, APIRoute)
    ]


def rules(route: RouteContext) -> list[AccessRule]:
    return [
        rule
        for node in walk(route.dependant)
        if (rule := getattr(node.call, "__access__", None)) is not None
    ]


def test_every_route_is_enumerated() -> None:
    paths = {route.path for route in routes()}
    assert {"/api/v1/health"} <= paths


def test_every_route_declares_exactly_one_access_rule() -> None:
    wrong = [route.path for route in routes() if len(rules(route)) != 1]
    assert wrong == []
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/e2e/test_health.py tests/unit/test_route_access.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.bootstrap'`.

**Step 3: Write the implementation**

**Create `app/bootstrap.py`**

```python
"""Composition root shared by the API, the workers, and the CLI."""

from dataclasses import dataclass

from arq.connections import ArqRedis
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import Clock, SystemClock
from app.core.config import Settings
from app.core.rate_limit import RateLimiter
from app.db.engine import create_engine
from app.db.unit_of_work import Database
from app.integrations.arq_queue import ArqJobQueue
from app.services.idempotency import IdempotencyGuard
from app.services.outbox_relay import OutboxRelay


@dataclass
class Container:
    settings: Settings
    clock: Clock
    engine: AsyncEngine
    db: Database
    redis: ArqRedis
    limiter: RateLimiter
    idempotency: IdempotencyGuard
    relay: OutboxRelay

    async def aclose(self) -> None:
        await self.redis.aclose()
        await self.engine.dispose()


def build_container(settings: Settings, clock: Clock | None = None) -> Container:
    clock = clock or SystemClock()
    engine = create_engine(settings)
    db = Database(engine)
    redis: ArqRedis = ArqRedis.from_url(settings.redis_url)
    return Container(
        settings=settings,
        clock=clock,
        engine=engine,
        db=db,
        redis=redis,
        limiter=RateLimiter(settings.redis_url),
        idempotency=IdempotencyGuard(db, clock),
        relay=OutboxRelay(db, ArqJobQueue(redis), clock),
    )
```

**Create `app/api/errors.py`**

```python
"""The single place that turns exceptions into the error envelope."""

from collections.abc import Mapping
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from app.core.errors import AppError

log = structlog.get_logger()


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, object]


class ErrorResponse(BaseModel):
    error: ErrorBody


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {status: {"model": ErrorResponse} for status in statuses}


def _envelope(
    status: int,
    code: str,
    message: str,
    details: Mapping[str, object] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": dict(details or {})}}
    return JSONResponse(body, status_code=status, headers=dict(headers or {}))


async def _app_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)  # noqa: S101
    return _envelope(exc.status_code, exc.code, exc.message, exc.details, exc.headers)


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    # Only location and message: the raw error also carries the submitted value.
    fields = [
        {"field": ".".join(str(part) for part in error["loc"][1:]), "message": error["msg"]}
        for error in exc.errors()
    ]
    return _envelope(422, "VALIDATION_ERROR", "Validation failed", {"fields": fields})


async def _http_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)  # noqa: S101
    code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "HTTP_ERROR")
    return _envelope(exc.status_code, code, str(exc.detail), headers=exc.headers)


async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled_error", exc_info=exc)
    return _envelope(500, "INTERNAL_ERROR", "Internal server error")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(Exception, _unhandled)
```

**Create `app/api/middleware.py`**

```python
import re

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.ids import new_id
from app.core.request_context import request_id_var

SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
log = structlog.get_logger()


class RequestContextMiddleware:
    """Correlation id and access log. Logs the path only: query strings can hold secrets."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        supplied = Headers(scope=scope).get("x-request-id", "")
        request_id = supplied if SAFE_REQUEST_ID.fullmatch(supplied) else str(new_id())
        token = request_id_var.set(request_id)
        status = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        with structlog.contextvars.bound_contextvars(request_id=request_id):
            try:
                await self.app(scope, receive, send_with_id)
            finally:
                log.info("request", method=scope["method"], path=scope["path"], status=status)
                request_id_var.reset(token)
```

**Create `app/api/v1/health.py`**

```python
import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text

from app.api.deps import ContainerDep, public
from app.api.errors import error_responses
from app.core.errors import ServiceUnavailableError

router = APIRouter(tags=["health"])
log = structlog.get_logger()


class HealthResponse(BaseModel):
    status: str = "ok"


@router.get(
    "/health",
    response_model=HealthResponse,
    responses=error_responses(503),
    dependencies=[Depends(public(limited=False))],
)
async def health(container: ContainerDep) -> HealthResponse:
    try:
        async with container.db.transaction() as session:
            await session.execute(text("SELECT 1"))
        await container.redis.ping()
    except Exception as err:
        log.error("health_check_failed", error=type(err).__name__)
        raise ServiceUnavailableError() from err
    return HealthResponse()
```

**Create `app/api/deps.py`**

```python
"""Every route declares exactly one access rule: `public(...)` or, later, `require(...)`.

`tests/unit/test_route_access.py` enumerates the routes and fails on any that does not.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, cast

from fastapi import Depends, Request

from app.bootstrap import Container


def get_container(request: Request) -> Container:
    return cast(Container, request.app.state.container)


ContainerDep = Annotated[Container, Depends(get_container)]


@dataclass(frozen=True)
class AccessRule:
    callers: frozenset[str]  # empty means public


def public(*, limited: bool = True) -> Callable[..., Awaitable[None]]:
    async def allow(container: ContainerDep, request: Request) -> None:
        if limited:
            ip = request.client.host if request.client else "unknown"
            await container.limiter.check(container.settings.default_limit, "public", ip)

    allow.__access__ = AccessRule(frozenset())  # type: ignore[attr-defined]
    return allow
```

**Create `app/main.py`**

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

from app.api.errors import register_error_handlers
from app.api.middleware import RequestContextMiddleware
from app.api.v1 import health
from app.bootstrap import build_container
from app.core.clock import Clock
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging


def api_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    router.include_router(health.router)
    return router


def create_app(settings: Settings | None = None, clock: Clock | None = None) -> FastAPI:
    """Run with `uvicorn --factory app.main:create_app --no-access-log`."""
    configure_logging()
    container = build_container(settings or get_settings(), clock)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await container.aclose()

    app = FastAPI(
        title="Training Platform API",
        openapi_url="/api/v1/openapi.json",
        lifespan=lifespan,
    )
    app.state.container = container
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(api_router())
    return app
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/e2e/test_health.py tests/unit/test_route_access.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run pytest
```

Expected: all pass. The full suite has 23 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/fixtures_app.py tests/e2e/test_health.py tests/conftest.py tests/unit/test_route_access.py app/bootstrap.py app/api/errors.py app/api/middleware.py app/api/v1/health.py app/api/deps.py app/main.py
git commit -m "feat(api): app factory, error envelope, health check, route access guard"
```

### Task 8: Workers, import contracts, and CI

Two queues so a large broadcast cannot delay a payment webhook. ARQ builds a worker from the settings class's own attributes only, so do not move shared settings into a base class.

**Files:**
- Create: `app/jobs/retry.py`, `app/jobs/maintenance.py`, `app/worker.py`, `.importlinter`, `.github/workflows/ci.yml`
- Test: `tests/unit/test_retry.py`, `tests/integration/test_worker.py`

**Step 1: Write the failing tests**

**Create `tests/unit/test_retry.py`**

```python
from typing import Any

import pytest
from arq import Retry

from app.jobs.retry import MAX_TRIES, resilient


async def test_resilient_retries_with_backoff_then_dead_letters() -> None:
    @resilient
    async def broken(ctx: dict[str, Any]) -> None:
        raise ConnectionError

    with pytest.raises(Retry) as retry:
        await broken({"job_try": 2})
    assert retry.value.defer_score == 4000
    with pytest.raises(ConnectionError):
        await broken({"job_try": MAX_TRIES})
```

**Create `tests/integration/test_worker.py`**

```python
import pytest
from arq.worker import get_kwargs

from app.bootstrap import Container
from app.worker import CriticalWorker, DefaultWorker


def test_workers_listen_on_separate_queues() -> None:
    assert CriticalWorker.queue_name == "arq:queue:critical"
    assert DefaultWorker.queue_name == "arq:queue:default"


@pytest.mark.parametrize("worker", [CriticalWorker, DefaultWorker])
def test_arq_receives_every_worker_setting(worker: type) -> None:
    kwargs = get_kwargs(worker)
    expected = {"queue_name", "redis_settings", "on_startup", "on_shutdown", "max_tries"}
    assert expected <= set(kwargs)


async def test_every_cron_job_runs_against_the_real_services(bare_container: Container) -> None:
    ctx = {"container": bare_container, "job_try": 1}
    for worker in (CriticalWorker, DefaultWorker):
        for job in worker.cron_jobs:
            await job.coroutine(ctx)
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/test_retry.py tests/integration/test_worker.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.jobs.retry'`.

**Step 3: Write the implementation**

**Create `app/jobs/retry.py`**

```python
"""Five attempts with exponential backoff, then a dead-letter log record."""

import functools
from collections.abc import Awaitable, Callable
from typing import Any, cast

import structlog
from arq import Retry
from arq.typing import WorkerCoroutine

MAX_TRIES = 5
log = structlog.get_logger()

JobFunction = Callable[..., Awaitable[None]]


def resilient(job: JobFunction) -> WorkerCoroutine:
    @functools.wraps(job)
    async def run(ctx: dict[str, Any], *args: Any) -> None:
        try:
            await job(ctx, *args)
        except Exception as err:
            attempt = ctx.get("job_try", 1)
            if attempt >= MAX_TRIES:
                log.error(
                    "job_dead_lettered",
                    job=job.__name__,
                    job_id=ctx.get("job_id"),
                    error=type(err).__name__,
                    exc_info=True,
                )
                raise
            raise Retry(defer=2**attempt) from err

    return cast(WorkerCoroutine, run)
```

**Create `app/jobs/maintenance.py`**

```python
from typing import Any

from app.jobs.retry import resilient


@resilient
async def relay_outbox(ctx: dict[str, Any]) -> None:
    await ctx["container"].relay.relay()


@resilient
async def purge_idempotency_keys(ctx: dict[str, Any]) -> None:
    await ctx["container"].idempotency.purge_expired()
```

**Create `app/worker.py`**

```python
"""`uv run arq app.worker.CriticalWorker` and `uv run arq app.worker.DefaultWorker`."""

import logging
from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings

from app.bootstrap import build_container
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.outbox import QueueName
from app.integrations.arq_queue import queue_key
from app.jobs import maintenance
from app.jobs.retry import MAX_TRIES


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging()
    logging.getLogger("arq").propagate = False  # ARQ has its own handler
    ctx["container"] = build_container(get_settings())


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["container"].aclose()


# ARQ reads only a settings class's own attributes, so a shared base class would be ignored.
REDIS_SETTINGS = RedisSettings.from_dsn(get_settings().redis_url)


class CriticalWorker:
    queue_name = queue_key(QueueName.CRITICAL)
    redis_settings = REDIS_SETTINGS
    on_startup = startup
    on_shutdown = shutdown
    max_tries = MAX_TRIES
    functions: ClassVar[list[Any]] = []
    cron_jobs: ClassVar[list[Any]] = [
        cron(maintenance.relay_outbox, second=set(range(0, 60, 2))),
    ]


class DefaultWorker:
    queue_name = queue_key(QueueName.DEFAULT)
    redis_settings = REDIS_SETTINGS
    on_startup = startup
    on_shutdown = shutdown
    max_tries = MAX_TRIES
    functions: ClassVar[list[Any]] = []
    cron_jobs: ClassVar[list[Any]] = [
        cron(maintenance.purge_idempotency_keys, minute=15),
    ]
```

**Create `.importlinter`**

```ini
[importlinter]
root_package = app
include_external_packages = True

[importlinter:contract:layers]
name = api and jobs call services, services call repositories, repositories use models
type = layers
layers =
    app.api | app.jobs
    app.services
    app.repositories
    app.models

[importlinter:contract:services-framework]
name = services stay free of the web framework and of adapters
type = forbidden
source_modules =
    app.services
    app.repositories
    app.models
forbidden_modules =
    fastapi
    starlette
    app.api
    app.integrations
allow_indirect_imports = True

[importlinter:contract:limits]
name = only core.rate_limit imports limits
type = forbidden
source_modules =
    app.api
    app.services
    app.repositories
    app.models
    app.jobs
    app.integrations
    app.db
forbidden_modules =
    limits
allow_indirect_imports = True

[importlinter:contract:password-and-token-libraries]
name = only core.security imports argon2, zxcvbn, jwt
type = forbidden
source_modules =
    app.api
    app.services
    app.repositories
    app.models
    app.jobs
    app.integrations
    app.db
forbidden_modules =
    zxcvbn
    argon2
    jwt
allow_indirect_imports = True

[importlinter:contract:uuid]
name = only core.ids imports uuid_utils
type = forbidden
source_modules =
    app.api
    app.services
    app.repositories
    app.models
    app.jobs
    app.integrations
    app.db
forbidden_modules =
    uuid_utils
allow_indirect_imports = True
```

**Create `.github/workflows/ci.yml`**

```yaml
name: CI

on:
  push:
  pull_request:

jobs:
  checks:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
        with:
          python-version: "3.12"
      - run: docker compose up -d --wait
      - run: uv sync --locked
      - run: uv run ruff check .
      - run: uv run ruff format --check .
      - run: uv run mypy app tests scripts
      - run: uv run lint-imports
      - run: uv run pytest --cov --cov-fail-under=85
      - run: uv run pip-audit
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/unit/test_retry.py tests/integration/test_worker.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest
```

Expected: all pass. The full suite has 28 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/unit/test_retry.py tests/integration/test_worker.py app/jobs/retry.py app/jobs/maintenance.py app/worker.py .importlinter .github/workflows/ci.yml
git commit -m "feat(jobs): workers, retry policy, import contracts, CI"
```

## Slice 1: identity data and security

### Task 9: Identity tables and repository

All identity graph tables arrive together, because reading "who is calling" needs trainer, coach, and player rows. `share_link_id` on links is added by the ShareLinks slice, with its table.

**Files:**
- Create: `app/core/enums.py`, `app/models/identity.py`, `app/db/alembic/versions/0002_identity.py`, `app/repositories/identity_repo.py`
- Modify: `app/models/__init__.py`
- Test: `tests/integration/test_identity_schema.py`

**Step 1: Write the failing tests**

**Create `tests/integration/test_identity_schema.py`**

```python
"""Account rules the database enforces on its own."""

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.enums import Role
from app.core.ids import new_id
from app.db.unit_of_work import Database
from app.models.identity import CoachProfile, TrainerProfile, User


def user(role: Role, **kwargs: str) -> User:
    return User(id=new_id(), role=role, password_hash="x", **kwargs)


async def save(db: Database, *entities: object) -> None:
    async with db.transaction() as session:
        for entity in entities:
            session.add(entity)
            await session.flush()


async def test_an_account_needs_an_email_or_a_username(db: Database) -> None:
    with pytest.raises(IntegrityError, match="has_identifier"):
        await save(db, user(Role.PLAYER))


async def test_only_a_player_may_lack_an_email(db: Database) -> None:
    await save(db, user(Role.PLAYER, username="kid"))
    with pytest.raises(IntegrityError, match="email_unless_player"):
        await save(db, user(Role.COACH, username="coach"))


@pytest.mark.parametrize("column", ["email", "username"])
async def test_identifiers_are_unique_regardless_of_case(db: Database, column: str) -> None:
    await save(db, user(Role.PLAYER, **{column: "Sam@x.io"}))
    with pytest.raises(IntegrityError, match=column):
        await save(db, user(Role.PLAYER, **{column: "sam@X.IO"}))


async def test_a_coach_has_at_most_one_active_trainer(db: Database) -> None:
    owners = [user(Role.TRAINER, email=f"t{n}@x.io") for n in range(2)]
    coach = user(Role.COACH, email="c@x.io")
    await save(db, *owners, coach)
    await save(
        db, *(TrainerProfile(user_id=o.id, business_name="b", slug=str(o.id)) for o in owners)
    )
    await save(db, CoachProfile(user_id=coach.id, trainer_id=owners[0].id, is_active=False))
    await save(db, CoachProfile(user_id=coach.id, trainer_id=owners[0].id))
    with pytest.raises(IntegrityError, match="uq_coach_one_active_trainer"):
        await save(db, CoachProfile(user_id=coach.id, trainer_id=owners[1].id))
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/integration/test_identity_schema.py tests/integration/test_migrations.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.core.enums'`.

**Step 3: Write the implementation**

**Create `app/core/enums.py`**

```python
from enum import StrEnum


class Role(StrEnum):
    SUPER_ADMIN = "super_admin"
    TRAINER = "trainer"
    COACH = "coach"
    PLAYER = "player"


class UserStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    INACTIVE = "inactive"
    DELETED = "deleted"


class Gender(StrEnum):
    MALE = "male"
    FEMALE = "female"
    OTHER = "other"
    UNDISCLOSED = "undisclosed"


class LinkSource(StrEnum):
    SHARE_LINK = "share_link"
    EVENT_REGISTRATION = "event_registration"
    COACH_INVITE = "coach_invite"
    CAMP_CONVERSION = "camp_conversion"
    ADMIN = "admin"


class LinkStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"
```

**Create `app/models/identity.py`**

```python
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import Gender, LinkSource, LinkStatus, Role, UserStatus
from app.core.ids import new_id
from app.db.base import Base, Timestamps, pg_enum


def user_fk() -> ForeignKey:
    return ForeignKey("users.id", ondelete="RESTRICT")


def trainer_fk() -> ForeignKey:
    return ForeignKey("trainer_profiles.user_id", ondelete="RESTRICT")


class User(Timestamps, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email IS NOT NULL OR username IS NOT NULL", name="has_identifier"),
        CheckConstraint("role = 'player' OR email IS NOT NULL", name="email_unless_player"),
        Index("ix_users_role_status", "role", "status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    email: Mapped[str | None] = mapped_column(CITEXT, unique=True)
    username: Mapped[str | None] = mapped_column(CITEXT, unique=True)
    password_hash: Mapped[str]
    role: Mapped[Role] = mapped_column(pg_enum(Role, "user_role"))
    status: Mapped[UserStatus] = mapped_column(
        pg_enum(UserStatus, "user_status"), default=UserStatus.PENDING, server_default="pending"
    )
    is_email_verified: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    must_change_password: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Profile(Timestamps, Base):
    __tablename__ = "profiles"

    user_id: Mapped[UUID] = mapped_column(user_fk(), primary_key=True)
    first_name: Mapped[str]
    last_name: Mapped[str]
    phone: Mapped[str | None]
    avatar_key: Mapped[str | None]
    school: Mapped[str | None]
    timezone: Mapped[str] = mapped_column(default="UTC", server_default="UTC")


class TrainerProfile(Timestamps, Base):
    __tablename__ = "trainer_profiles"
    __table_args__ = (
        CheckConstraint("brand_primary_color ~ '^#[0-9A-Fa-f]{6}$'", name="primary_color_hex"),
        CheckConstraint("brand_secondary_color ~ '^#[0-9A-Fa-f]{6}$'", name="secondary_color_hex"),
    )

    user_id: Mapped[UUID] = mapped_column(user_fk(), primary_key=True)
    business_name: Mapped[str]
    slug: Mapped[str] = mapped_column(unique=True)
    address: Mapped[str | None]
    website: Mapped[str | None]
    description: Mapped[str | None]
    logo_key: Mapped[str | None]
    brand_primary_color: Mapped[str | None] = mapped_column(CHAR(7))
    brand_secondary_color: Mapped[str | None] = mapped_column(CHAR(7))


class CoachProfile(Timestamps, Base):
    __tablename__ = "coach_profiles"
    __table_args__ = (
        Index(
            "uq_coach_one_active_trainer",
            "user_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
        Index("ix_coach_profiles_trainer_id", "trainer_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[UUID] = mapped_column(user_fk())
    trainer_id: Mapped[UUID] = mapped_column(trainer_fk())
    bio: Mapped[str | None]
    credentials: Mapped[str | None]
    certifications: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    is_public: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlayerProfile(Timestamps, Base):
    __tablename__ = "player_profiles"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    owner_user_id: Mapped[UUID] = mapped_column(user_fk(), index=True)
    login_user_id: Mapped[UUID | None] = mapped_column(user_fk(), unique=True)
    display_name: Mapped[str]
    birth_date: Mapped[date]
    gender: Mapped[Gender] = mapped_column(pg_enum(Gender, "gender"))
    school: Mapped[str | None]
    jersey_number: Mapped[str | None]
    is_dependent: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    emergency_contact_name: Mapped[str | None]
    emergency_contact_phone: Mapped[str | None]
    token_spend_requires_approval: Mapped[bool] = mapped_column(
        default=True, server_default=text("true")
    )


class TrainerPlayerLink(Timestamps, Base):
    """The tenancy join: an active row means this player belongs to this tenant."""

    __tablename__ = "trainer_player_links"
    __table_args__ = (
        UniqueConstraint("trainer_id", "player_profile_id"),
        Index("ix_tpl_trainer_status", "trainer_id", "status"),
        Index("ix_tpl_player_profile_id", "player_profile_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    trainer_id: Mapped[UUID] = mapped_column(trainer_fk())
    player_profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("player_profiles.id", ondelete="RESTRICT")
    )
    source: Mapped[LinkSource] = mapped_column(pg_enum(LinkSource, "link_source"))
    status: Mapped[LinkStatus] = mapped_column(
        pg_enum(LinkStatus, "link_status"), default=LinkStatus.ACTIVE, server_default="active"
    )
    skill_level: Mapped[str | None]
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RefreshToken(Timestamps, Base):
    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("ix_refresh_family", "family_id", postgresql_where=text("revoked_at IS NULL")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[UUID] = mapped_column(user_fk(), index=True)
    family_id: Mapped[UUID]
    token_hash: Mapped[str] = mapped_column(unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_agent_hash: Mapped[str | None]
    ip_hash: Mapped[str | None]


class OneTimeToken(Timestamps, Base):
    """Verification, password reset, trainer setup, and email change. Used from slice 4."""

    __tablename__ = "one_time_tokens"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('email_verification', 'password_reset', 'trainer_setup', 'email_change')",
            name="kind",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[UUID] = mapped_column(user_fk(), index=True)
    kind: Mapped[str]
    token_hash: Mapped[str] = mapped_column(unique=True)
    new_email: Mapped[str | None] = mapped_column(CITEXT)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
```

**Create `app/db/alembic/versions/0002_identity.py`**

```python
"""identity tables

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

ENUMS = {
    "user_role": ("super_admin", "trainer", "coach", "player"),
    "user_status": ("pending", "active", "inactive", "deleted"),
    "gender": ("male", "female", "other", "undisclosed"),
    "link_source": (
        "share_link",
        "event_registration",
        "coach_invite",
        "camp_conversion",
        "admin",
    ),
    "link_status": ("active", "inactive"),
}


def enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(*ENUMS[name], name=name, create_type=False)


def uuid(name: str, *, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.Uuid(), nullable=nullable)


def string(name: str, *, nullable: bool = False, default: str | None = None) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.String(), nullable=nullable, server_default=default)


def citext(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, postgresql.CITEXT(), nullable=True)


def boolean(name: str, default: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.text(default))


def moment(name: str, *, nullable: bool = True) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def now_column(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def timestamps() -> list[sa.Column]:  # type: ignore[type-arg]
    return [now_column("created_at"), now_column("updated_at")]


def fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    referred = target.split(".")[0]
    return sa.ForeignKeyConstraint(
        [column], [target], name=f"fk_{table}_{column}_{referred}"[:63], ondelete="RESTRICT"
    )


def pk(table: str, column: str = "id") -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint(column, name=f"pk_{table}")


def unique(table: str, *columns: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint(*columns, name=f"uq_{table}_{'_'.join(columns)}")


def upgrade() -> None:
    bind = op.get_bind()
    for name, values in ENUMS.items():
        postgresql.ENUM(*values, name=name).create(bind)

    op.create_table(
        "users",
        uuid("id"),
        citext("email"),
        citext("username"),
        string("password_hash"),
        sa.Column("role", enum("user_role"), nullable=False),
        sa.Column("status", enum("user_status"), nullable=False, server_default="pending"),
        boolean("is_email_verified", "false"),
        boolean("must_change_password", "false"),
        moment("last_login_at"),
        moment("deleted_at"),
        *timestamps(),
        pk("users"),
        unique("users", "email"),
        unique("users", "username"),
        sa.CheckConstraint(
            "email IS NOT NULL OR username IS NOT NULL", name=op.f("ck_users_has_identifier")
        ),
        sa.CheckConstraint(
            "role = 'player' OR email IS NOT NULL", name=op.f("ck_users_email_unless_player")
        ),
    )
    op.create_index("ix_users_role_status", "users", ["role", "status"])

    op.create_table(
        "profiles",
        uuid("user_id"),
        string("first_name"),
        string("last_name"),
        string("phone", nullable=True),
        string("avatar_key", nullable=True),
        string("school", nullable=True),
        string("timezone", default="UTC"),
        *timestamps(),
        pk("profiles", "user_id"),
        fk("profiles", "user_id", "users.id"),
    )

    op.create_table(
        "trainer_profiles",
        uuid("user_id"),
        string("business_name"),
        string("slug"),
        string("address", nullable=True),
        string("website", nullable=True),
        string("description", nullable=True),
        string("logo_key", nullable=True),
        sa.Column("brand_primary_color", sa.CHAR(7), nullable=True),
        sa.Column("brand_secondary_color", sa.CHAR(7), nullable=True),
        *timestamps(),
        pk("trainer_profiles", "user_id"),
        fk("trainer_profiles", "user_id", "users.id"),
        unique("trainer_profiles", "slug"),
        sa.CheckConstraint(
            "brand_primary_color ~ '^#[0-9A-Fa-f]{6}$'",
            name=op.f("ck_trainer_profiles_primary_color_hex"),
        ),
        sa.CheckConstraint(
            "brand_secondary_color ~ '^#[0-9A-Fa-f]{6}$'",
            name=op.f("ck_trainer_profiles_secondary_color_hex"),
        ),
    )

    op.create_table(
        "coach_profiles",
        uuid("id"),
        uuid("user_id"),
        uuid("trainer_id"),
        string("bio", nullable=True),
        string("credentials", nullable=True),
        sa.Column(
            "certifications",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        boolean("is_public", "false"),
        boolean("is_active", "true"),
        now_column("joined_at"),
        *timestamps(),
        pk("coach_profiles"),
        fk("coach_profiles", "user_id", "users.id"),
        fk("coach_profiles", "trainer_id", "trainer_profiles.user_id"),
    )
    op.create_index(
        "uq_coach_one_active_trainer",
        "coach_profiles",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )
    op.create_index("ix_coach_profiles_trainer_id", "coach_profiles", ["trainer_id"])

    op.create_table(
        "player_profiles",
        uuid("id"),
        uuid("owner_user_id"),
        uuid("login_user_id", nullable=True),
        string("display_name"),
        sa.Column("birth_date", sa.Date(), nullable=False),
        sa.Column("gender", enum("gender"), nullable=False),
        string("school", nullable=True),
        string("jersey_number", nullable=True),
        boolean("is_dependent", "false"),
        string("emergency_contact_name", nullable=True),
        string("emergency_contact_phone", nullable=True),
        boolean("token_spend_requires_approval", "true"),
        *timestamps(),
        pk("player_profiles"),
        fk("player_profiles", "owner_user_id", "users.id"),
        fk("player_profiles", "login_user_id", "users.id"),
        unique("player_profiles", "login_user_id"),
    )
    op.create_index("ix_player_profiles_owner_user_id", "player_profiles", ["owner_user_id"])

    op.create_table(
        "trainer_player_links",
        uuid("id"),
        uuid("trainer_id"),
        uuid("player_profile_id"),
        sa.Column("source", enum("link_source"), nullable=False),
        sa.Column("status", enum("link_status"), nullable=False, server_default="active"),
        string("skill_level", nullable=True),
        now_column("linked_at"),
        *timestamps(),
        pk("trainer_player_links"),
        fk("trainer_player_links", "trainer_id", "trainer_profiles.user_id"),
        fk("trainer_player_links", "player_profile_id", "player_profiles.id"),
        unique("trainer_player_links", "trainer_id", "player_profile_id"),
    )
    op.create_index("ix_tpl_trainer_status", "trainer_player_links", ["trainer_id", "status"])
    op.create_index("ix_tpl_player_profile_id", "trainer_player_links", ["player_profile_id"])

    op.create_table(
        "refresh_tokens",
        uuid("id"),
        uuid("user_id"),
        uuid("family_id"),
        string("token_hash"),
        moment("expires_at", nullable=False),
        moment("consumed_at"),
        moment("revoked_at"),
        string("user_agent_hash", nullable=True),
        string("ip_hash", nullable=True),
        *timestamps(),
        pk("refresh_tokens"),
        fk("refresh_tokens", "user_id", "users.id"),
        unique("refresh_tokens", "token_hash"),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])
    op.create_index(
        "ix_refresh_family",
        "refresh_tokens",
        ["family_id"],
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    op.create_table(
        "one_time_tokens",
        uuid("id"),
        uuid("user_id"),
        string("kind"),
        string("token_hash"),
        citext("new_email"),
        moment("expires_at", nullable=False),
        moment("consumed_at"),
        *timestamps(),
        pk("one_time_tokens"),
        fk("one_time_tokens", "user_id", "users.id"),
        unique("one_time_tokens", "token_hash"),
        sa.CheckConstraint(
            "kind IN ('email_verification', 'password_reset', 'trainer_setup', 'email_change')",
            name=op.f("ck_one_time_tokens_kind"),
        ),
    )
    op.create_index("ix_one_time_tokens_user_id", "one_time_tokens", ["user_id"])


def downgrade() -> None:
    for table in (
        "one_time_tokens",
        "refresh_tokens",
        "trainer_player_links",
        "player_profiles",
        "coach_profiles",
        "trainer_profiles",
        "profiles",
        "users",
    ):
        op.drop_table(table)
    for name in ENUMS:
        postgresql.ENUM(name=name).drop(op.get_bind())
```

**Create `app/repositories/identity_repo.py`**

```python
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LinkStatus, Role, UserStatus
from app.models.identity import (
    CoachProfile,
    OneTimeToken,
    PlayerProfile,
    Profile,
    RefreshToken,
    TrainerPlayerLink,
    TrainerProfile,
    User,
)


@dataclass(frozen=True)
class Principal:
    """Who is calling, read from the database on every request."""

    user_id: UUID
    role: Role
    status: UserStatus
    must_change_password: bool
    is_child: bool
    trainer_id: UUID | None  # trainer, or coach with an active association
    player_profile_id: UUID | None  # the caller's own profile, adult or child


class IdentityRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def get_user(self, user_id: UUID) -> User | None:
        return await self._s.get(User, user_id)

    async def get_user_by_identifier(self, identifier: str) -> User | None:
        # Usernames cannot contain "@", so the two never collide.
        column = User.email if "@" in identifier else User.username
        return await self._s.scalar(select(User).where(column == identifier))

    async def get_profile(self, user_id: UUID) -> Profile | None:
        return await self._s.get(Profile, user_id)

    async def get_principal(self, user_id: UUID) -> Principal | None:
        coach_of = (
            select(CoachProfile.trainer_id)
            .where(CoachProfile.user_id == User.id, CoachProfile.is_active)
            .scalar_subquery()
        )
        own_trainer = (
            select(TrainerProfile.user_id).where(TrainerProfile.user_id == User.id)
        ).scalar_subquery()
        is_child = exists().where(PlayerProfile.login_user_id == User.id)
        own_profile = (
            select(PlayerProfile.id)
            .where(
                or_(
                    PlayerProfile.login_user_id == User.id,
                    (PlayerProfile.owner_user_id == User.id) & ~PlayerProfile.is_dependent,
                )
            )
            .limit(1)
            .scalar_subquery()
        )
        row = (
            await self._s.execute(
                select(
                    User.id,
                    User.role,
                    User.status,
                    User.must_change_password,
                    is_child.label("is_child"),
                    func.coalesce(own_trainer, coach_of).label("trainer_id"),
                    own_profile.label("player_profile_id"),
                ).where(User.id == user_id)
            )
        ).one_or_none()
        if row is None:
            return None
        return Principal(
            user_id=row.id,
            role=row.role,
            status=row.status,
            must_change_password=row.must_change_password,
            is_child=row.is_child,
            trainer_id=row.trainer_id,
            player_profile_id=row.player_profile_id,
        )

    async def linked_profile_ids(
        self, trainer_id: UUID, user_id: UUID, *, is_child: bool
    ) -> list[UUID]:
        """The caller's profiles with an active link to an active trainer."""
        mine = (
            PlayerProfile.login_user_id == user_id
            if is_child
            else PlayerProfile.owner_user_id == user_id
        )
        rows = await self._s.scalars(
            select(PlayerProfile.id)
            .join(TrainerPlayerLink, TrainerPlayerLink.player_profile_id == PlayerProfile.id)
            .join(User, User.id == TrainerPlayerLink.trainer_id)
            .where(
                TrainerPlayerLink.trainer_id == trainer_id,
                TrainerPlayerLink.status == LinkStatus.ACTIVE,
                User.status == UserStatus.ACTIVE,
                mine,
            )
            .order_by(PlayerProfile.id)
        )
        return list(rows)

    def add(self, entity: User | Profile | RefreshToken) -> None:
        self._s.add(entity)

    async def flush(self) -> None:
        await self._s.flush()

    async def lock_refresh_token(self, token_hash: str) -> RefreshToken | None:
        return await self._s.scalar(
            select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
        )

    async def get_refresh_token(self, token_hash: str) -> RefreshToken | None:
        return await self._s.scalar(
            select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        )

    async def revoke_family(self, family_id: UUID, at: datetime) -> None:
        await self._s.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=at)
        )

    async def purge_tokens(self, expired_before: datetime) -> None:
        await self._s.execute(delete(RefreshToken).where(RefreshToken.expires_at < expired_before))
        await self._s.execute(delete(OneTimeToken).where(OneTimeToken.expires_at < expired_before))
```

**Modify `app/models/__init__.py`**

```diff
--- a/app/models/__init__.py
+++ b/app/models/__init__.py
@@ -1,5 +1,5 @@
 """Importing this package registers every table on `Base.metadata`."""
 
-from app.models import system
+from app.models import identity, system
 
-__all__ = ["system"]
+__all__ = ["identity", "system"]
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/integration/test_identity_schema.py tests/integration/test_migrations.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest
```

Expected: all pass. The full suite has 33 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/integration/test_identity_schema.py app/core/enums.py app/models/identity.py app/db/alembic/versions/0002_identity.py app/repositories/identity_repo.py app/models/__init__.py
git commit -m "feat(identity): identity tables and repository"
```

### Task 10: Passwords and tokens

argon2id in a bounded pool; `zxcvbn` alone on one thread because it is not thread-safe, and it rejects input above 72 characters. Also adds the benchmark the design requires in the first slice.

**Files:**
- Create: `app/core/security.py`, `scripts/benchmark_password_hashing.py`
- Modify: `app/bootstrap.py`
- Test: `tests/unit/test_security.py`, `tests/factories.py`

**Step 1: Write the failing tests**

**Create `tests/unit/test_security.py`**

```python
from datetime import UTC, datetime

import pytest

from app.core.enums import Role
from app.core.errors import NotAuthenticatedError, UnprocessableError
from app.core.ids import new_id
from app.core.security import AccessClaims, Passwords, TokenCodec
from tests.support import PASSWORD, FakeClock

SECRET = "s" * 32


@pytest.fixture(scope="module")
def passwords() -> Passwords:
    return Passwords(workers=2)


async def test_verify_matches_only_the_right_password(passwords: Passwords) -> None:
    hashed = await passwords.hash(PASSWORD)
    assert hashed.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert await passwords.verify(hashed, PASSWORD)
    assert not await passwords.verify(hashed, "wrong-password-value")


async def test_verify_is_false_when_account_is_missing(passwords: Passwords) -> None:
    assert not await passwords.verify(None, PASSWORD)


@pytest.mark.parametrize("password", ["short", "aaaaaaaaaaaaaaaa", "password1234"])
async def test_validate_new_rejects_weak_passwords(passwords: Passwords, password: str) -> None:
    with pytest.raises(UnprocessableError) as err:
        await passwords.validate_new(password)
    assert err.value.code == "WEAK_PASSWORD"


async def test_validate_new_accepts_passwords_longer_than_72_characters(
    passwords: Passwords,
) -> None:
    await passwords.validate_new("Tr0ub4dor&3-gravel-umbrella-" * 4)


def codec(clock: FakeClock) -> TokenCodec:
    return TokenCodec(SECRET, 900, clock)


def test_access_token_round_trips_claims() -> None:
    clock = FakeClock(datetime.now(UTC))
    claims = AccessClaims(new_id(), Role.TRAINER, new_id())
    assert codec(clock).decode_access(codec(clock).issue_access(claims)) == claims


def test_access_token_expires_after_15_minutes() -> None:
    clock = FakeClock(datetime.now(UTC))
    token = codec(clock).issue_access(AccessClaims(new_id(), Role.PLAYER, None))
    clock.advance(seconds=899)
    codec(clock).decode_access(token)
    clock.advance(seconds=1)
    with pytest.raises(NotAuthenticatedError):
        codec(clock).decode_access(token)


def test_decode_rejects_a_token_signed_with_another_secret() -> None:
    clock = FakeClock(datetime.now(UTC))
    token = TokenCodec("x" * 32, 900, clock).issue_access(AccessClaims(new_id(), Role.PLAYER, None))
    with pytest.raises(NotAuthenticatedError):
        codec(clock).decode_access(token)
```

**Create `tests/factories.py`**

```python
from dataclasses import dataclass
from datetime import date
from uuid import UUID

import httpx

from app.bootstrap import Container
from app.core.enums import Gender, LinkSource, LinkStatus, Role, UserStatus
from app.core.ids import new_id
from app.models.identity import (
    CoachProfile,
    PlayerProfile,
    Profile,
    TrainerPlayerLink,
    TrainerProfile,
    User,
)
from tests.support import PASSWORD


@dataclass(frozen=True)
class Account:
    id: UUID
    email: str | None
    username: str | None


async def create_user(
    container: Container,
    role: Role,
    *,
    email: str | None = None,
    username: str | None = None,
    status: UserStatus = UserStatus.ACTIVE,
    must_change_password: bool = False,
) -> Account:
    user_id = new_id()
    if email is None and username is None:
        email = f"{user_id.hex}@example.com"
    async with container.db.transaction() as session:
        session.add(
            User(
                id=user_id,
                email=email,
                username=username,
                password_hash=await container.passwords.hash(PASSWORD),
                role=role,
                status=status,
                must_change_password=must_change_password,
            )
        )
        await session.flush()
        session.add(Profile(user_id=user_id, first_name="Test", last_name="User"))
    return Account(user_id, email, username)


async def create_trainer(container: Container, **kwargs: object) -> Account:
    trainer = await create_user(container, Role.TRAINER, **kwargs)  # type: ignore[arg-type]
    async with container.db.transaction() as session:
        session.add(
            TrainerProfile(
                user_id=trainer.id, business_name="Hoops", slug=f"hoops-{trainer.id.hex}"
            )
        )
    return trainer


async def create_coach(container: Container, trainer_id: UUID, *, active: bool = True) -> Account:
    coach = await create_user(container, Role.COACH)
    async with container.db.transaction() as session:
        session.add(CoachProfile(user_id=coach.id, trainer_id=trainer_id, is_active=active))
    return coach


async def create_player_profile(
    container: Container, owner_id: UUID, *, login_id: UUID | None = None, dependent: bool = False
) -> UUID:
    profile_id = new_id()
    async with container.db.transaction() as session:
        session.add(
            PlayerProfile(
                id=profile_id,
                owner_user_id=owner_id,
                login_user_id=login_id,
                display_name="Player",
                birth_date=date(2015 if dependent else 1990, 1, 1),
                gender=Gender.UNDISCLOSED,
                is_dependent=dependent,
            )
        )
    return profile_id


async def link(
    container: Container,
    trainer_id: UUID,
    profile_id: UUID,
    status: LinkStatus = LinkStatus.ACTIVE,
) -> None:
    async with container.db.transaction() as session:
        session.add(
            TrainerPlayerLink(
                trainer_id=trainer_id,
                player_profile_id=profile_id,
                source=LinkSource.SHARE_LINK,
                status=status,
            )
        )


async def sign_in(client: httpx.AsyncClient, account: Account) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={"identifier": account.email or account.username, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['tokens']['access_token']}"}
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/test_security.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.core.security'`.

**Step 3: Write the implementation**

**Create `app/core/security.py`**

```python
"""Passwords and tokens. The only module that imports argon2, zxcvbn, and jwt."""

import asyncio
import hashlib
import hmac
import secrets
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from zxcvbn import zxcvbn

from app.core.clock import Clock
from app.core.enums import Role
from app.core.errors import NotAuthenticatedError, UnprocessableError
from app.core.ids import new_id

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
ZXCVBN_MAX_LENGTH = 72
MIN_SCORE = 3


class Passwords:
    def __init__(self, workers: int, time_cost: int = 3) -> None:
        # Raise `time_cost` until one verification takes 100 ms on the target hardware.
        self._argon = PasswordHasher(time_cost=time_cost, memory_cost=64 * 1024, parallelism=4)
        # Bounded: each hash holds 64 MiB.
        self._hash_pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="argon2")
        # zxcvbn writes to a module-level dictionary, so it gets one thread of its own.
        self._score_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="zxcvbn")
        self._dummy_hash = self._argon.hash(secrets.token_urlsafe(32))

    async def hash(self, password: str) -> str:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._hash_pool, self._argon.hash, password)

    async def verify(self, password_hash: str | None, password: str) -> bool:
        """A missing hash still costs one verification, so unknown accounts take as long."""
        loop = asyncio.get_running_loop()
        matched = await loop.run_in_executor(
            self._hash_pool, self._matches, password_hash or self._dummy_hash, password
        )
        return matched and password_hash is not None

    async def validate_new(self, password: str, user_inputs: Sequence[str] = ()) -> None:
        if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
            raise _weak("Password must have 12 to 128 characters")
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            self._score_pool, zxcvbn, password[:ZXCVBN_MAX_LENGTH], list(user_inputs)
        )
        if result["score"] < MIN_SCORE:
            raise _weak("Password is too easy to guess")

    def close(self) -> None:
        self._hash_pool.shutdown()
        self._score_pool.shutdown()

    def _matches(self, password_hash: str, password: str) -> bool:
        try:
            return self._argon.verify(password_hash, password)
        except (VerifyMismatchError, InvalidHashError):
            return False


def _weak(message: str) -> UnprocessableError:
    return UnprocessableError("WEAK_PASSWORD", message)


@dataclass(frozen=True)
class AccessClaims:
    user_id: UUID
    role: Role
    trainer_id: UUID | None


class TokenCodec:
    def __init__(self, secret: str, access_ttl_seconds: int, clock: Clock) -> None:
        self._secret = secret
        self._ttl = timedelta(seconds=access_ttl_seconds)
        self._clock = clock
        self.access_ttl_seconds = access_ttl_seconds

    def issue_access(self, claims: AccessClaims) -> str:
        now = self._clock.now()
        payload: dict[str, object] = {
            "sub": str(claims.user_id),
            "role": claims.role.value,
            "trainer_id": str(claims.trainer_id) if claims.trainer_id else None,
            "jti": str(new_id()),
            "iat": int(now.timestamp()),
            "exp": int((now + self._ttl).timestamp()),
        }
        return jwt.encode(payload, self._secret, algorithm="HS256")

    def decode_access(self, token: str) -> AccessClaims:
        try:
            payload = jwt.decode(
                token,
                self._secret,
                algorithms=["HS256"],
                # Expiry is checked below against the injected clock.
                options={"require": ["sub", "exp"], "verify_exp": False, "verify_iat": False},
            )
            if payload["exp"] <= self._clock.now().timestamp():
                raise NotAuthenticatedError()
            trainer_id = payload.get("trainer_id")
            return AccessClaims(
                user_id=UUID(payload["sub"]),
                role=Role(payload["role"]),
                trainer_id=UUID(trainer_id) if trainer_id else None,
            )
        except (jwt.InvalidTokenError, KeyError, ValueError, TypeError) as err:
            raise NotAuthenticatedError() from err

    def new_opaque_token(self) -> str:
        return secrets.token_urlsafe(32)

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def pseudonymise(self, value: str | None) -> str | None:
        """Keyed, so stored IP and user-agent hashes cannot be reversed by guessing."""
        if value is None:
            return None
        return hmac.new(self._secret.encode(), value.encode(), hashlib.sha256).hexdigest()
```

**Create `scripts/benchmark_password_hashing.py`**

```python
"""Run on the target hardware: `uv run python -m scripts.benchmark_password_hashing`.

Architecture: hashing must take at least 100 ms and is never weakened to meet a load target (G-13).
"""

import asyncio
import os
import time

from app.core.security import Passwords

PASSWORD = "benchmark-only-password-value"  # noqa: S105
ROUNDS = 40


async def main() -> None:
    cores = os.cpu_count() or 1
    time_cost = int(os.environ.get("UMS_PASSWORD_TIME_COST", "3"))
    for workers in sorted({1, 4, cores}):
        passwords = Passwords(workers, time_cost)
        hashed = await passwords.hash(PASSWORD)
        started = time.perf_counter()
        await passwords.verify(hashed, PASSWORD)
        single = time.perf_counter() - started
        started = time.perf_counter()
        await asyncio.gather(*(passwords.verify(hashed, PASSWORD) for _ in range(ROUNDS)))
        rate = ROUNDS / (time.perf_counter() - started)
        print(
            f"time_cost={time_cost} workers={workers} cores={cores} "
            f"single={single * 1000:.0f} ms rate={rate:.1f}/s"
        )
        passwords.close()


if __name__ == "__main__":
    asyncio.run(main())
```

**Modify `app/bootstrap.py`**

```diff
--- a/app/bootstrap.py
+++ b/app/bootstrap.py
@@ -8,6 +8,7 @@
 from app.core.clock import Clock, SystemClock
 from app.core.config import Settings
 from app.core.rate_limit import RateLimiter
+from app.core.security import Passwords
 from app.db.engine import create_engine
 from app.db.unit_of_work import Database
 from app.integrations.arq_queue import ArqJobQueue
@@ -23,10 +24,12 @@
     db: Database
     redis: ArqRedis
     limiter: RateLimiter
+    passwords: Passwords
     idempotency: IdempotencyGuard
     relay: OutboxRelay
 
     async def aclose(self) -> None:
+        self.passwords.close()
         await self.redis.aclose()
         await self.engine.dispose()
 
@@ -36,6 +39,7 @@
     engine = create_engine(settings)
     db = Database(engine)
     redis: ArqRedis = ArqRedis.from_url(settings.redis_url)
+    passwords = Passwords(settings.password_hash_workers, settings.password_time_cost)
     return Container(
         settings=settings,
         clock=clock,
@@ -43,6 +47,7 @@
         db=db,
         redis=redis,
         limiter=RateLimiter(settings.redis_url),
+        passwords=passwords,
         idempotency=IdempotencyGuard(db, clock),
         relay=OutboxRelay(db, ArqJobQueue(redis), clock),
     )
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/unit/test_security.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest
```

Expected: all pass. The full suite has 42 tests at this point.

**Step 5: Benchmark**

```bash
uv run python -m scripts.benchmark_password_hashing
```

Record the output in the pull request. See "Findings" at the top: tune `UMS_PASSWORD_TIME_COST` until `single` is at least 100 ms.

**Step 6: Commit** (run `/verify` first)

```bash
git add tests/unit/test_security.py tests/factories.py app/core/security.py scripts/benchmark_password_hashing.py app/bootstrap.py
git commit -m "feat(identity): password hashing, password policy, and token codec"
```

## Slice 2: audit and feature flags

### Task 11: Audit trail

Comes before login because refresh-token reuse must write an audit row. The table is partitioned by month and rejects changes by trigger and by grant. `create_audit_partition` is `SECURITY DEFINER`, so the application can add partitions without DDL rights. The same migration creates `feature_flags`.

**Files:**
- Create: `app/models/admin.py`, `app/db/alembic/versions/0003_audit_flags.py`, `app/services/audit_service.py`, `app/services/audit_partitions.py`
- Modify: `app/models/__init__.py`, `app/bootstrap.py`, `app/jobs/maintenance.py`, `app/worker.py`
- Test: `tests/integration/test_audit.py`, `tests/unit/test_audit_rules.py`

**Step 1: Write the failing tests**

**Create `tests/integration/test_audit.py`**

```python
"""Audit trail and partitions."""

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.bootstrap import Container
from app.core.enums import Role
from app.models.admin import AuditAction, AuditLog
from tests.factories import Account, create_user
from tests.support import FakeClock


async def record(container: Container, actor: Account) -> None:
    await container.audit.record(
        action=AuditAction.USER_UPDATED,
        actor_user_id=actor.id,
        subject_type="user",
        subject_id=actor.id,
        details={"fields": ["timezone"]},
    )


async def rows(container: Container) -> int:
    async with container.db.transaction() as session:
        return await session.scalar(select(func.count()).select_from(AuditLog)) or 0


async def test_audit_row_rolls_back_with_the_change(bare_container: Container) -> None:
    actor = await create_user(bare_container, Role.SUPER_ADMIN)
    with pytest.raises(RuntimeError):
        async with bare_container.db.transaction():
            await record(bare_container, actor)
            raise RuntimeError("change failed")
    assert await rows(bare_container) == 0
    await record(bare_container, actor)
    assert await rows(bare_container) == 1


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_log SET request_id = 'x'", "DELETE FROM audit_log", "TRUNCATE audit_log"],
)
async def test_application_role_cannot_change_audit_rows(
    bare_container: Container, statement: str
) -> None:
    await record(bare_container, await create_user(bare_container, Role.SUPER_ADMIN))
    with pytest.raises(DBAPIError, match="permission denied"):
        async with bare_container.db.transaction() as session:
            await session.execute(text(statement))


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_log SET request_id = 'x'", "DELETE FROM audit_log", "TRUNCATE audit_log"],
)
async def test_trigger_stops_even_the_table_owner(
    bare_container: Container, owner_engine: AsyncEngine, statement: str
) -> None:
    await record(bare_container, await create_user(bare_container, Role.SUPER_ADMIN))
    with pytest.raises(DBAPIError, match="append-only"):
        async with owner_engine.begin() as connection:
            await connection.execute(text(statement))


async def test_application_role_can_add_future_partitions(
    bare_container: Container, clock: FakeClock
) -> None:
    clock.advance(days=200)
    created = await bare_container.audit_partitions.ensure_upcoming()
    assert len(created) == 3
    assert await bare_container.audit_partitions.ensure_upcoming() == created  # repeatable
    async with bare_container.db.transaction() as session:
        for name in created:
            assert await session.scalar(select(func.to_regclass(name))) is not None
    with pytest.raises(DBAPIError, match="permission denied"):
        async with bare_container.db.transaction() as session:
            await session.execute(text(f"DELETE FROM {created[0]}"))
```

**Create `tests/unit/test_audit_rules.py`**

```python
from datetime import date

import pytest

from app.services.audit_partitions import month_after
from app.services.audit_service import assert_no_personal_data


@pytest.mark.parametrize(("months", "expected"), [(0, date(2026, 11, 1)), (2, date(2027, 1, 1))])
def test_month_after_crosses_the_year(months: int, expected: date) -> None:
    assert month_after(date(2026, 11, 30), months) == expected


@pytest.mark.parametrize(
    "details",
    [{"email": "x"}, {"changed": {"phone": "1"}}, {"note": "a@b.co"}, {"items": [{"name": "x"}]}],
)
def test_audit_details_reject_personal_data(details: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        assert_no_personal_data(details)


def test_audit_details_accept_ids_and_field_names() -> None:
    assert_no_personal_data({"fields": ["email", "phone"], "family_id": "abc"})
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/integration/test_audit.py tests/unit/test_audit_rules.py tests/integration/test_migrations.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.models.admin'` or `app.services.audit_partitions`.

**Step 3: Write the implementation**

**Create `app/models/admin.py`**

```python
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ids import new_id
from app.db.base import Base, pg_enum


class AuditAction(StrEnum):
    """Closed set from Epic-07 section 10."""

    USER_CREATED = "user.created"
    USER_UPDATED = "user.updated"
    USER_DEACTIVATED = "user.deactivated"
    USER_REACTIVATED = "user.reactivated"
    USER_ERASED = "user.erased"
    TRAINER_CREATED = "trainer.created"
    TRAINER_DEACTIVATED = "trainer.deactivated"
    TRAINER_REACTIVATED = "trainer.reactivated"
    IMPERSONATION_STARTED = "impersonation.started"
    IMPERSONATION_ENDED = "impersonation.ended"
    IMPERSONATION_REQUEST = "impersonation.request"
    FEATURE_TOGGLED = "feature.toggled"
    PRICING_UPDATED = "pricing.updated"
    CONFLICT_OVERRIDDEN = "conflict.overridden"
    EVENT_ADMIN_EDITED = "event.admin_edited"
    EVENT_ADMIN_CANCELED = "event.admin_canceled"
    REFUND_MANUAL = "refund.manual"
    TOKENS_GIFTED = "tokens.gifted"
    FLAG_APPLIED = "flag.applied"
    FLAG_RESOLVED = "flag.resolved"
    REFERRAL_RULE_UPDATED = "referral_rule.updated"
    STRIPE_DASHBOARD_ACCESSED = "stripe.dashboard_accessed"
    REFRESH_REUSE_DETECTED = "auth.refresh_reuse_detected"
    RATE_LIMITED = "auth.rate_limited"


class Feature(StrEnum):
    LPPP = "lppp"
    MARKETING = "marketing"
    CAMPS = "camps"


class AuditLog(Base):
    """Append-only. Partitioned by month; the primary key must include the partition key."""

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_time", text("occurred_at DESC")),
        Index("ix_audit_actor", "actor_user_id", text("occurred_at DESC")),
        Index("ix_audit_subject", "subject_type", "subject_id"),
        Index("ix_audit_trainer", "trainer_id", text("occurred_at DESC")),
        Index("ix_audit_details", "details", postgresql_using="gin"),
        {"postgresql_partition_by": "RANGE (occurred_at)"},
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, server_default=func.now()
    )
    action: Mapped[AuditAction] = mapped_column(pg_enum(AuditAction, "audit_action"))
    actor_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    impersonated_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    subject_type: Mapped[str]
    subject_id: Mapped[UUID | None]
    trainer_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("trainer_profiles.user_id", ondelete="RESTRICT")
    )
    details: Mapped[dict[str, object]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    request_id: Mapped[str]
    ip_hash: Mapped[str | None]


class FeatureFlag(Base):
    """A missing row means enabled, so only deviations are stored."""

    __tablename__ = "feature_flags"

    trainer_id: Mapped[UUID] = mapped_column(
        ForeignKey("trainer_profiles.user_id", ondelete="RESTRICT"), primary_key=True
    )
    feature: Mapped[Feature] = mapped_column(pg_enum(Feature, "feature"), primary_key=True)
    is_enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    updated_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
```

**Create `app/db/alembic/versions/0003_audit_flags.py`**

```python
"""audit_log (partitioned, append-only) and feature_flags

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

ACTIONS = (
    "user.created",
    "user.updated",
    "user.deactivated",
    "user.reactivated",
    "user.erased",
    "trainer.created",
    "trainer.deactivated",
    "trainer.reactivated",
    "impersonation.started",
    "impersonation.ended",
    "impersonation.request",
    "feature.toggled",
    "pricing.updated",
    "conflict.overridden",
    "event.admin_edited",
    "event.admin_canceled",
    "refund.manual",
    "tokens.gifted",
    "flag.applied",
    "flag.resolved",
    "referral_rule.updated",
    "stripe.dashboard_accessed",
    "auth.refresh_reuse_detected",
    "auth.rate_limited",
)
FEATURES = ("lppp", "marketing", "camps")

APPEND_ONLY = """
CREATE FUNCTION audit_log_is_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END $$
"""

# SECURITY DEFINER lets the application role add partitions without any DDL right of its own.
CREATE_PARTITION = """
CREATE FUNCTION create_audit_partition(month date) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    first_day timestamp := date_trunc('month', month::timestamp);
    partition text := 'audit_log_' || to_char(first_day, 'YYYY_MM');
BEGIN
    IF to_regclass('public.' || partition) IS NULL THEN
        EXECUTE format(
            'CREATE TABLE public.%I PARTITION OF public.audit_log FOR VALUES FROM (%L) TO (%L)',
            partition,
            first_day AT TIME ZONE 'UTC',
            (first_day + interval '1 month') AT TIME ZONE 'UTC'
        );
        -- Writes go through the parent, so the application needs no grant on the partition.
        EXECUTE format('REVOKE ALL ON public.%I FROM app', partition);
    END IF;
    RETURN partition;
END $$
"""


def upgrade() -> None:
    bind = op.get_bind()
    postgresql.ENUM(*ACTIONS, name="audit_action").create(bind)
    postgresql.ENUM(*FEATURES, name="feature").create(bind)

    op.create_table(
        "audit_log",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "action",
            postgresql.ENUM(*ACTIONS, name="audit_action", create_type=False),
            nullable=False,
        ),
        sa.Column("actor_user_id", sa.Uuid(), nullable=False),
        sa.Column("impersonated_user_id", sa.Uuid(), nullable=True),
        sa.Column("subject_type", sa.String(), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=True),
        sa.Column("trainer_id", sa.Uuid(), nullable=True),
        sa.Column(
            "details", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("request_id", sa.String(), nullable=False),
        sa.Column("ip_hash", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id", "occurred_at", name="pk_audit_log"),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_audit_log_actor_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["impersonated_user_id"],
            ["users.id"],
            name="fk_audit_log_impersonated_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["trainer_id"],
            ["trainer_profiles.user_id"],
            name="fk_audit_log_trainer_id_trainer_profiles",
            ondelete="RESTRICT",
        ),
        postgresql_partition_by="RANGE (occurred_at)",
    )
    op.create_index("ix_audit_time", "audit_log", [sa.text("occurred_at DESC")])
    op.create_index("ix_audit_actor", "audit_log", ["actor_user_id", sa.text("occurred_at DESC")])
    op.create_index("ix_audit_subject", "audit_log", ["subject_type", "subject_id"])
    op.create_index("ix_audit_trainer", "audit_log", ["trainer_id", sa.text("occurred_at DESC")])
    op.create_index("ix_audit_details", "audit_log", ["details"], postgresql_using="gin")

    op.execute(APPEND_ONLY)
    op.execute(
        "CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log "
        "FOR EACH ROW EXECUTE FUNCTION audit_log_is_append_only()"
    )
    op.execute(
        "CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log "
        "FOR EACH STATEMENT EXECUTE FUNCTION audit_log_is_append_only()"
    )
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM app")

    op.execute(CREATE_PARTITION)
    op.execute("REVOKE ALL ON FUNCTION create_audit_partition(date) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION create_audit_partition(date) TO app")
    for offset in range(3):
        op.execute(
            "SELECT create_audit_partition("
            f"(date_trunc('month', now()) + interval '{offset} month')::date)"
        )

    op.create_table(
        "feature_flags",
        sa.Column("trainer_id", sa.Uuid(), nullable=False),
        sa.Column(
            "feature",
            postgresql.ENUM(*FEATURES, name="feature", create_type=False),
            nullable=False,
        ),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("updated_by_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("trainer_id", "feature", name="pk_feature_flags"),
        sa.ForeignKeyConstraint(
            ["trainer_id"],
            ["trainer_profiles.user_id"],
            name="fk_feature_flags_trainer_id_trainer_profiles",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_feature_flags_updated_by_user_id_users",
            ondelete="RESTRICT",
        ),
    )


def downgrade() -> None:
    op.drop_table("feature_flags")
    op.drop_table("audit_log")
    op.execute("DROP FUNCTION create_audit_partition(date)")
    op.execute("DROP FUNCTION audit_log_is_append_only()")
    postgresql.ENUM(name="feature").drop(op.get_bind())
    postgresql.ENUM(name="audit_action").drop(op.get_bind())
```

**Create `app/services/audit_service.py`**

```python
from collections.abc import Mapping
from uuid import UUID

from app.core.request_context import request_id_var
from app.db.unit_of_work import Database
from app.models.admin import AuditAction, AuditLog

BANNED_DETAIL_KEYS = frozenset(
    {
        "address",
        "birth_date",
        "email",
        "first_name",
        "last_name",
        "name",
        "password",
        "phone",
        "token",
        "username",
    }
)


def assert_no_personal_data(value: object) -> None:
    """Details carry ids and field names only."""
    if isinstance(value, Mapping):
        banned = BANNED_DETAIL_KEYS.intersection(str(key).lower() for key in value)
        if banned:
            raise ValueError(f"Personal data keys in audit details: {sorted(banned)}")
        for item in value.values():
            assert_no_personal_data(item)
    elif isinstance(value, list | tuple):
        for item in value:
            assert_no_personal_data(item)
    elif isinstance(value, str) and "@" in value:
        raise ValueError("Audit details must not contain email addresses")


class AuditService:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def record(
        self,
        *,
        action: AuditAction,
        actor_user_id: UUID,
        subject_type: str,
        subject_id: UUID | None,
        trainer_id: UUID | None = None,
        details: Mapping[str, object] | None = None,
        request_id: str | None = None,
        impersonated_user_id: UUID | None = None,
        ip_hash: str | None = None,
    ) -> None:
        """Joins the caller's transaction, so the row commits or rolls back with the change."""
        payload = dict(details or {})
        assert_no_personal_data(payload)
        async with self._db.transaction() as session:
            session.add(
                AuditLog(
                    action=action,
                    actor_user_id=actor_user_id,
                    impersonated_user_id=impersonated_user_id,
                    subject_type=subject_type,
                    subject_id=subject_id,
                    trainer_id=trainer_id,
                    details=payload,
                    request_id=request_id or request_id_var.get(),
                    ip_hash=ip_hash,
                )
            )
            await session.flush()
```

**Create `app/services/audit_partitions.py`**

```python
from datetime import date

from sqlalchemy import func, select

from app.core.clock import Clock
from app.db.unit_of_work import Database


def month_after(day: date, months: int) -> date:
    total = day.year * 12 + day.month - 1 + months
    return date(total // 12, total % 12 + 1, 1)


class AuditPartitions:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db, self._clock = db, clock

    async def ensure_upcoming(self, months_ahead: int = 2) -> list[str]:
        """Current month plus `months_ahead`. Inserts fail once partitions run out."""
        today = self._clock.now().date()
        async with self._db.transaction() as session:
            return [
                str(
                    await session.scalar(
                        select(func.create_audit_partition(month_after(today, offset)))
                    )
                )
                for offset in range(months_ahead + 1)
            ]
```

**Modify `app/models/__init__.py`**

```diff
--- a/app/models/__init__.py
+++ b/app/models/__init__.py
@@ -1,5 +1,5 @@
 """Importing this package registers every table on `Base.metadata`."""
 
-from app.models import identity, system
+from app.models import admin, identity, system
 
-__all__ = ["identity", "system"]
+__all__ = ["admin", "identity", "system"]
```

**Modify `app/bootstrap.py`**

```diff
--- a/app/bootstrap.py
+++ b/app/bootstrap.py
@@ -12,6 +12,8 @@
 from app.db.engine import create_engine
 from app.db.unit_of_work import Database
 from app.integrations.arq_queue import ArqJobQueue
+from app.services.audit_partitions import AuditPartitions
+from app.services.audit_service import AuditService
 from app.services.idempotency import IdempotencyGuard
 from app.services.outbox_relay import OutboxRelay
 
@@ -25,8 +27,10 @@
     redis: ArqRedis
     limiter: RateLimiter
     passwords: Passwords
+    audit: AuditService
     idempotency: IdempotencyGuard
     relay: OutboxRelay
+    audit_partitions: AuditPartitions
 
     async def aclose(self) -> None:
         self.passwords.close()
@@ -40,6 +44,7 @@
     db = Database(engine)
     redis: ArqRedis = ArqRedis.from_url(settings.redis_url)
     passwords = Passwords(settings.password_hash_workers, settings.password_time_cost)
+    audit = AuditService(db)
     return Container(
         settings=settings,
         clock=clock,
@@ -48,6 +53,8 @@
         redis=redis,
         limiter=RateLimiter(settings.redis_url),
         passwords=passwords,
+        audit=audit,
         idempotency=IdempotencyGuard(db, clock),
         relay=OutboxRelay(db, ArqJobQueue(redis), clock),
+        audit_partitions=AuditPartitions(db, clock),
     )
```

**Modify `app/jobs/maintenance.py`**

```diff
--- a/app/jobs/maintenance.py
+++ b/app/jobs/maintenance.py
@@ -9,5 +9,10 @@
 
 
 @resilient
+async def create_audit_partitions(ctx: dict[str, Any]) -> None:
+    await ctx["container"].audit_partitions.ensure_upcoming()
+
+
+@resilient
 async def purge_idempotency_keys(ctx: dict[str, Any]) -> None:
     await ctx["container"].idempotency.purge_expired()
```

**Modify `app/worker.py`**

```diff
--- a/app/worker.py
+++ b/app/worker.py
@@ -49,5 +49,7 @@
     max_tries = MAX_TRIES
     functions: ClassVar[list[Any]] = []
     cron_jobs: ClassVar[list[Any]] = [
+        # Daily and at start-up rather than monthly: idempotent, and a missed run cannot hurt.
+        cron(maintenance.create_audit_partitions, hour=1, minute=0, run_at_startup=True),
         cron(maintenance.purge_idempotency_keys, minute=15),
     ]
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/integration/test_audit.py tests/unit/test_audit_rules.py tests/integration/test_migrations.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest
```

Expected: all pass. The full suite has 57 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/integration/test_audit.py tests/unit/test_audit_rules.py app/models/admin.py app/db/alembic/versions/0003_audit_flags.py app/services/audit_service.py app/services/audit_partitions.py app/models/__init__.py app/bootstrap.py app/jobs/maintenance.py app/worker.py
git commit -m "feat(admin): append-only audit log with monthly partitions"
```

### Task 12: Feature flag service

A missing row means enabled. Reads are cached for 60 s; a cache failure falls back to PostgreSQL.

**Files:**
- Create: `app/services/feature_flag_service.py`
- Modify: `app/bootstrap.py`
- Test: `tests/integration/test_feature_flags.py`

**Step 1: Write the failing tests**

**Create `tests/integration/test_feature_flags.py`**

```python
from app.bootstrap import Container
from app.models.admin import Feature, FeatureFlag
from tests.factories import create_trainer


async def test_missing_flag_means_enabled_and_reads_are_cached(bare_container: Container) -> None:
    flags = bare_container.feature_flags
    trainer = await create_trainer(bare_container)
    assert await flags.enabled_map(trainer.id) == dict.fromkeys(Feature, True)
    async with bare_container.db.transaction() as session:
        session.add(
            FeatureFlag(
                trainer_id=trainer.id,
                feature=Feature.CAMPS,
                is_enabled=False,
                updated_by_user_id=trainer.id,
            )
        )
    assert await flags.is_enabled(Feature.CAMPS, trainer.id)  # cached for 60 s
    assert await bare_container.redis.ttl(f"flags:{trainer.id}") <= 60
    await bare_container.redis.delete(f"flags:{trainer.id}")
    assert not await flags.is_enabled(Feature.CAMPS, trainer.id)
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/integration/test_feature_flags.py`
Expected: FAIL, `AttributeError: 'Container' object has no attribute 'feature_flags'`.

**Step 3: Write the implementation**

**Create `app/services/feature_flag_service.py`**

```python
import json
from uuid import UUID

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select

from app.db.unit_of_work import Database
from app.models.admin import Feature, FeatureFlag

CACHE_TTL_SECONDS = 60
log = structlog.get_logger()


class FeatureFlagService:
    def __init__(self, db: Database, redis: "Redis") -> None:
        self._db, self._redis = db, redis

    async def is_enabled(self, feature: Feature, trainer_id: UUID) -> bool:
        return (await self.enabled_map(trainer_id))[feature]

    async def enabled_map(self, trainer_id: UUID) -> dict[Feature, bool]:
        key = f"flags:{trainer_id}"
        try:
            cached = await self._redis.get(key)
        except RedisError:
            log.warning("feature_flag_cache_unavailable")
            return await self._load(trainer_id)
        if cached is not None:
            return {Feature(name): value for name, value in json.loads(cached).items()}
        flags = await self._load(trainer_id)
        try:
            await self._redis.set(key, json.dumps(flags), ex=CACHE_TTL_SECONDS)
        except RedisError:
            log.warning("feature_flag_cache_unavailable")
        return flags

    async def _load(self, trainer_id: UUID) -> dict[Feature, bool]:
        async with self._db.transaction() as session:
            rows = await session.scalars(
                select(FeatureFlag).where(FeatureFlag.trainer_id == trainer_id)
            )
            stored = {row.feature: row.is_enabled for row in rows}
        return {feature: stored.get(feature, True) for feature in Feature}
```

**Modify `app/bootstrap.py`**

```diff
--- a/app/bootstrap.py
+++ b/app/bootstrap.py
@@ -14,6 +14,7 @@
 from app.integrations.arq_queue import ArqJobQueue
 from app.services.audit_partitions import AuditPartitions
 from app.services.audit_service import AuditService
+from app.services.feature_flag_service import FeatureFlagService
 from app.services.idempotency import IdempotencyGuard
 from app.services.outbox_relay import OutboxRelay
 
@@ -28,6 +29,7 @@
     limiter: RateLimiter
     passwords: Passwords
     audit: AuditService
+    feature_flags: FeatureFlagService
     idempotency: IdempotencyGuard
     relay: OutboxRelay
     audit_partitions: AuditPartitions
@@ -54,6 +56,7 @@
         limiter=RateLimiter(settings.redis_url),
         passwords=passwords,
         audit=audit,
+        feature_flags=FeatureFlagService(db, redis),
         idempotency=IdempotencyGuard(db, clock),
         relay=OutboxRelay(db, ArqJobQueue(redis), clock),
         audit_partitions=AuditPartitions(db, clock),
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/integration/test_feature_flags.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest
```

Expected: all pass. The full suite has 58 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/integration/test_feature_flags.py app/services/feature_flag_service.py app/bootstrap.py
git commit -m "feat(admin): feature flag service"
```

## Slice 1 (continued): sessions and endpoints

### Task 13: Auth service

Login, refresh rotation with reuse detection, logout. Two details matter: password verification happens outside any transaction, and the reuse error is raised after the commit so the revocation is not rolled back.

**Files:**
- Create: `app/services/auth_service.py`
- Modify: `app/bootstrap.py`, `app/jobs/maintenance.py`, `app/worker.py`
- Test: `tests/integration/test_auth_service.py`

**Step 1: Write the failing tests**

**Create `tests/integration/test_auth_service.py`**

```python
"""Sessions at the service level; the HTTP behaviour is covered in tests/e2e."""

import pytest
from sqlalchemy import func, select

from app.bootstrap import Container
from app.core.enums import Role, UserStatus
from app.core.errors import NotAuthenticatedError
from app.jobs import maintenance
from app.models.identity import RefreshToken
from app.services.auth_service import ClientInfo
from tests.factories import Account, create_user
from tests.support import PASSWORD, FakeClock

CLIENT = ClientInfo(ip="203.0.113.7", user_agent="pytest")


async def login(container: Container, account: Account, password: str = PASSWORD) -> str:
    result = await container.auth.login(account.email or "", password, CLIENT)
    return result.tokens.refresh_token


async def test_login_issues_tokens_that_authenticate(bare_container: Container) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    result = await bare_container.auth.login(account.email or "", PASSWORD, CLIENT)
    principal = await bare_container.auth.authenticate(result.tokens.access_token)
    assert principal.user_id == account.id


async def test_refresh_tokens_and_client_details_are_stored_hashed(
    bare_container: Container,
) -> None:
    token = await login(bare_container, await create_user(bare_container, Role.PLAYER))
    async with bare_container.db.transaction() as session:
        row = (await session.scalars(select(RefreshToken))).one()
    assert token not in row.token_hash
    assert row.ip_hash is not None and "203.0.113.7" not in row.ip_hash


@pytest.mark.parametrize("status", [UserStatus.PENDING, UserStatus.INACTIVE])
async def test_login_is_refused_unless_active(
    bare_container: Container, status: UserStatus
) -> None:
    account = await create_user(bare_container, Role.PLAYER, status=status)
    with pytest.raises(NotAuthenticatedError) as err:
        await login(bare_container, account)
    assert err.value.code == "INVALID_CREDENTIALS"


async def test_reuse_revocation_survives_the_raised_error(bare_container: Container) -> None:
    first = await login(bare_container, await create_user(bare_container, Role.PLAYER))
    second = (await bare_container.auth.refresh(first, CLIENT)).refresh_token
    with pytest.raises(NotAuthenticatedError) as err:
        await bare_container.auth.refresh(first, CLIENT)
    assert err.value.code == "REFRESH_REUSE_DETECTED"
    with pytest.raises(NotAuthenticatedError):
        await bare_container.auth.refresh(second, CLIENT)


async def test_purge_removes_tokens_a_week_after_expiry(
    bare_container: Container, clock: FakeClock
) -> None:
    await login(bare_container, await create_user(bare_container, Role.PLAYER))
    clock.advance(days=38)
    await maintenance.purge_expired_tokens({"container": bare_container})
    async with bare_container.db.transaction() as session:
        assert await session.scalar(select(func.count()).select_from(RefreshToken)) == 0
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/integration/test_auth_service.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.services.auth_service'`.

**Step 3: Write the implementation**

**Create `app/services/auth_service.py`**

```python
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from app.core.clock import Clock
from app.core.enums import UserStatus
from app.core.errors import NotAuthenticatedError
from app.core.ids import new_id
from app.core.security import AccessClaims, Passwords, TokenCodec
from app.db.unit_of_work import Database
from app.models.admin import AuditAction
from app.models.identity import RefreshToken
from app.repositories.identity_repo import IdentityRepository, Principal
from app.services.audit_service import AuditService


@dataclass(frozen=True)
class ClientInfo:
    ip: str | None = None
    user_agent: str | None = None


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    refresh_token: str
    expires_in: int


@dataclass(frozen=True)
class LoginResult:
    user_id: UUID
    tokens: IssuedTokens


def _invalid_credentials() -> NotAuthenticatedError:
    return NotAuthenticatedError("INVALID_CREDENTIALS", "Invalid credentials")


def _invalid_refresh() -> NotAuthenticatedError:
    return NotAuthenticatedError("INVALID_REFRESH_TOKEN", "Invalid refresh token")


class AuthService:
    def __init__(
        self,
        db: Database,
        passwords: Passwords,
        tokens: TokenCodec,
        audit: AuditService,
        clock: Clock,
        refresh_ttl_days: int,
    ) -> None:
        self._db = db
        self._passwords = passwords
        self._tokens = tokens
        self._audit = audit
        self._clock = clock
        self._refresh_ttl = timedelta(days=refresh_ttl_days)

    async def login(self, identifier: str, password: str, client: ClientInfo) -> LoginResult:
        async with self._db.transaction() as session:
            user = await IdentityRepository(session).get_user_by_identifier(identifier)
        # Outside the transaction: hashing must not hold a database connection.
        matched = await self._passwords.verify(user.password_hash if user else None, password)
        if user is None or not matched:
            raise _invalid_credentials()

        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            principal = await repo.get_principal(user.id)
            current = await repo.get_user(user.id)
            if principal is None or current is None or principal.status is not UserStatus.ACTIVE:
                raise _invalid_credentials()
            current.last_login_at = self._clock.now()
            tokens = self._issue(repo, principal, new_id(), client)
        return LoginResult(user.id, tokens)

    async def refresh(self, refresh_token: str, client: ClientInfo) -> IssuedTokens:
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            row = await repo.lock_refresh_token(self._tokens.hash_token(refresh_token))
            if row is None:
                raise _invalid_refresh()
            now = self._clock.now()
            if row.consumed_at is None:
                principal = await repo.get_principal(row.user_id)
                if (
                    row.revoked_at is not None
                    or row.expires_at <= now
                    or principal is None
                    or principal.status is not UserStatus.ACTIVE
                ):
                    raise _invalid_refresh()
                row.consumed_at = now
                return self._issue(repo, principal, row.family_id, client)
            await repo.revoke_family(row.family_id, now)
            await self._audit.record(
                action=AuditAction.REFRESH_REUSE_DETECTED,
                actor_user_id=row.user_id,
                subject_type="user",
                subject_id=row.user_id,
                details={"family_id": str(row.family_id)},
                ip_hash=self._tokens.pseudonymise(client.ip),
            )
        # Raised after the commit: raising inside would roll the revocation back.
        raise NotAuthenticatedError("REFRESH_REUSE_DETECTED", "Refresh token was already used")

    async def logout(self, user_id: UUID, refresh_token: str) -> None:
        """Unknown tokens and other users' tokens change nothing."""
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            row = await repo.get_refresh_token(self._tokens.hash_token(refresh_token))
            if row is not None and row.user_id == user_id:
                await repo.revoke_family(row.family_id, self._clock.now())

    async def authenticate(self, access_token: str) -> Principal:
        claims = self._tokens.decode_access(access_token)
        async with self._db.transaction() as session:
            principal = await IdentityRepository(session).get_principal(claims.user_id)
        if principal is None or principal.status is not UserStatus.ACTIVE:
            raise NotAuthenticatedError()
        return principal

    async def purge_expired_tokens(self) -> None:
        async with self._db.transaction() as session:
            await IdentityRepository(session).purge_tokens(self._clock.now() - timedelta(days=7))

    def _issue(
        self,
        repo: IdentityRepository,
        principal: Principal,
        family_id: UUID,
        client: ClientInfo,
    ) -> IssuedTokens:
        refresh_token = self._tokens.new_opaque_token()
        repo.add(
            RefreshToken(
                user_id=principal.user_id,
                family_id=family_id,
                token_hash=self._tokens.hash_token(refresh_token),
                expires_at=self._clock.now() + self._refresh_ttl,
                ip_hash=self._tokens.pseudonymise(client.ip),
                user_agent_hash=self._tokens.pseudonymise(client.user_agent),
            )
        )
        access = self._tokens.issue_access(
            AccessClaims(principal.user_id, principal.role, principal.trainer_id)
        )
        return IssuedTokens(access, refresh_token, self._tokens.access_ttl_seconds)
```

**Modify `app/bootstrap.py`**

```diff
--- a/app/bootstrap.py
+++ b/app/bootstrap.py
@@ -8,12 +8,13 @@
 from app.core.clock import Clock, SystemClock
 from app.core.config import Settings
 from app.core.rate_limit import RateLimiter
-from app.core.security import Passwords
+from app.core.security import Passwords, TokenCodec
 from app.db.engine import create_engine
 from app.db.unit_of_work import Database
 from app.integrations.arq_queue import ArqJobQueue
 from app.services.audit_partitions import AuditPartitions
 from app.services.audit_service import AuditService
+from app.services.auth_service import AuthService
 from app.services.feature_flag_service import FeatureFlagService
 from app.services.idempotency import IdempotencyGuard
 from app.services.outbox_relay import OutboxRelay
@@ -29,6 +30,7 @@
     limiter: RateLimiter
     passwords: Passwords
     audit: AuditService
+    auth: AuthService
     feature_flags: FeatureFlagService
     idempotency: IdempotencyGuard
     relay: OutboxRelay
@@ -46,6 +48,9 @@
     db = Database(engine)
     redis: ArqRedis = ArqRedis.from_url(settings.redis_url)
     passwords = Passwords(settings.password_hash_workers, settings.password_time_cost)
+    tokens = TokenCodec(
+        settings.jwt_secret.get_secret_value(), settings.access_token_ttl_seconds, clock
+    )
     audit = AuditService(db)
     return Container(
         settings=settings,
@@ -56,6 +61,7 @@
         limiter=RateLimiter(settings.redis_url),
         passwords=passwords,
         audit=audit,
+        auth=AuthService(db, passwords, tokens, audit, clock, settings.refresh_token_ttl_days),
         feature_flags=FeatureFlagService(db, redis),
         idempotency=IdempotencyGuard(db, clock),
         relay=OutboxRelay(db, ArqJobQueue(redis), clock),
```

**Modify `app/jobs/maintenance.py`**

```diff
--- a/app/jobs/maintenance.py
+++ b/app/jobs/maintenance.py
@@ -16,3 +16,8 @@
 @resilient
 async def purge_idempotency_keys(ctx: dict[str, Any]) -> None:
     await ctx["container"].idempotency.purge_expired()
+
+
+@resilient
+async def purge_expired_tokens(ctx: dict[str, Any]) -> None:
+    await ctx["container"].auth.purge_expired_tokens()
```

**Modify `app/worker.py`**

```diff
--- a/app/worker.py
+++ b/app/worker.py
@@ -52,4 +52,5 @@
         # Daily and at start-up rather than monthly: idempotent, and a missed run cannot hurt.
         cron(maintenance.create_audit_partitions, hour=1, minute=0, run_at_startup=True),
         cron(maintenance.purge_idempotency_keys, minute=15),
+        cron(maintenance.purge_expired_tokens, hour=2, minute=30),
     ]
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/integration/test_auth_service.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest
```

Expected: all pass. The full suite has 64 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/integration/test_auth_service.py app/services/auth_service.py app/bootstrap.py app/jobs/maintenance.py app/worker.py
git commit -m "feat(identity): login, refresh rotation with reuse detection, logout"
```

### Task 14: Auth and own-account endpoints

`POST /auth/login`, `/auth/refresh`, `/auth/logout`, and `GET /me`. Status is read from the database on every request. `require(...)` is the role check every later route uses.

**Files:**
- Create: `app/services/user_service.py`, `app/api/v1/identity/schemas.py`, `app/api/v1/identity/auth_routes.py`, `app/api/v1/identity/me_routes.py`
- Modify: `app/bootstrap.py`, `app/api/deps.py`, `app/main.py`
- Test: `tests/e2e/test_auth.py`, `tests/e2e/test_me.py`, `tests/unit/test_route_access.py`

**Step 1: Write the failing tests**

**Create `tests/e2e/test_auth.py`**

```python
import asyncio

import httpx
import pytest
from sqlalchemy import select

from app.bootstrap import Container
from app.core.enums import Role, UserStatus
from app.models.admin import AuditAction, AuditLog
from tests.factories import Account, create_user, sign_in
from tests.support import PASSWORD, FakeClock

LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"
LOGOUT = "/api/v1/auth/logout"


def body(identifier: str | None, password: str = PASSWORD) -> dict[str, str | None]:
    return {"identifier": identifier, "password": password}


async def login(client: httpx.AsyncClient, account: Account) -> dict[str, str]:
    response = await client.post(LOGIN, json=body(account.email or account.username))
    assert response.status_code == 200, response.text
    tokens: dict[str, str] = response.json()["tokens"]
    return tokens


def code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


async def test_login_by_email_is_case_insensitive(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER, email="Ann@Example.com")
    response = await client.post(LOGIN, json=body("ann@example.com"))
    assert response.status_code == 200
    assert response.json()["user"]["id"] == str(account.id)
    assert response.json()["tokens"]["expires_in"] == 900


async def test_login_by_username(client: httpx.AsyncClient, container: Container) -> None:
    await create_user(container, Role.PLAYER, username="sam_10")
    response = await client.post(LOGIN, json=body("sam_10"))
    assert response.status_code == 200
    assert response.json()["user"]["email"] is None


@pytest.mark.parametrize("status", [UserStatus.PENDING, UserStatus.INACTIVE, UserStatus.DELETED])
async def test_every_login_failure_looks_the_same(
    client: httpx.AsyncClient, container: Container, status: UserStatus
) -> None:
    active = await create_user(container, Role.PLAYER)
    other = await create_user(container, Role.PLAYER, status=status)
    responses = [
        await client.post(LOGIN, json=body(active.email, "wrong-password-value")),
        await client.post(LOGIN, json=body("nobody@example.com")),
        await client.post(LOGIN, json=body(other.email)),
    ]
    assert [r.status_code for r in responses] == [401, 401, 401]
    assert len({r.text for r in responses}) == 1
    assert code(responses[0]) == "INVALID_CREDENTIALS"


async def test_validation_error_never_echoes_the_password(client: httpx.AsyncClient) -> None:
    response = await client.post(
        LOGIN, json={"identifier": "a@b.co", "password": "x" * 200, "extra": "secret-value"}
    )
    assert response.status_code == 422
    assert "secret-value" not in response.text
    assert "x" * 20 not in response.text


async def test_refresh_rotates_the_token(client: httpx.AsyncClient, container: Container) -> None:
    tokens = await login(client, await create_user(container, Role.PLAYER))
    response = await client.post(REFRESH, json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == 200
    assert response.json()["refresh_token"] != tokens["refresh_token"]


async def test_reusing_a_refresh_token_revokes_the_family_and_is_audited(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER)
    old = (await login(client, account))["refresh_token"]
    new = (await client.post(REFRESH, json={"refresh_token": old})).json()["refresh_token"]

    reused = await client.post(REFRESH, json={"refresh_token": old})
    assert (reused.status_code, code(reused)) == (401, "REFRESH_REUSE_DETECTED")
    successor = await client.post(REFRESH, json={"refresh_token": new})
    assert (successor.status_code, code(successor)) == (401, "INVALID_REFRESH_TOKEN")

    async with container.db.transaction() as session:
        rows = list(await session.scalars(select(AuditLog)))
    assert [r.action for r in rows] == [AuditAction.REFRESH_REUSE_DETECTED]
    assert rows[0].actor_user_id == account.id


async def test_parallel_refreshes_cannot_both_succeed(
    client: httpx.AsyncClient, container: Container
) -> None:
    token = (await login(client, await create_user(container, Role.PLAYER)))["refresh_token"]
    responses = await asyncio.gather(
        *(client.post(REFRESH, json={"refresh_token": token}) for _ in range(2))
    )
    assert sorted(r.status_code for r in responses) == [200, 401]


async def test_refresh_expires_after_30_days(
    client: httpx.AsyncClient, container: Container, clock: FakeClock
) -> None:
    token = (await login(client, await create_user(container, Role.PLAYER)))["refresh_token"]
    clock.advance(days=30)
    response = await client.post(REFRESH, json={"refresh_token": token})
    assert code(response) == "INVALID_REFRESH_TOKEN"


async def test_logout_revokes_only_the_callers_own_family(
    client: httpx.AsyncClient, container: Container
) -> None:
    owner = await create_user(container, Role.PLAYER)
    stranger = await create_user(container, Role.PLAYER)
    token = {"refresh_token": (await login(client, owner))["refresh_token"]}

    response = await client.post(LOGOUT, json=token, headers=await sign_in(client, stranger))
    assert response.status_code == 204
    second = (await client.post(REFRESH, json=token)).json()
    token = {"refresh_token": second["refresh_token"]}

    headers = {"Authorization": f"Bearer {second['access_token']}"}
    assert (await client.post(LOGOUT, json=token, headers=headers)).status_code == 204
    assert code(await client.post(REFRESH, json=token)) == "INVALID_REFRESH_TOKEN"


async def test_login_limit_per_identifier(client: httpx.AsyncClient) -> None:
    for _ in range(5):
        response = await client.post(LOGIN, json=body("who@example.com"))
        assert response.status_code == 401
    response = await client.post(LOGIN, json=body("WHO@example.com"))
    assert (response.status_code, code(response)) == (429, "RATE_LIMITED")
    assert int(response.headers["Retry-After"]) >= 1


async def test_login_limit_per_ip(client: httpx.AsyncClient) -> None:
    statuses = [
        (await client.post(LOGIN, json=body(f"u{n}@example.com"))).status_code for n in range(11)
    ]
    assert statuses == [401] * 10 + [429]
```

**Create `tests/e2e/test_me.py`**

```python
import httpx

from app.bootstrap import Container
from app.core.enums import Role, UserStatus
from app.models.identity import User
from tests.factories import (
    create_coach,
    create_player_profile,
    create_trainer,
    create_user,
    sign_in,
)

ME = "/api/v1/me"


async def test_me_requires_a_token(client: httpx.AsyncClient) -> None:
    for headers in ({}, {"Authorization": "Bearer nonsense"}):
        response = await client.get(ME, headers=headers)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"


async def test_me_reports_trainer_id_for_trainer_and_active_coach(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    coach = await create_coach(container, trainer.id)
    for account in (trainer, coach):
        response = await client.get(ME, headers=await sign_in(client, account))
        assert response.json()["trainer_id"] == str(trainer.id)


async def test_me_marks_a_child_account(client: httpx.AsyncClient, container: Container) -> None:
    parent = await create_user(container, Role.PLAYER)
    child = await create_user(container, Role.PLAYER, username="kid_1")
    profile = await create_player_profile(container, parent.id, login_id=child.id, dependent=True)
    me = (await client.get(ME, headers=await sign_in(client, child))).json()
    assert (me["is_child"], me["player_profile_id"]) == (True, str(profile))
    me = (await client.get(ME, headers=await sign_in(client, parent))).json()
    assert (me["is_child"], me["player_profile_id"]) == (False, None)


async def test_deactivation_takes_effect_on_the_next_request(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER)
    headers = await sign_in(client, account)
    async with container.db.transaction() as session:
        user = await session.get_one(User, account.id)
        user.status = UserStatus.INACTIVE
    assert (await client.get(ME, headers=headers)).status_code == 401


async def test_me_is_allowed_while_a_password_change_is_pending(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER, must_change_password=True)
    response = await client.get(ME, headers=await sign_in(client, account))
    assert response.json()["must_change_password"] is True
```

**Modify `tests/unit/test_route_access.py`**

```diff
--- a/tests/unit/test_route_access.py
+++ b/tests/unit/test_route_access.py
@@ -5,7 +5,7 @@
 from fastapi.dependencies.models import Dependant
 from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
 
-from app.api.deps import AccessRule
+from app.api.deps import AccessRule, Caller
 from app.main import api_router
 
 
@@ -34,9 +34,15 @@
 
 def test_every_route_is_enumerated() -> None:
     paths = {route.path for route in routes()}
-    assert {"/api/v1/health"} <= paths
+    assert {"/api/v1/health", "/api/v1/auth/login", "/api/v1/me"} <= paths
 
 
 def test_every_route_declares_exactly_one_access_rule() -> None:
     wrong = [route.path for route in routes() if len(rules(route)) != 1]
     assert wrong == []
+
+
+def test_admin_routes_are_super_admin_only_and_nothing_else_is() -> None:
+    for route in routes():
+        only_admin = rules(route)[0].callers == {Caller.SUPER_ADMIN}
+        assert only_admin == str(route.path).startswith("/api/v1/admin"), route.path
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/e2e tests/unit/test_route_access.py`
Expected: FAIL, `ImportError: cannot import name 'Caller' from 'app.api.deps'`, and the auth tests fail with `404`.

**Step 3: Write the implementation**

**Create `app/services/user_service.py`**

```python
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.core.enums import Role, UserStatus
from app.core.errors import ConflictError, NotFoundError
from app.core.ids import new_id
from app.core.security import Passwords
from app.db.unit_of_work import Database
from app.models.admin import AuditAction
from app.models.identity import Profile, User
from app.repositories.identity_repo import IdentityRepository
from app.services.audit_service import AuditService


@dataclass(frozen=True)
class ProfileView:
    first_name: str
    last_name: str
    phone: str | None
    school: str | None
    timezone: str
    avatar_url: str | None


@dataclass(frozen=True)
class MeView:
    id: UUID
    role: Role
    status: UserStatus
    email: str | None
    username: str | None
    is_email_verified: bool
    must_change_password: bool
    is_child: bool
    trainer_id: UUID | None
    player_profile_id: UUID | None
    impersonated_by: UUID | None
    profile: ProfileView


class UserService:
    def __init__(self, db: Database, passwords: Passwords, audit: AuditService) -> None:
        self._db, self._passwords, self._audit = db, passwords, audit

    async def get_me(self, user_id: UUID) -> MeView:
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            principal = await repo.get_principal(user_id)
            user = await repo.get_user(user_id)
            profile = await repo.get_profile(user_id)
        if principal is None or user is None or profile is None:
            raise NotFoundError()
        return MeView(
            id=user.id,
            role=user.role,
            status=user.status,
            email=user.email,
            username=user.username,
            is_email_verified=user.is_email_verified,
            must_change_password=user.must_change_password,
            is_child=principal.is_child,
            trainer_id=principal.trainer_id,
            player_profile_id=principal.player_profile_id,
            impersonated_by=None,  # set by the impersonation slice
            profile=ProfileView(
                first_name=profile.first_name,
                last_name=profile.last_name,
                phone=profile.phone,
                school=profile.school,
                timezone=profile.timezone,
                avatar_url=None,  # object storage arrives with the uploads slice
            ),
        )

    async def create_super_admin(
        self, *, email: str, password: str, first_name: str, last_name: str
    ) -> UUID:
        """Reachable from the command line only, never from an endpoint."""
        await self._passwords.validate_new(password, [email, first_name, last_name])
        password_hash = await self._passwords.hash(password)
        user_id = new_id()
        try:
            async with self._db.transaction() as session:
                repo = IdentityRepository(session)
                repo.add(
                    User(
                        id=user_id,
                        email=email,
                        password_hash=password_hash,
                        role=Role.SUPER_ADMIN,
                        status=UserStatus.ACTIVE,
                        is_email_verified=True,
                    )
                )
                await repo.flush()
                repo.add(Profile(user_id=user_id, first_name=first_name, last_name=last_name))
                await self._audit.record(
                    action=AuditAction.USER_CREATED,
                    actor_user_id=user_id,
                    subject_type="user",
                    subject_id=user_id,
                    details={"role": Role.SUPER_ADMIN.value},
                    request_id="cli",
                )
        except IntegrityError as err:
            raise ConflictError("EMAIL_TAKEN", "Email is already registered") from err
        return user_id
```

**Create `app/api/v1/identity/schemas.py`**

```python
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.core.enums import Role, UserStatus


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# SecretStr is never stripped. New-password strength is checked in `core/security`.
SuppliedPassword = Annotated[SecretStr, Field(min_length=1, max_length=128)]


class LoginRequest(RequestModel):
    identifier: str = Field(min_length=3, max_length=254, description="Email or username")
    password: SuppliedPassword


class RefreshRequest(RequestModel):
    refresh_token: str = Field(min_length=20, max_length=200)


class TokenPair(ResponseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int = Field(description="Access token lifetime in seconds", examples=[900])


class ProfileOut(ResponseModel):
    first_name: str
    last_name: str
    phone: str | None
    school: str | None
    timezone: str
    avatar_url: str | None


class MeResponse(ResponseModel):
    id: UUID
    role: Role
    status: UserStatus
    # Plain str on output: re-validating a stored address could turn a read into a 500.
    email: str | None
    username: str | None
    is_email_verified: bool
    must_change_password: bool
    is_child: bool
    trainer_id: UUID | None
    player_profile_id: UUID | None
    impersonated_by: UUID | None
    profile: ProfileOut


class AuthResponse(ResponseModel):
    tokens: TokenPair
    user: MeResponse
```

**Create `app/api/v1/identity/auth_routes.py`**

```python
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import ANYONE, ClientDep, ContainerDep, public, require
from app.api.errors import error_responses
from app.api.v1.identity.schemas import (
    AuthResponse,
    LoginRequest,
    MeResponse,
    RefreshRequest,
    TokenPair,
)
from app.repositories.identity_repo import Principal

router = APIRouter(prefix="/auth", tags=["auth"])


async def limit_login(payload: LoginRequest, container: ContainerDep, client: ClientDep) -> None:
    settings = container.settings
    await container.limiter.check(
        settings.login_limit_per_ip, "login-ip", client.ip or "unknown", fail_closed=True
    )
    await container.limiter.check(
        settings.login_limit_per_identifier,
        "login-id",
        payload.identifier.lower(),
        fail_closed=True,
    )


@router.post(
    "/login",
    response_model=AuthResponse,
    summary="Sign in with email or username",
    responses=error_responses(401, 422, 429, 503),
    dependencies=[Depends(public(limited=False)), Depends(limit_login)],
)
async def login(payload: LoginRequest, container: ContainerDep, client: ClientDep) -> AuthResponse:
    result = await container.auth.login(
        payload.identifier, payload.password.get_secret_value(), client
    )
    me = await container.users.get_me(result.user_id)
    return AuthResponse(
        tokens=TokenPair.model_validate(result.tokens), user=MeResponse.model_validate(me)
    )


@router.post(
    "/refresh",
    response_model=TokenPair,
    summary="Rotate the refresh token",
    responses=error_responses(401, 422, 429),
    dependencies=[Depends(public())],
)
async def refresh(payload: RefreshRequest, container: ContainerDep, client: ClientDep) -> TokenPair:
    return TokenPair.model_validate(await container.auth.refresh(payload.refresh_token, client))


@router.post(
    "/logout",
    status_code=204,
    summary="Revoke the refresh token family",
    responses=error_responses(401, 422, 429),
)
async def logout(
    payload: RefreshRequest,
    container: ContainerDep,
    principal: Annotated[Principal, Depends(require(*ANYONE, allow_password_change=True))],
) -> None:
    await container.auth.logout(principal.user_id, payload.refresh_token)
```

**Create `app/api/v1/identity/me_routes.py`**

```python
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import ANYONE, ContainerDep, require
from app.api.errors import error_responses
from app.api.v1.identity.schemas import MeResponse
from app.repositories.identity_repo import Principal

router = APIRouter(prefix="/me", tags=["me"])


@router.get(
    "",
    response_model=MeResponse,
    summary="Own account and profile",
    responses=error_responses(401, 429),
)
async def get_me(
    container: ContainerDep,
    principal: Annotated[Principal, Depends(require(*ANYONE, allow_password_change=True))],
) -> MeResponse:
    return MeResponse.model_validate(await container.users.get_me(principal.user_id))
```

**Modify `app/bootstrap.py`**

```diff
--- a/app/bootstrap.py
+++ b/app/bootstrap.py
@@ -18,6 +18,7 @@
 from app.services.feature_flag_service import FeatureFlagService
 from app.services.idempotency import IdempotencyGuard
 from app.services.outbox_relay import OutboxRelay
+from app.services.user_service import UserService
 
 
 @dataclass
@@ -31,6 +32,7 @@
     passwords: Passwords
     audit: AuditService
     auth: AuthService
+    users: UserService
     feature_flags: FeatureFlagService
     idempotency: IdempotencyGuard
     relay: OutboxRelay
@@ -62,6 +64,7 @@
         passwords=passwords,
         audit=audit,
         auth=AuthService(db, passwords, tokens, audit, clock, settings.refresh_token_ttl_days),
+        users=UserService(db, passwords, audit),
         feature_flags=FeatureFlagService(db, redis),
         idempotency=IdempotencyGuard(db, clock),
         relay=OutboxRelay(db, ArqJobQueue(redis), clock),
```

**Modify `app/api/deps.py`**

```diff
--- a/app/api/deps.py
+++ b/app/api/deps.py
@@ -1,15 +1,23 @@
-"""Every route declares exactly one access rule: `public(...)` or, later, `require(...)`.
+"""Every route declares exactly one access rule: `public(...)` or `require(...)`.
 
 `tests/unit/test_route_access.py` enumerates the routes and fails on any that does not.
 """
 
 from collections.abc import Awaitable, Callable
 from dataclasses import dataclass
+from enum import StrEnum
 from typing import Annotated, cast
 
 from fastapi import Depends, Request
+from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
 
 from app.bootstrap import Container
+from app.core.enums import Role
+from app.core.errors import NotAuthenticatedError, PermissionDeniedError
+from app.repositories.identity_repo import Principal
+from app.services.auth_service import ClientInfo
+
+_bearer = HTTPBearer(auto_error=False)
 
 
 def get_container(request: Request) -> Container:
@@ -19,16 +27,70 @@
 ContainerDep = Annotated[Container, Depends(get_container)]
 
 
+def client_info(request: Request) -> ClientInfo:
+    # Behind a proxy, run uvicorn with --proxy-headers so `client` is the real caller.
+    return ClientInfo(
+        ip=request.client.host if request.client else None,
+        user_agent=request.headers.get("user-agent"),
+    )
+
+
+ClientDep = Annotated[ClientInfo, Depends(client_info)]
+
+
+class Caller(StrEnum):
+    SUPER_ADMIN = "super_admin"
+    TRAINER = "trainer"
+    COACH = "coach"
+    PLAYER = "player"  # adult, including a parent
+    CHILD = "child"
+
+
+ANYONE = tuple(Caller)
+
+
+def caller_of(principal: Principal) -> Caller:
+    if principal.role is Role.PLAYER and principal.is_child:
+        return Caller.CHILD
+    return Caller(principal.role.value)
+
+
 @dataclass(frozen=True)
 class AccessRule:
-    callers: frozenset[str]  # empty means public
+    callers: frozenset[Caller]  # empty means public
 
 
 def public(*, limited: bool = True) -> Callable[..., Awaitable[None]]:
-    async def allow(container: ContainerDep, request: Request) -> None:
+    async def allow(container: ContainerDep, client: ClientDep) -> None:
         if limited:
-            ip = request.client.host if request.client else "unknown"
-            await container.limiter.check(container.settings.default_limit, "public", ip)
+            await container.limiter.check(
+                container.settings.default_limit, "public", client.ip or "unknown"
+            )
 
     allow.__access__ = AccessRule(frozenset())  # type: ignore[attr-defined]
     return allow
+
+
+def require(
+    *callers: Caller, allow_password_change: bool = False
+) -> Callable[..., Awaitable[Principal]]:
+    """`allow_password_change` lets a caller who must still change their password through."""
+
+    async def authorize(
+        container: ContainerDep,
+        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
+    ) -> Principal:
+        if credentials is None:
+            raise NotAuthenticatedError()
+        principal = await container.auth.authenticate(credentials.credentials)
+        await container.limiter.check(
+            container.settings.default_limit, "principal", str(principal.user_id)
+        )
+        if principal.must_change_password and not allow_password_change:
+            raise PermissionDeniedError("PASSWORD_CHANGE_REQUIRED", "Change your password first")
+        if caller_of(principal) not in callers:
+            raise PermissionDeniedError()
+        return principal
+
+    authorize.__access__ = AccessRule(frozenset(callers))  # type: ignore[attr-defined]
+    return authorize
```

**Modify `app/main.py`**

```diff
--- a/app/main.py
+++ b/app/main.py
@@ -6,6 +6,7 @@
 from app.api.errors import register_error_handlers
 from app.api.middleware import RequestContextMiddleware
 from app.api.v1 import health
+from app.api.v1.identity import auth_routes, me_routes
 from app.bootstrap import build_container
 from app.core.clock import Clock
 from app.core.config import Settings, get_settings
@@ -15,6 +16,8 @@
 def api_router() -> APIRouter:
     router = APIRouter(prefix="/api/v1")
     router.include_router(health.router)
+    router.include_router(auth_routes.router)
+    router.include_router(me_routes.router)
     return router
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/e2e tests/unit/test_route_access.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest
```

Expected: all pass. The full suite has 83 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/e2e/test_auth.py tests/e2e/test_me.py tests/unit/test_route_access.py app/services/user_service.py app/api/v1/identity/schemas.py app/api/v1/identity/auth_routes.py app/api/v1/identity/me_routes.py app/bootstrap.py app/api/deps.py app/main.py
git commit -m "feat(api): login, refresh, logout, and GET /me"
```

### Task 15: First super admin command

The first super admin is created by an operator command, never by an endpoint. The password comes from the environment or a prompt, never from an argument.

**Files:**
- Create: `app/cli.py`
- Test: `tests/e2e/test_cli.py`

**Step 1: Write the failing tests**

**Create `tests/e2e/test_cli.py`**

```python
import pytest
from sqlalchemy import select

from app.bootstrap import Container
from app.cli import main
from app.core.enums import Role, UserStatus
from app.core.errors import ConflictError, UnprocessableError
from app.models.admin import AuditAction, AuditLog
from app.models.identity import User

ADMIN = {"email": "root@example.com", "first_name": "Ro", "last_name": "Ot"}
STRONG = "violet-anchor-meridian-92"


async def test_creates_an_active_audited_super_admin(bare_container: Container) -> None:
    user_id = await bare_container.users.create_super_admin(password=STRONG, **ADMIN)
    async with bare_container.db.transaction() as session:
        user = await session.get_one(User, user_id)
        actions = list(await session.scalars(select(AuditLog.action)))
    assert (user.role, user.status) == (Role.SUPER_ADMIN, UserStatus.ACTIVE)
    assert actions == [AuditAction.USER_CREATED]


async def test_refuses_a_duplicate_email_and_a_weak_password(bare_container: Container) -> None:
    await bare_container.users.create_super_admin(password=STRONG, **ADMIN)
    with pytest.raises(ConflictError):
        await bare_container.users.create_super_admin(password=STRONG, **ADMIN)
    with pytest.raises(UnprocessableError):
        await bare_container.users.create_super_admin(
            password="aaaaaaaaaaaa", **{**ADMIN, "email": "two@example.com"}
        )


def test_cli_reads_the_password_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("UMS_SUPER_ADMIN_PASSWORD", "weak")
    code = main(
        ["create-super-admin", "--email", "a@b.co", "--first-name", "A", "--last-name", "B"]
    )
    assert code == 1
    assert "WEAK_PASSWORD" in capsys.readouterr().err
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/e2e/test_cli.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'app.cli'`.

**Step 3: Write the implementation**

**Create `app/cli.py`**

```python
"""One-off operator commands."""

import argparse
import asyncio
import getpass
import os
import sys

from app.bootstrap import build_container
from app.core.config import get_settings
from app.core.errors import AppError


async def create_super_admin(email: str, first_name: str, last_name: str, password: str) -> int:
    container = build_container(get_settings())
    try:
        user_id = await container.users.create_super_admin(
            email=email, password=password, first_name=first_name, last_name=last_name
        )
    except AppError as err:
        print(f"{err.code}: {err.message}", file=sys.stderr)
        return 1
    finally:
        await container.aclose()
    print(user_id)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-super-admin")
    admin.add_argument("--email", required=True)
    admin.add_argument("--first-name", required=True)
    admin.add_argument("--last-name", required=True)
    args = parser.parse_args(argv)
    # Never a command-line argument: it would stay in shell history and the process list.
    password = os.environ.get("UMS_SUPER_ADMIN_PASSWORD") or getpass.getpass("Password: ")
    return asyncio.run(create_super_admin(args.email, args.first_name, args.last_name, password))


if __name__ == "__main__":
    raise SystemExit(main())
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/e2e/test_cli.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest
```

Expected: all pass. The full suite has 86 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/e2e/test_cli.py app/cli.py
git commit -m "feat(cli): create-super-admin command"
```

## Slice 3: authorization and tenant scope

### Task 16: Tenant scopes

One typed scope per request; services accept a scope, never a raw client id. No tenant-scoped route exists yet, so the tests mount probe routes. `?trainer_id=` only selects: an active link to an active trainer decides.

**Files:**
- Modify: `app/api/deps.py`
- Test: `tests/e2e/test_scopes.py`, `tests/unit/test_route_access.py`

**Step 1: Write the failing tests**

**Create `tests/e2e/test_scopes.py`**

```python
"""Scope dependencies, exercised through routes mounted only for this test."""

from collections.abc import AsyncIterator
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI

from app.api.deps import (
    Caller,
    CoachScopeDep,
    PlayerScope,
    SuperAdminScopeDep,
    TrainerScopeDep,
    player_scope,
    require,
)
from app.bootstrap import Container
from app.core.config import Settings
from app.core.enums import LinkStatus, Role, UserStatus
from app.main import create_app
from app.repositories.identity_repo import Principal
from tests.factories import (
    Account,
    create_coach,
    create_player_profile,
    create_trainer,
    create_user,
    link,
    sign_in,
)


def add_probe_routes(app: FastAPI) -> None:
    @app.get("/probe/admin")
    async def admin(scope: SuperAdminScopeDep) -> str:
        return str(scope.admin_id)

    @app.get("/probe/trainer")
    async def trainer(scope: TrainerScopeDep) -> str:
        return str(scope.trainer_id)

    @app.get("/probe/coach")
    async def coach(scope: CoachScopeDep) -> str:
        return str(scope.trainer_id)

    @app.get("/probe/player")
    async def player(
        scope: Annotated[PlayerScope, Depends(player_scope(Caller.PLAYER, Caller.CHILD))],
    ) -> list[str]:
        return [str(p) for p in scope.player_profile_ids]

    @app.get("/probe/adults")
    async def adults(principal: Annotated[Principal, Depends(require(Caller.PLAYER))]) -> None:
        return None


@pytest.fixture
async def probe(
    settings: Settings, clean: None
) -> AsyncIterator[tuple[httpx.AsyncClient, Container]]:
    app = create_app(settings)
    add_probe_routes(app)
    container: Container = app.state.container
    await container.redis.flushdb()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, container
    await container.aclose()


Probe = tuple[httpx.AsyncClient, Container]


async def get(probe: Probe, path: str, account: Account) -> httpx.Response:
    client, _ = probe
    return await client.get(path, headers=await sign_in(client, account))


async def test_each_role_is_refused_on_other_roles_routes(probe: Probe) -> None:
    _, container = probe
    trainer = await create_trainer(container)
    accounts = {
        "admin": await create_user(container, Role.SUPER_ADMIN),
        "trainer": trainer,
        "coach": await create_coach(container, trainer.id),
    }
    for path in ("admin", "trainer", "coach"):
        for name, account in accounts.items():
            response = await get(probe, f"/probe/{path}", account)
            assert response.status_code == (200 if name == path else 403), (path, name)


async def test_deactivated_coach_loses_the_coach_scope(probe: Probe) -> None:
    _, container = probe
    trainer = await create_trainer(container)
    coach = await create_coach(container, trainer.id, active=False)
    assert (await get(probe, "/probe/coach", coach)).status_code == 404


async def test_password_change_required_blocks_other_routes(probe: Probe) -> None:
    _, container = probe
    trainer = await create_trainer(container, must_change_password=True)
    response = await get(probe, "/probe/trainer", trainer)
    assert response.json()["error"]["code"] == "PASSWORD_CHANGE_REQUIRED"


async def test_player_scope_needs_an_active_link_to_an_active_trainer(probe: Probe) -> None:
    _, container = probe
    player = await create_user(container, Role.PLAYER)
    profile = await create_player_profile(container, player.id)
    mine = await create_trainer(container)
    other = await create_trainer(container)
    dropped = await create_trainer(container)
    closed = await create_trainer(container, status=UserStatus.INACTIVE)
    await link(container, mine.id, profile)
    await link(container, dropped.id, profile, LinkStatus.INACTIVE)
    await link(container, closed.id, profile)

    assert (await get(probe, f"/probe/player?trainer_id={mine.id}", player)).json() == [
        str(profile)
    ]
    for trainer in (other, dropped, closed):
        response = await get(probe, f"/probe/player?trainer_id={trainer.id}", player)
        assert response.status_code == 404
    assert (await get(probe, "/probe/player", player)).status_code == 422


async def test_child_selector_covers_only_the_childs_profile(probe: Probe) -> None:
    _, container = probe
    parent = await create_user(container, Role.PLAYER)
    child = await create_user(container, Role.PLAYER, username="kid_2")
    own = await create_player_profile(container, parent.id)
    childs = await create_player_profile(container, parent.id, login_id=child.id, dependent=True)
    parents_trainer = await create_trainer(container)
    shared = await create_trainer(container)
    await link(container, parents_trainer.id, own)
    await link(container, shared.id, own)
    await link(container, shared.id, childs)

    path = f"/probe/player?trainer_id={shared.id}"
    assert (await get(probe, path, child)).json() == [str(childs)]
    assert sorted((await get(probe, path, parent)).json()) == sorted([str(own), str(childs)])
    path = f"/probe/player?trainer_id={parents_trainer.id}"
    assert (await get(probe, path, child)).status_code == 404
    assert (await get(probe, "/probe/adults", child)).status_code == 403
```

**Modify `tests/unit/test_route_access.py`**

```diff
--- a/tests/unit/test_route_access.py
+++ b/tests/unit/test_route_access.py
@@ -5,7 +5,7 @@
 from fastapi.dependencies.models import Dependant
 from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
 
-from app.api.deps import AccessRule, Caller
+from app.api.deps import AccessRule, Caller, trainer_scope
 from app.main import api_router
 
 
@@ -46,3 +46,9 @@
     for route in routes():
         only_admin = rules(route)[0].callers == {Caller.SUPER_ADMIN}
         assert only_admin == str(route.path).startswith("/api/v1/admin"), route.path
+
+
+def test_trainer_routes_take_their_tenant_from_the_trainer_scope() -> None:
+    for route in routes():
+        if str(route.path).startswith("/api/v1/trainer"):
+            assert any(node.call is trainer_scope for node in walk(route.dependant)), route.path
```

**Step 2: Run them to verify they fail**

Run: `uv run pytest tests/e2e/test_scopes.py tests/unit/test_route_access.py`
Expected: FAIL, `ImportError: cannot import name 'CoachScopeDep' from 'app.api.deps'`.

**Step 3: Write the implementation**

**Modify `app/api/deps.py`**

```diff
--- a/app/api/deps.py
+++ b/app/api/deps.py
@@ -7,14 +7,15 @@
 from dataclasses import dataclass
 from enum import StrEnum
 from typing import Annotated, cast
+from uuid import UUID
 
-from fastapi import Depends, Request
+from fastapi import Depends, Query, Request
 from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
 
 from app.bootstrap import Container
 from app.core.enums import Role
-from app.core.errors import NotAuthenticatedError, PermissionDeniedError
-from app.repositories.identity_repo import Principal
+from app.core.errors import NotAuthenticatedError, NotFoundError, PermissionDeniedError
+from app.repositories.identity_repo import IdentityRepository, Principal
 from app.services.auth_service import ClientInfo
 
 _bearer = HTTPBearer(auto_error=False)
@@ -94,3 +95,75 @@
 
     authorize.__access__ = AccessRule(frozenset(callers))  # type: ignore[attr-defined]
     return authorize
+
+
+@dataclass(frozen=True)
+class SuperAdminScope:
+    """No tenant. Declared per route; there is no global bypass."""
+
+    admin_id: UUID
+
+
+@dataclass(frozen=True)
+class TrainerScope:
+    trainer_id: UUID
+
+
+@dataclass(frozen=True)
+class CoachScope:
+    trainer_id: UUID
+    coach_user_id: UUID
+
+
+@dataclass(frozen=True)
+class PlayerScope:
+    trainer_id: UUID
+    user_id: UUID
+    player_profile_ids: tuple[UUID, ...]
+
+
+async def super_admin_scope(
+    principal: Annotated[Principal, Depends(require(Caller.SUPER_ADMIN))],
+) -> SuperAdminScope:
+    return SuperAdminScope(principal.user_id)
+
+
+async def trainer_scope(
+    principal: Annotated[Principal, Depends(require(Caller.TRAINER))],
+) -> TrainerScope:
+    if principal.trainer_id is None:
+        raise NotFoundError()
+    return TrainerScope(principal.trainer_id)
+
+
+async def coach_scope(
+    principal: Annotated[Principal, Depends(require(Caller.COACH))],
+) -> CoachScope:
+    # Read from the database, so a deactivated coach loses access before the token expires.
+    if principal.trainer_id is None:
+        raise NotFoundError()
+    return CoachScope(principal.trainer_id, principal.user_id)
+
+
+def player_scope(*callers: Caller) -> Callable[..., Awaitable[PlayerScope]]:
+    """`?trainer_id=` only selects a tenant. An active link decides whether it is allowed."""
+
+    async def resolve(
+        container: ContainerDep,
+        principal: Annotated[Principal, Depends(require(*callers))],
+        trainer_id: Annotated[UUID, Query()],
+    ) -> PlayerScope:
+        async with container.db.transaction() as session:
+            profile_ids = await IdentityRepository(session).linked_profile_ids(
+                trainer_id, principal.user_id, is_child=principal.is_child
+            )
+        if not profile_ids:
+            raise NotFoundError()
+        return PlayerScope(trainer_id, principal.user_id, tuple(profile_ids))
+
+    return resolve
+
+
+SuperAdminScopeDep = Annotated[SuperAdminScope, Depends(super_admin_scope)]
+TrainerScopeDep = Annotated[TrainerScope, Depends(trainer_scope)]
+CoachScopeDep = Annotated[CoachScope, Depends(coach_scope)]
```

**Step 4: Run the tests and the gates**

```bash
uv run pytest tests/e2e/test_scopes.py tests/unit/test_route_access.py
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest
```

Expected: all pass. The full suite has 92 tests at this point.

**Step 5: Commit** (run `/verify` first)

```bash
git add tests/e2e/test_scopes.py tests/unit/test_route_access.py app/api/deps.py
git commit -m "feat(api): trainer, coach, player, and super admin scopes"
```

### Task 17: Final verification

**Step 1: Run every gate from a clean database**

```bash
docker compose down -v && docker compose up -d --wait   # -v deletes the local development data
uv sync --locked
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest --cov --cov-fail-under=85
uv run pip-audit
```

Expected: 92 tests pass, coverage about 97%, 5 import contracts kept, no known vulnerabilities.

**Step 2: Smoke-test the running processes**

Starting the real processes matters: while planning, only that showed a worker ignoring all of its settings. Set `UMS_JWT_SECRET` as in `DEVELOPMENT.md`, then:

```bash
uv run alembic upgrade head
uv run python -m app.cli create-super-admin --email root@example.com --first-name Ro --last-name Ot
uv run uvicorn --factory app.main:create_app --no-access-log
```

In a second shell:

```bash
curl -s http://127.0.0.1:8000/api/v1/health
curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login -H 'content-type: application/json' \
  -d '{"identifier":"root@example.com","password":"<the password you typed>"}'
uv run arq app.worker.CriticalWorker
```

Expected: `{"status":"ok"}`; a body with `tokens` and `user.role = "super_admin"`; the worker logs `cron:relay_outbox` every 2 seconds. Start `app.worker.DefaultWorker` too and check it runs `cron:create_audit_partitions` at start.

**Step 3: Check the Definition of Done** (`.claude/DOD.md`, Standard tier) with `/verify`.

---

## Not in this plan

**Later slices** (requirements, "Implementation order"): 4 trainer provisioning and account recovery, 5 ShareLinks and registration, 6 dependents and trainer links, 7 child login and approvals, 8 availability, 9 profiles, uploads, and branding, 10 admin directory and lifecycle, 11 impersonation, 12 GDPR erasure, 13 load tests and OpenAPI review. Slice 4 is next: it adds `password-change`, which `PASSWORD_CHANGE_REQUIRED` already points users to.

**Gaps to schedule**, none of which any task above closes:

| Gap | Required by |
|:---|:---|
| Writing the `auth.rate_limited` audit row. `audit_log.actor_user_id` is not null, and an anonymous login has no actor | Epic-07 section 10 |
| OpenTelemetry traces (only correlation ids and JSON logs are built) | Conventions section 1 |
| Production image and gunicorn configuration | Architecture section 1 |
| PII scan over `audit_log` for the whole test run | Epic-07 section 10 |
