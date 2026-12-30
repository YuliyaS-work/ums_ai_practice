# Slice 9: Profiles and Uploads Implementation Plan

**Task:** TASK-001

> **For Claude:** Implement with the `coder` skill in the existing worktree `.worktrees/task-001-phase0-identity`, branch `feature/task-001-profiles`. One commit per task. Do not push.

**Goal:** People edit their own profile and avatar, coaches fill in their coach profile, and a trainer can list their coaches (FR-111, FR-204).

**Architecture:** `PATCH /me` extends `UserService`; new `AvatarService` and `CoachService` follow route, service, repository. Object storage is a port (`services/ports/object_storage.py`) with one boto3 adapter and one test fake. Uploads are two-phase: the client PUTs to a signed URL under `uploads/`, and confirm copies the object to a new `avatars/` key before checking it, so the signed URL cannot change what was checked.

**Tech Stack:** New: `boto3`, `tzdata`, and `versity/versitygw` as the local S3 server. One migration: `0008` adds `player_profiles.avatar_key`.

**Sources:** [requirements](requirements-analyst-requirements.md), [API spec](../../specs/api-designer-spec.md), [architecture](../../specs/architect-architecture.md), [Epic-01](../../Task/Epics/Epic-01_User_Management_Authentication_SPEC.md) US-01.11.

**Out of scope:** trainer branding (FR-114), by user decision: no `/trainer/branding*`, no `/public/trainers/{slug}/branding`, no logo upload. The `trainer_profiles.logo_key` and colour columns stay unused. Also not built: `POST /me/email-change`, `POST /trainer/coaches/{id}/deactivate`.

---

## Product decisions

Each has a default that the plan builds.

| # | Question | Default |
|:---:|:---|:---|
| P1 | Which fields may a child edit (A6)? | `school`, `timezone`. Any other field, even unchanged: `403 FIELD_NOT_ALLOWED`. A child sees its avatar but cannot change it (P10) |
| P2 | Can `first_name`, `last_name`, `timezone` be cleared? | No (`422`). `null` clears `phone` and `school` |
| P3 | An adult renames themselves. Trainers see `player_profiles.display_name` | The caller's own (not dependent) player profile is renamed too. Nothing else can edit it |
| P4 | A player's availability uses the owner's timezone. A child changes its own timezone | Availability does not change: the parent's applies. Stored wall-clock times never move when a timezone changes |
| P5 | Are self-edits audited? | No. The audit rule covers admin changes and account lifecycle |
| P6 | Who sees an avatar? | Its owner, in `GET /me`; for a dependent also the parent, in `/me/players`. Trainers do not; `CoachSummary` has none |
| P7 | Confirm repeated after success | `404`: the upload key is used up. The client reads `GET /me` |
| P8 | May an unverified coach edit `/me` and the avatar? | Yes. `/me/coach-profile` needs a verified email |
| P9 | Upload limit | 20 upload tickets per hour per user |
| P10 | Who sets a dependent's avatar? | The parent, right after adding the child, with or without a child login (user, 2026-12-30). Only the parent can change it: a child with a login sees it in `GET /me`, and `/me/avatar` is `403` for a child. Stored in `player_profiles.avatar_key`; `profiles.avatar_key` of a child login stays unused |

## Before you start

- `docker compose up -d --wait`, `uv sync`. Only PostgreSQL **5433** and Redis **6380**, never 6379. `env | grep UMS_` must show nothing that overrides `tests/conftest.py`.
- `uv run pytest` passes before Task 1. Run every command in the foreground.
- Do not read or edit any `.env*` file (denied by settings). Settings are documented in `DEVELOPMENT.md`.
- **No password or token literal in tests.** Use `new_password()`, `PASSWORD`, `new_username()`.
- **Checks** before every commit (`PYTHONUTF8=1` is needed for `lint-imports` on Windows), then `/verify` (not for docs or tests only):

```bash
uv run ruff format . && uv run ruff check . && uv run mypy app tests scripts && PYTHONUTF8=1 uv run lint-imports && uv run pytest
```

- Add `-m "Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>"` to each commit.
- `FakeClock` also ends access tokens: sign in **again** after `clock.advance` of 15 minutes or more.
- The Python below has **not been run**. Add imports as ruff and mypy require; if a test disagrees with a snippet, fix the snippet, not the assertion. The storage behaviour it relies on **was** checked against `versity/versitygw:v1.12.0`: a signed `Content-Length` and `Content-Type` refuse other values with `403`, `copy_object` keeps the content type, and a missing source is `NoSuchKey`.

Each task: write the tests, run them and see them fail, implement, see them pass, run the checks, commit.

---

## Task 1: Commit the plan and the scope change

The requirements and API spec already mark FR-114 as not built (uncommitted). Check `git diff`, then:

```bash
git add tasks/TASK-001 specs/api-designer-spec.md
git commit -m "docs: plan slice 9 and drop trainer branding"
```

---

## Task 2: `PATCH /me` and timezones

**Files**
- Create: `app/core/timezones.py`, `tests/unit/test_timezones.py`
- Modify: `pyproject.toml`, `uv.lock`, `app/api/v1/identity/schemas.py`, `app/api/v1/identity/me_routes.py`, `app/services/user_service.py`
- Test: `tests/e2e/test_me.py`

**Step 1:** `uv add "tzdata>=2025.2"`

**Step 2: Tests.** `tests/unit/test_timezones.py`:

```python
from zoneinfo import ZoneInfo

import pytest

from app.core.timezones import require_timezone


def test_accepts_an_iana_name() -> None:
    assert ZoneInfo(require_timezone("Europe/Warsaw"))


@pytest.mark.parametrize("name", ["", "Mars/Base", "europe/warsaw", "localtime", "../UTC", "+03:00"])
def test_refuses_anything_else(name: str) -> None:
    with pytest.raises(ValueError, match="Unknown timezone"):
        require_timezone(name)
```

Add to `tests/e2e/test_me.py` (`family` and `PlayerProfile` imports as needed):

```python
async def test_patch_me_changes_only_supplied_fields(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER)
    headers = await sign_in(client, account)
    body = {"first_name": "Ann", "phone": "+48123456789", "school": "North"}
    assert (await client.patch(ME, json=body, headers=headers)).status_code == 200
    body = {"school": None, "timezone": "Europe/Warsaw"}
    profile = (await client.patch(ME, json=body, headers=headers)).json()["profile"]
    assert profile == {
        "first_name": "Ann",
        "last_name": "User",
        "phone": "+48123456789",
        "school": None,
        "timezone": "Europe/Warsaw",
        "avatar_url": None,
    }


@pytest.mark.parametrize(
    "body",
    [
        {"role": "super_admin"},
        {"status": "active"},
        {"email": "other@example.com"},
        {"first_name": None},
        {"last_name": ""},
        {"timezone": None},
        {"timezone": "Mars/Base"},
        {"phone": "12345"},
        {"school": "a\u0000b"},
    ],
)
async def test_patch_me_refuses(
    client: httpx.AsyncClient, container: Container, body: dict[str, object]
) -> None:
    account = await create_user(container, Role.PLAYER)
    response = await client.patch(ME, json=body, headers=await sign_in(client, account))
    assert response.status_code == 422


async def test_child_may_edit_school_and_timezone_only(
    client: httpx.AsyncClient, container: Container
) -> None:
    kin = await family(container)
    headers = await sign_in(client, kin.child)
    ok = await client.patch(ME, json={"school": "North", "timezone": "UTC"}, headers=headers)
    assert ok.status_code == 200
    refused = await client.patch(ME, json={"school": "South", "first_name": "X"}, headers=headers)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "FIELD_NOT_ALLOWED"
    assert refused.json()["error"]["details"] == {"fields": ["first_name"]}
    assert (await client.get(ME, headers=headers)).json()["profile"]["school"] == "North"


async def test_renaming_renames_the_own_player_profile_only(
    client: httpx.AsyncClient, container: Container
) -> None:
    kin = await family(container)
    headers = await sign_in(client, kin.parent)
    own_id = (await client.get(ME, headers=headers)).json()["player_profile_id"]
    await client.patch(ME, json={"first_name": "Ann", "last_name": "Lee"}, headers=headers)
    async with container.db.transaction() as session:
        own = await session.get_one(PlayerProfile, UUID(own_id))
        child = await session.get_one(PlayerProfile, kin.child_profile_id)
    assert (own.display_name, child.display_name) == ("Ann Lee", "Player")


async def test_patch_me_waits_for_a_pending_password_change(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER, must_change_password=True)
    response = await client.patch(ME, json={}, headers=await sign_in(client, account))
    assert response.json()["error"]["code"] == "PASSWORD_CHANGE_REQUIRED"
```

**Step 3: Implement.** `app/core/timezones.py`:

```python
"""IANA timezone names. `tzdata` provides them where the system has none (Windows)."""

from functools import lru_cache
from zoneinfo import available_timezones

# Files some systems list that name no place.
_NOT_ZONES = frozenset({"Factory", "localtime", "posixrules"})


@lru_cache
def _known() -> frozenset[str]:
    return frozenset(available_timezones()) - _NOT_ZONES


def require_timezone(name: str) -> str:
    if name not in _known():
        raise ValueError("Unknown timezone")
    return name
```

`schemas.py`:

```python
Timezone = Annotated[str, AfterValidator(require_timezone)]


class UpdateMeRequest(RequestModel):
    first_name: Name | None = None
    last_name: Name | None = None
    phone: Phone | None = None
    school: str | None = Field(default=None, max_length=200)
    timezone: Timezone | None = None

    @field_validator("first_name", "last_name", "timezone")
    @classmethod
    def not_null(cls, value: object) -> object:  # runs only for supplied fields
        if value is None:
            raise ValueError("Cannot be null")
        return value
```

`user_service.py`:

```python
CHILD_EDITABLE = frozenset({"school", "timezone"})

    async def update_me(
        self, user_id: UUID, changes: Mapping[str, str | None], *, is_child: bool
    ) -> MeView:
        """`changes` holds the supplied fields only."""
        blocked = sorted(changes.keys() - CHILD_EDITABLE) if is_child else []
        if blocked:
            raise PermissionDeniedError(
                "FIELD_NOT_ALLOWED", "Ask your parent to change this", details={"fields": blocked}
            )
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            await repo.lock_user(user_id)
            profile = await repo.get_profile(user_id)
            if profile is None:
                raise NotFoundError()
            for name, value in changes.items():
                setattr(profile, name, value)
            if changes.keys() & {"first_name", "last_name"}:
                for player in await PlayerRepository(session).owned(user_id):
                    if not player.is_dependent:
                        player.display_name = f"{profile.first_name} {profile.last_name}"
            await repo.flush()
            return await self.get_me(user_id)
```

`me_routes.py`:

```python
@router.patch(
    "",
    response_model=MeResponse,
    summary="Edit own profile",
    responses=error_responses(401, 403, 422, 429),
)
async def update_me(
    payload: UpdateMeRequest,
    container: ContainerDep,
    principal: Annotated[Principal, Depends(require(*ANYONE))],
) -> MeResponse:
    view = await container.users.update_me(
        principal.user_id,
        payload.model_dump(exclude_unset=True),
        is_child=principal.is_child,
    )
    return MeResponse.model_validate(view)
```

**Step 4:** `uv run pytest tests/unit/test_timezones.py tests/e2e/test_me.py`, then the checks.

Commit: `feat(identity): edit own profile with validated timezones`

---

## Task 3: Object storage port, S3 adapter, local server

**Files**
- Create: `app/services/ports/object_storage.py`, `app/integrations/object_storage.py`, `tests/integration/test_object_storage.py`
- Modify: `pyproject.toml`, `uv.lock`, `compose.yaml`, `app/core/config.py`, `.importlinter`, `tests/conftest.py`, `DEVELOPMENT.md`
- Test: `tests/unit/test_core.py` (settings)

**Step 1:** `uv add "boto3>=1.36"`. In `pyproject.toml` add `"boto3.*", "botocore.*"` to the `ignore_missing_imports` override.

**Step 2: Local server.** `compose.yaml` (the MinIO community images can no longer be pulled). CI already runs `docker compose up -d --wait`, so it needs no change.

```yaml
  s3:
    # S3-compatible storage. Each directory under /data is a bucket.
    image: versity/versitygw:v1.12.0
    environment:
      ROOT_ACCESS_KEY: ums-local
      ROOT_SECRET_KEY: ums-local
      VGW_HEALTH: /health
    entrypoint: ["sh", "-c", "mkdir -p /data/ums /data/ums-test && exec versitygw posix /data"]
    ports: ["127.0.0.1:7070:7070", "[::1]:7070:7070"]
    healthcheck:
      test: ["CMD", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1:7070/health"]
      interval: 2s
      retries: 30
```

`tests/conftest.py`: `os.environ.setdefault("UMS_S3_BUCKET", "ums-test")`

**Step 3: Tests.** `tests/integration/test_object_storage.py` (the real adapter against the local server):

```python
"""The adapter against the local S3 server: the upload rules live in its signatures."""

import secrets

import httpx
import pytest

from app.bootstrap import build_storage
from app.core.config import Settings
from app.core.errors import ExternalServiceError
from app.services.ports.object_storage import ObjectStorage

PNG = b"\x89PNG\r\n\x1a\n" + bytes(24)


@pytest.fixture
def storage(settings: Settings) -> ObjectStorage:
    return build_storage(settings)


def new_key() -> str:
    return f"uploads/{secrets.token_hex(16)}"


async def put(url: str, body: bytes, content_type: str = "image/png") -> int:
    async with httpx.AsyncClient() as client:
        response = await client.put(url, content=body, headers={"Content-Type": content_type})
    return response.status_code


async def test_signed_upload_fixes_size_and_type(storage: ObjectStorage) -> None:
    key = new_key()
    url = storage.presign_put(key, content_type="image/png", size_bytes=len(PNG), ttl_seconds=60)
    assert await put(url, PNG + b"x") == 403
    assert await put(url, PNG, "text/html") == 403
    assert await storage.inspect(key) is None
    assert await put(url, PNG) == 200
    stored = await storage.inspect(key)
    assert stored is not None
    assert (stored.size, stored.content_type, stored.head) == (len(PNG), "image/png", PNG[:12])


async def test_copy_read_and_delete(storage: ObjectStorage) -> None:
    source, target = new_key(), new_key()
    assert await storage.copy(source, target) is False
    url = storage.presign_put(source, content_type="image/png", size_bytes=len(PNG), ttl_seconds=60)
    await put(url, PNG)
    assert await storage.copy(source, target) is True
    async with httpx.AsyncClient() as client:
        download = await client.get(storage.presign_get(target, ttl_seconds=60))
        unsigned = await client.get(str(download.url).split("?")[0])
    assert (download.content, unsigned.status_code) == (PNG, 403)
    await storage.delete(target)
    await storage.delete(target)  # deleting nothing is not an error
    assert await storage.inspect(target) is None


async def test_unreachable_storage_is_a_502(settings: Settings) -> None:
    broken = build_storage(settings.model_copy(update={"s3_endpoint_url": "http://localhost:1"}))
    with pytest.raises(ExternalServiceError):
        await broken.inspect(new_key())
```

Add to `tests/unit/test_core.py` cases that `Settings` refuses: a remote `http://` endpoint, and an access key without a secret key.

**Step 4: Implement.** `app/services/ports/object_storage.py`:

```python
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class StoredObject:
    size: int
    content_type: str
    head: bytes  # the first 12 bytes, enough to recognise an image


class ObjectStorage(Protocol):
    """Raises `ExternalServiceError` when the storage fails. Signing is local."""

    def presign_put(
        self, key: str, *, content_type: str, size_bytes: int, ttl_seconds: int
    ) -> str: ...

    def presign_get(self, key: str, *, ttl_seconds: int) -> str: ...

    async def inspect(self, key: str) -> StoredObject | None: ...

    async def copy(self, source: str, target: str) -> bool:
        """False when the source does not exist."""
        ...

    async def delete(self, key: str) -> None:
        """Deleting a missing object succeeds."""
        ...
```

`app/integrations/object_storage.py`:

```python
"""The only module that imports boto3. Network calls run in a thread."""

import asyncio
from collections.abc import Callable
from typing import Any

import boto3
import structlog
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.errors import ExternalServiceError
from app.services.ports.object_storage import StoredObject

MISSING = frozenset({"404", "NoSuchKey", "NotFound"})
log = structlog.get_logger()


class S3Storage:
    def __init__(
        self,
        bucket: str,
        *,
        region: str,
        endpoint_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
    ) -> None:
        self._bucket = bucket
        self._client = boto3.client(
            "s3",
            region_name=region,
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path" if endpoint_url else "auto"},
                connect_timeout=3,
                read_timeout=10,
                retries={"total_max_attempts": 2},
                # Otherwise newer boto3 signs a checksum that a plain client PUT cannot send.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )

    def presign_put(
        self, key: str, *, content_type: str, size_bytes: int, ttl_seconds: int
    ) -> str:
        return str(
            self._client.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": self._bucket,
                    "Key": key,
                    "ContentType": content_type,
                    "ContentLength": size_bytes,
                },
                ExpiresIn=ttl_seconds,
            )
        )

    def presign_get(self, key: str, *, ttl_seconds: int) -> str:
        return str(
            self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self._bucket, "Key": key},
                ExpiresIn=ttl_seconds,
            )
        )

    async def inspect(self, key: str) -> StoredObject | None:
        return await self._call(self._inspect, key)

    async def copy(self, source: str, target: str) -> bool:
        return await self._call(self._copy, source, target)

    async def delete(self, key: str) -> None:
        await self._call(self._delete, key)

    async def _call[T](self, function: Callable[..., T], *args: str) -> T:
        try:
            return await asyncio.to_thread(function, *args)
        except (BotoCoreError, ClientError) as err:
            # The type only: provider errors can quote the signed URL and key.
            log.error("storage_failed", error=type(err).__name__)
            raise ExternalServiceError(
                "STORAGE_UNAVAILABLE", "File storage is unavailable"
            ) from None

    def _inspect(self, key: str) -> StoredObject | None:
        try:
            meta: dict[str, Any] = self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError as err:
            if err.response["Error"]["Code"] in MISSING:
                return None
            raise
        size = int(meta["ContentLength"])
        head = b""
        if size:  # a range on an empty object is an error
            part = self._client.get_object(Bucket=self._bucket, Key=key, Range="bytes=0-11")
            head = part["Body"].read()
        return StoredObject(size, str(meta.get("ContentType", "")), head)

    def _copy(self, source: str, target: str) -> bool:
        try:
            self._client.copy_object(
                Bucket=self._bucket,
                Key=target,
                CopySource={"Bucket": self._bucket, "Key": source},
            )
        except ClientError as err:
            if err.response["Error"]["Code"] in MISSING:
                return False
            raise
        return True

    def _delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=key)
```

`app/core/config.py`, new fields and validator:

```python
# The built-in key of the compose storage server, used only for a local endpoint.
LOCAL_S3_KEY = "ums-local"

    s3_endpoint_url: str | None = "http://localhost:7070"  # empty for AWS itself
    s3_bucket: str = "ums"
    s3_region: str = "us-east-1"
    s3_access_key: str | None = None  # unset for AWS: the instance role is used
    s3_secret_key: SecretStr | None = None
    upload_url_ttl_seconds: int = 300
    download_url_ttl_seconds: int = 900
    upload_limit: str = "20/hour"  # per user

    @property
    def local_storage(self) -> bool:
        return urlsplit(self.s3_endpoint_url or "").hostname in LOCAL_HOSTS

    @model_validator(mode="after")
    def safe_storage(self) -> "Settings":
        """Signed URLs grant access, so they must not cross a network in clear text."""
        url = self.s3_endpoint_url
        if url and not self.local_storage and urlsplit(url).scheme != "https":
            raise ValueError("UMS_S3_ENDPOINT_URL must be https unless its host is local")
        if bool(self.s3_access_key) != bool(self.s3_secret_key):
            raise ValueError("Set UMS_S3_ACCESS_KEY and UMS_S3_SECRET_KEY together, or neither")
        return self
```

`app/bootstrap.py` (the container field and wiring come in Task 4):

```python
def build_storage(settings: Settings) -> ObjectStorage:
    access = settings.s3_access_key
    secret = settings.s3_secret_key.get_secret_value() if settings.s3_secret_key else None
    if access is None and settings.local_storage:
        access = secret = LOCAL_S3_KEY
    return S3Storage(
        settings.s3_bucket,
        region=settings.s3_region,
        endpoint_url=settings.s3_endpoint_url or None,
        access_key=access,
        secret_key=secret,
    )
```

`.importlinter`:

```ini
[importlinter:contract:boto3]
name = only integrations.object_storage imports boto3
type = forbidden
source_modules =
    app.api
    app.services
    app.repositories
    app.models
    app.jobs
    app.db
    app.core
forbidden_modules =
    boto3
    botocore
allow_indirect_imports = True
```

`DEVELOPMENT.md`: add port 7070 to the `docker compose up` comment, and a "File storage" section: the settings above, and what a deployment must configure on the bucket:

- private bucket, encryption at rest;
- CORS allowing `PUT` and `GET` from the client application's origin;
- a lifecycle rule that deletes objects under `uploads/` after one day (abandoned uploads).

**Step 5:** `docker compose up -d --wait && uv run pytest tests/integration/test_object_storage.py tests/unit/test_core.py`, then the checks.

Commit: `feat(core): S3 object storage behind a port`

---

## Task 4: Avatar upload and confirm

**Files**
- Create: `app/services/avatar_service.py`, `app/db/alembic/versions/0008_player_avatar.py`, `tests/e2e/test_avatar.py`
- Modify: `app/core/security.py`, `app/services/user_service.py`, `app/bootstrap.py`, `app/main.py`, `app/jobs/maintenance.py`, `app/worker.py`, `app/api/v1/identity/schemas.py`, `app/api/v1/identity/me_routes.py`, `tests/fakes.py`, `tests/fixtures_app.py`
- Modify for dependents: `app/models/identity.py`, `app/repositories/player_repo.py`, `app/services/dependent_service.py`, `app/api/v1/identity/parent_routes.py`
- Test: `tests/unit/test_security.py`, `tests/integration/test_worker.py`; `tests/e2e/test_trainer_links.py` builds a `DependentService` and needs the new argument

**Step 1: Test fake and fixtures.** `tests/fakes.py`:

```python
class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    def presign_put(
        self, key: str, *, content_type: str, size_bytes: int, ttl_seconds: int
    ) -> str:
        return f"https://storage.test/{key}?put"

    def presign_get(self, key: str, *, ttl_seconds: int) -> str:
        return f"https://storage.test/{key}?get"

    async def inspect(self, key: str) -> StoredObject | None:
        if key not in self.objects:
            return None
        body, content_type = self.objects[key]
        return StoredObject(len(body), content_type, body[:12])

    async def copy(self, source: str, target: str) -> bool:
        if source not in self.objects:
            return False
        self.objects[target] = self.objects[source]
        return True

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)
```

`tests/fixtures_app.py`: add a `storage` fixture returning `FakeStorage()` and pass it to `create_app` and `build_container` as their fourth argument.

**Step 2: Tests.** `tests/e2e/test_avatar.py`:

```python
AVATAR = "/api/v1/me/avatar"
CONFIRM = "/api/v1/me/avatar/confirm"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(24)


async def ticket(
    client: httpx.AsyncClient, headers: dict[str, str], body: bytes = PNG, avatar: str = AVATAR
) -> dict[str, Any]:
    request = {"content_type": "image/png", "size_bytes": len(body)}
    response = await client.put(avatar, json=request, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def upload(
    client: httpx.AsyncClient,
    storage: FakeStorage,
    headers: dict[str, str],
    body: bytes = PNG,
    content_type: str = "image/png",
    avatar: str = AVATAR,
) -> httpx.Response:
    key = (await ticket(client, headers, body, avatar))["key"]
    storage.objects[key] = (body, content_type)  # what the client's PUT would store
    return await client.post(f"{avatar}/confirm", json={"key": key}, headers=headers)


async def test_upload_and_confirm(
    client: httpx.AsyncClient, container: Container, storage: FakeStorage
) -> None:
    account = await create_user(container, Role.PLAYER)
    headers = await sign_in(client, account)
    issued = await ticket(client, headers)
    assert issued["method"] == "PUT"
    assert issued["headers"] == {"Content-Type": "image/png"}
    assert issued["key"].startswith("uploads/")
    assert account.id.hex not in issued["key"]

    storage.objects[issued["key"]] = (PNG, "image/png")
    response = await client.post(CONFIRM, json={"key": issued["key"]}, headers=headers)

    assert response.status_code == 200, response.text
    [final] = storage.objects  # the upload is gone, a new key holds the checked copy
    assert final.startswith("avatars/")
    assert response.json()["profile"]["avatar_url"] == f"https://storage.test/{final}?get"
    repeat = await client.post(CONFIRM, json={"key": issued["key"]}, headers=headers)
    assert repeat.status_code == 404


async def test_replacing_an_avatar_queues_the_old_file_for_deletion(
    client: httpx.AsyncClient, container: Container, storage: FakeStorage
) -> None:
    headers = await sign_in(client, await create_user(container, Role.TRAINER))
    await upload(client, storage, headers)
    [old] = storage.objects
    assert (await upload(client, storage, headers)).status_code == 200
    async with container.db.transaction() as session:
        jobs = list(
            await session.scalars(
                select(OutboxJob).where(OutboxJob.job_name == "delete_stored_object")
            )
        )
    assert [job.payload for job in jobs] == [{"key": old}]


async def test_someone_elses_key_is_not_found(
    client: httpx.AsyncClient, container: Container, storage: FakeStorage
) -> None:
    owner = await sign_in(client, await create_user(container, Role.PLAYER))
    other = await sign_in(client, await create_user(container, Role.PLAYER))
    key = (await ticket(client, owner))["key"]
    storage.objects[key] = (PNG, "image/png")
    for attempt in (key, "uploads/x", "avatars/x", "../x"):
        response = await client.post(CONFIRM, json={"key": attempt}, headers=other)
        assert response.status_code == 404
    assert list(storage.objects) == [key]


async def test_missing_object_is_not_found(
    client: httpx.AsyncClient, container: Container
) -> None:
    headers = await sign_in(client, await create_user(container, Role.PLAYER))
    key = (await ticket(client, headers))["key"]
    response = await client.post(CONFIRM, json={"key": key}, headers=headers)
    assert response.status_code == 404


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        (b"<svg onload=alert(1)>", "image/png"),
        (PNG, "text/html"),
        (PNG, "image/jpeg"),
        (b"", "image/png"),
        (PNG + bytes(5 * 1024 * 1024), "image/png"),
    ],
)
async def test_stored_object_is_checked_and_removed(
    client: httpx.AsyncClient,
    container: Container,
    storage: FakeStorage,
    body: bytes,
    content_type: str,
) -> None:
    headers = await sign_in(client, await create_user(container, Role.PLAYER))
    key = (await ticket(client, headers))["key"]
    storage.objects[key] = (body, content_type)
    response = await client.post(CONFIRM, json={"key": key}, headers=headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_UPLOAD"
    assert storage.objects == {}
    me = await client.get("/api/v1/me", headers=headers)
    assert me.json()["profile"]["avatar_url"] is None


@pytest.mark.parametrize(
    "request_body",
    [
        {"content_type": "image/svg+xml", "size_bytes": 10},
        {"content_type": "image/png", "size_bytes": 0},
        {"content_type": "image/png", "size_bytes": 5 * 1024 * 1024 + 1},
    ],
)
async def test_ticket_is_refused(
    client: httpx.AsyncClient, container: Container, request_body: dict[str, object]
) -> None:
    headers = await sign_in(client, await create_user(container, Role.PLAYER))
    assert (await client.put(AVATAR, json=request_body, headers=headers)).status_code == 422


async def test_parent_sets_avatar_of_a_child_without_login(
    client: httpx.AsyncClient, container: Container, storage: FakeStorage
) -> None:
    parent = await create_user(container, Role.PLAYER, verified=True)
    child_id = await create_player_profile(container, parent.id, dependent=True)
    headers = await sign_in(client, parent)
    player = f"/api/v1/me/players/{child_id}"

    response = await upload(client, storage, headers, avatar=f"{player}/avatar")

    assert response.status_code == 200, response.text
    [final] = storage.objects
    url = f"https://storage.test/{final}?get"
    assert response.json()["avatar_url"] == url
    assert (await client.get(player, headers=headers)).json()["avatar_url"] == url
    own = await client.get("/api/v1/me", headers=headers)
    assert own.json()["profile"]["avatar_url"] is None


async def test_child_sees_the_avatar_but_only_the_parent_changes_it(
    client: httpx.AsyncClient, container: Container, storage: FakeStorage
) -> None:
    kin = await family(container)
    parent, child = await sign_in(client, kin.parent), await sign_in(client, kin.child)
    player = f"/api/v1/me/players/{kin.child_profile_id}"

    by_parent = (await upload(client, storage, parent, avatar=f"{player}/avatar")).json()
    seen = (await client.get("/api/v1/me", headers=child)).json()["profile"]["avatar_url"]
    assert seen == by_parent["avatar_url"] is not None

    request = {"content_type": "image/png", "size_bytes": len(PNG)}
    assert (await client.put(AVATAR, json=request, headers=child)).status_code == 403
    response = await client.post(CONFIRM, json={"key": "uploads/x"}, headers=child)
    assert response.status_code == 403
    assert (await client.get(player, headers=parent)).json()["avatar_url"] == seen


async def test_avatar_of_someone_elses_child_is_not_found(
    client: httpx.AsyncClient, container: Container, storage: FakeStorage
) -> None:
    kin = await family(container)
    stranger = await sign_in(client, await create_user(container, Role.PLAYER, verified=True))
    avatar = f"/api/v1/me/players/{kin.child_profile_id}/avatar"
    request = {"content_type": "image/png", "size_bytes": len(PNG)}
    assert (await client.put(avatar, json=request, headers=stranger)).status_code == 404
    key = (await ticket(client, stranger))["key"]  # a valid key of their own
    storage.objects[key] = (PNG, "image/png")
    response = await client.post(f"{avatar}/confirm", json={"key": key}, headers=stranger)
    assert response.status_code == 404
    assert list(storage.objects) == [key]
```

Also add: JPEG (`b"\xff\xd8\xff" + bytes(20)`) and WebP (`b"RIFF\x00\x00\x00\x00WEBPVP8 "`) confirm successfully; the 21st ticket in an hour is `429`. In `tests/unit/test_security.py`: `owns_upload_key` is true for the issuer only, and false for a changed nonce or tag and for non-ASCII input. In `tests/integration/test_worker.py`: `delete_stored_object` is in `DefaultWorker.functions`, and calling `maintenance.delete_stored_object({"container": container}, {"key": key})` removes the object from the fake.

**Step 3: Implement.** `TokenCodec` in `app/core/security.py` (add `self._upload_key = hmac.new(secret.encode(), b"upload-key", hashlib.sha256).digest()` in `__init__`; `import re`):

```python
_UPLOAD_KEY = re.compile(r"uploads/([0-9a-f]{32})-([0-9a-f]{32})")

    def new_upload_key(self, user_id: UUID) -> str:
        """Random-looking and free of personal data, yet only its owner can confirm it."""
        nonce = secrets.token_hex(16)
        return f"uploads/{nonce}-{self._upload_tag(user_id, nonce)}"

    def owns_upload_key(self, user_id: UUID, key: str) -> bool:
        match = _UPLOAD_KEY.fullmatch(key)
        return match is not None and hmac.compare_digest(
            match[2], self._upload_tag(user_id, match[1])
        )

    def _upload_tag(self, user_id: UUID, nonce: str) -> str:
        message = f"{user_id}:{nonce}".encode()
        return hmac.new(self._upload_key, message, hashlib.sha256).hexdigest()[:32]
```

`app/services/avatar_service.py`:

```python
"""Two-phase avatar upload. No storage call happens inside a transaction."""

MAX_AVATAR_BYTES = 5 * 1024 * 1024


def _is_image(stored: StoredObject) -> bool:
    """The declared type must match the file's first bytes."""
    head = stored.head
    signatures = {
        "image/jpeg": head.startswith(b"\xff\xd8\xff"),
        "image/png": head.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": head.startswith(b"RIFF") and head[8:12] == b"WEBP",
    }
    return 0 < stored.size <= MAX_AVATAR_BYTES and signatures.get(stored.content_type, False)


@dataclass(frozen=True)
class UploadTicketView:
    upload_url: str = field(repr=False)
    headers: dict[str, str]
    key: str
    expires_at: datetime
    method: str = "PUT"


class AvatarUrls:
    """Short-lived links to stored avatars. Signing is local: no network call."""

    def __init__(self, storage: ObjectStorage, ttl_seconds: int) -> None:
        self._storage, self._ttl = storage, ttl_seconds

    def of(self, key: str | None) -> str | None:
        return self._storage.presign_get(key, ttl_seconds=self._ttl) if key else None


class AvatarService:
    def __init__(
        self,
        db: Database,
        storage: ObjectStorage,
        tokens: TokenCodec,
        clock: Clock,
        upload_ttl_seconds: int,
    ) -> None:
        self._db, self._storage, self._tokens = db, storage, tokens
        self._clock, self._ttl = clock, upload_ttl_seconds

    def ticket(self, user_id: UUID, *, content_type: str, size_bytes: int) -> UploadTicketView:
        key = self._tokens.new_upload_key(user_id)
        url = self._storage.presign_put(
            key, content_type=content_type, size_bytes=size_bytes, ttl_seconds=self._ttl
        )
        expires_at = self._clock.now() + timedelta(seconds=self._ttl)
        return UploadTicketView(url, {"Content-Type": content_type}, key, expires_at)

    async def confirm(
        self, user_id: UUID, key: str, *, dependent_id: UUID | None = None
    ) -> None:
        """Sets the caller's avatar, or that of the caller's dependent."""
        if not self._tokens.owns_upload_key(user_id, key):
            raise NotFoundError()
        if dependent_id is not None:  # before the copy, so a refusal leaves no file behind
            async with self._db.transaction() as session:
                if await PlayerRepository(session).dependent(user_id, dependent_id) is None:
                    raise NotFoundError()
        # Copy first, then check the copy: the signed URL can still overwrite `key`.
        final = f"avatars/{secrets.token_hex(16)}"
        if not await self._storage.copy(key, final):
            raise NotFoundError()
        stored = await self._storage.inspect(final)
        if stored is None or not _is_image(stored):
            await self._storage.delete(final)
            await self._storage.delete(key)
            raise UnprocessableError("INVALID_UPLOAD", "Not a JPEG, PNG, or WebP image up to 5 MB")
        async with self._db.transaction() as session:
            holder = await PlayerRepository(session).lock_avatar_holder(
                user_id, dependent_id=dependent_id
            )
            if holder is None:
                raise NotFoundError()
            old, holder.avatar_key = holder.avatar_key, final
            if old:
                await add_job(session, QueueName.DEFAULT, "delete_stored_object", {"key": old})
        with suppress(ExternalServiceError):  # saved already; the bucket rule cleans uploads/
            await self._storage.delete(key)
```

Migration `0008` (revises `0007`) adds a nullable `player_profiles.avatar_key` (`sa.String`); `PlayerProfile` gets `avatar_key: Mapped[str | None]`.

`player_repo.py`. The row lock makes two confirms wait for each other, so neither misses the old key:

```python
    async def lock_avatar_holder(
        self, user_id: UUID, *, dependent_id: UUID | None
    ) -> Profile | PlayerProfile | None:
        """The row that holds the avatar: a dependent's player profile, otherwise the account's."""
        if dependent_id is None:
            return await self._s.scalar(
                select(Profile)
                .where(Profile.user_id == user_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        return await self._s.scalar(
            select(PlayerProfile)
            .where(
                PlayerProfile.id == dependent_id,
                PlayerProfile.owner_user_id == user_id,
                PlayerProfile.is_dependent,
                PlayerProfile.deleted_at.is_(None),
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )

    async def avatar_key_of_login(self, user_id: UUID) -> str | None:
        return await self._s.scalar(
            select(PlayerProfile.avatar_key).where(PlayerProfile.login_user_id == user_id)
        )
```

`user_service.py`: the constructor also takes `avatar_urls: AvatarUrls`. In `get_me`, inside the transaction and after the `None` check, `avatar_key = await PlayerRepository(session).avatar_key_of_login(user_id) if principal.is_child else profile.avatar_key`; then `avatar_url=self._avatar_urls.of(avatar_key)`.

`dependent_service.py`: the constructor takes `avatar_urls: AvatarUrls` after `clock`. `DependentView` gets a last field `avatar_url: str | None = field(default=None, repr=False)`, and `views(repo, profiles, avatar_urls)` fills it with `avatar_urls.of(p.avatar_key)`. Update every `views` call.

`bootstrap.py`: `build_container(settings, clock=None, email_sender=None, storage=None)`, `storage = storage or build_storage(settings)`, container fields `storage: ObjectStorage` and `avatars: AvatarService`, and pass one `AvatarUrls(storage, settings.download_url_ttl_seconds)` to `UserService` and `DependentService`. `main.py`: `create_app` takes `storage` as its fourth argument and passes it on.

`jobs/maintenance.py`, and add it to `DefaultWorker.functions`:

```python
@resilient
async def delete_stored_object(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await ctx["container"].storage.delete(payload["key"])
```

`schemas.py`:

```python
class AvatarUploadRequest(RequestModel):
    content_type: Literal["image/jpeg", "image/png", "image/webp"]
    size_bytes: int = Field(gt=0, le=5 * 1024 * 1024)


class UploadTicket(ResponseModel):
    upload_url: str
    method: Literal["PUT"] = "PUT"
    headers: dict[str, str]
    key: str
    expires_at: datetime


class UploadConfirmRequest(RequestModel):
    key: str = Field(min_length=1, max_length=512)
```

(`UploadTicketView.method` is then `Literal["PUT"]`.)

`me_routes.py`:

```python
# Not a child: only the parent changes a child's avatar, through /me/players/{id}/avatar.
AvatarOwner = Annotated[
    Principal,
    Depends(require(Caller.SUPER_ADMIN, Caller.TRAINER, Caller.COACH, Caller.PLAYER)),
]


@router.put(
    "/avatar",
    response_model=UploadTicket,
    summary="Start an avatar upload",
    responses=error_responses(401, 403, 422, 429),
)
async def start_avatar_upload(
    payload: AvatarUploadRequest, container: ContainerDep, principal: AvatarOwner
) -> UploadTicket:
    await container.limiter.check(
        container.settings.upload_limit, "upload", str(principal.user_id)
    )
    ticket = container.avatars.ticket(principal.user_id, **payload.model_dump())
    return UploadTicket.model_validate(ticket)


@router.post(
    "/avatar/confirm",
    response_model=MeResponse,
    summary="Finish an avatar upload",
    responses=error_responses(401, 403, 404, 422, 429, 502),
)
async def confirm_avatar(
    payload: UploadConfirmRequest, container: ContainerDep, principal: AvatarOwner
) -> MeResponse:
    await container.avatars.confirm(principal.user_id, payload.key)
    return MeResponse.model_validate(await container.users.get_me(principal.user_id))
```

`DependentResponse` gets `avatar_url: str | None`. `parent_routes.py`:

```python
@router.put(
    "/{profile_id}/avatar",
    response_model=UploadTicket,
    summary="Start an avatar upload for a dependent",
    responses=error_responses(401, 403, 404, 422, 429),
)
async def start_dependent_avatar_upload(
    profile_id: UUID, payload: AvatarUploadRequest, container: ContainerDep, scope: ParentScopeDep
) -> UploadTicket:
    await container.limiter.check(container.settings.upload_limit, "upload", str(scope.user_id))
    await container.dependents.get(scope.user_id, profile_id)  # 404 unless it is theirs
    ticket = container.avatars.ticket(scope.user_id, **payload.model_dump())
    return UploadTicket.model_validate(ticket)


@router.post(
    "/{profile_id}/avatar/confirm",
    response_model=DependentResponse,
    summary="Finish an avatar upload for a dependent",
    responses=error_responses(401, 403, 404, 422, 429, 502),
)
async def confirm_dependent_avatar(
    profile_id: UUID,
    payload: UploadConfirmRequest,
    container: ContainerDep,
    scope: ParentScopeDep,
) -> DependentResponse:
    await container.avatars.confirm(scope.user_id, payload.key, dependent_id=profile_id)
    return DependentResponse.model_validate(
        await container.dependents.get(scope.user_id, profile_id)
    )
```

**Step 4:** `uv run pytest tests/e2e/test_avatar.py tests/e2e/test_me.py tests/e2e/test_dependents.py tests/e2e/test_trainer_links.py tests/unit tests/integration/test_worker.py tests/integration/test_migrations.py`, then the checks.

Commit: `feat(identity): two-phase avatar upload`

---

## Task 5: Coach profile (FR-204)

**Files**
- Create: `app/services/coach_service.py`, `tests/e2e/test_coach_profile.py`
- Modify: `app/bootstrap.py`, `app/api/v1/identity/schemas.py`, `app/api/v1/identity/me_routes.py`

**Step 1: Tests**

```python
PROFILE = "/api/v1/me/coach-profile"


async def test_coach_reads_and_edits_the_coach_profile(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    headers = await sign_in(client, await create_coach(container, trainer.id))
    empty = (await client.get(PROFILE, headers=headers)).json()
    assert empty["trainer_id"] == str(trainer.id)
    assert (empty["bio"], empty["certifications"], empty["is_public"]) == (None, [], False)

    body = {"bio": "Ten years", "certifications": [" FIBA "], "is_public": True}
    response = await client.patch(PROFILE, json=body, headers=headers)
    assert response.status_code == 200, response.text
    cleared = (await client.patch(PROFILE, json={"bio": None}, headers=headers)).json()
    assert (cleared["bio"], cleared["certifications"], cleared["is_public"]) == (
        None, ["FIBA"], True,
    )


@pytest.mark.parametrize(
    "body",
    [
        {"certifications": None},
        {"certifications": [""]},
        {"certifications": ["a\u0000b"]},
        {"certifications": ["x"] * 21},
        {"is_public": None},
        {"bio": "x" * 2001},
        {"is_active": False},
        {"trainer_id": "00000000-0000-0000-0000-000000000000"},
    ],
)
async def test_coach_profile_refuses(
    client: httpx.AsyncClient, container: Container, body: dict[str, object]
) -> None:
    trainer = await create_trainer(container)
    headers = await sign_in(client, await create_coach(container, trainer.id))
    assert (await client.patch(PROFILE, json=body, headers=headers)).status_code == 422


async def test_coach_profile_access(client: httpx.AsyncClient, container: Container) -> None:
    trainer = await create_trainer(container)
    cases = [
        (await create_coach(container, trainer.id, active=False), 404),
        (await create_coach(container, trainer.id, verified=False), 403),
        (await create_user(container, Role.PLAYER), 403),
        (trainer, 403),
    ]
    for account, status in cases:
        headers = await sign_in(client, account)
        assert (await client.get(PROFILE, headers=headers)).status_code == status
        assert (await client.patch(PROFILE, json={}, headers=headers)).status_code == status
```

**Step 2: Implement.** `app/services/coach_service.py`:

```python
"""A coach's profile with their trainer."""


@dataclass(frozen=True)
class CoachProfileView:
    id: UUID
    trainer_id: UUID
    bio: str | None = field(repr=False)
    credentials: str | None = field(repr=False)
    certifications: list[str] = field(repr=False)
    is_public: bool
    is_active: bool
    joined_at: datetime


def _view(profile: CoachProfile) -> CoachProfileView:
    return CoachProfileView(
        profile.id,
        profile.trainer_id,
        profile.bio,
        profile.credentials,
        profile.certifications,
        profile.is_public,
        profile.is_active,
        profile.joined_at,
    )


class CoachService:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def own_profile(self, trainer_id: UUID, user_id: UUID) -> CoachProfileView:
        async with self._db.transaction() as session:
            return _view(await self._active(session, trainer_id, user_id))

    async def update_own(
        self, trainer_id: UUID, user_id: UUID, changes: Mapping[str, object]
    ) -> CoachProfileView:
        async with self._db.transaction() as session:
            profile = await self._active(session, trainer_id, user_id)
            for name, value in changes.items():
                setattr(profile, name, value)
            await session.flush()
            return _view(profile)

    async def _active(
        self, session: AsyncSession, trainer_id: UUID, user_id: UUID
    ) -> CoachProfile:
        profile = await PlayerRepository(session).active_coach_profile(user_id)
        if profile is None or profile.trainer_id != trainer_id:
            raise NotFoundError()
        return profile
```

Add `coaches: CoachService` to the container.

`schemas.py`. The `storable_text` validator does not look inside lists, so list items need their own check: give it a module function and use it in both places.

```python
def _storable(value: str) -> str:
    """PostgreSQL refuses NUL, and a lone surrogate cannot be encoded."""
    if any(c == "\x00" or "\ud800" <= c <= "\udfff" for c in value):
        raise ValueError("Contains characters that are not allowed")
    return value


Certification = Annotated[str, Field(min_length=1, max_length=200), AfterValidator(_storable)]


class CoachProfileOut(ResponseModel):
    id: UUID  # coach_profiles.id, the trainer-coach association
    trainer_id: UUID
    bio: str | None
    credentials: str | None
    certifications: list[str]
    is_public: bool
    is_active: bool
    joined_at: datetime


class CoachProfileUpdate(RequestModel):
    bio: str | None = Field(default=None, max_length=2000)
    credentials: str | None = Field(default=None, max_length=2000)
    certifications: list[Certification] | None = Field(default=None, max_length=20)
    is_public: bool | None = None

    @field_validator("certifications", "is_public")
    @classmethod
    def not_null(cls, value: object) -> object:  # runs only for supplied fields
        if value is None:
            raise ValueError("Cannot be null")
        return value
```

`me_routes.py`:

```python
@router.get(
    "/coach-profile",
    response_model=CoachProfileOut,
    summary="Own coach profile",
    responses=error_responses(401, 403, 404, 429),
)
async def get_coach_profile(container: ContainerDep, scope: CoachScopeDep) -> CoachProfileOut:
    view = await container.coaches.own_profile(scope.trainer_id, scope.coach_user_id)
    return CoachProfileOut.model_validate(view)


@router.patch(
    "/coach-profile",
    response_model=CoachProfileOut,
    summary="Edit own coach profile",
    responses=error_responses(401, 403, 404, 422, 429),
)
async def update_coach_profile(
    payload: CoachProfileUpdate, container: ContainerDep, scope: CoachScopeDep
) -> CoachProfileOut:
    view = await container.coaches.update_own(
        scope.trainer_id, scope.coach_user_id, payload.model_dump(exclude_unset=True)
    )
    return CoachProfileOut.model_validate(view)
```

**Step 3:** `uv run pytest tests/e2e/test_coach_profile.py tests/unit/test_route_access.py`, then the checks.

Commit: `feat(identity): coach profile`

---

## Task 6: `GET /trainer/coaches`

**Files**
- Create: `app/repositories/coach_repo.py`, `app/api/v1/identity/coach_routes.py`, `tests/e2e/test_trainer_coaches.py`
- Modify: `app/services/coach_service.py`, `app/api/v1/identity/schemas.py`, `app/main.py`, `tests/unit/test_personal_data_repr.py`

**Step 1: Tests**

```python
COACHES = "/api/v1/trainer/coaches"


async def test_trainer_lists_own_coaches_and_can_read_their_availability(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    coach = await create_coach(container, trainer.id)
    await create_coach(container, (await create_trainer(container)).id)
    former = await create_coach(container, trainer.id, active=False)
    headers = await sign_in(client, trainer)

    page = (await client.get(COACHES, headers=headers)).json()
    [item] = page["items"]
    assert (item["user_id"], item["email"]) == (str(coach.id), coach.email)
    assert (item["first_name"], item["last_name"], item["phone"]) == ("Test", "User", None)
    assert (page["has_more"], page["next_cursor"]) == (False, None)
    availability = await client.get(f"{COACHES}/{item['id']}/availability", headers=headers)
    assert availability.status_code == 200

    inactive = (await client.get(f"{COACHES}?is_active=false", headers=headers)).json()
    assert [i["user_id"] for i in inactive["items"]] == [str(former.id)]


async def test_coach_list_pages(client: httpx.AsyncClient, container: Container) -> None:
    trainer = await create_trainer(container)
    ids = [str((await create_coach(container, trainer.id)).id) for _ in range(3)]
    headers = await sign_in(client, trainer)
    first = (await client.get(f"{COACHES}?limit=2", headers=headers)).json()
    second = await client.get(f"{COACHES}?limit=2&cursor={first['next_cursor']}", headers=headers)
    seen = [i["user_id"] for i in first["items"] + second.json()["items"]]
    assert seen == ids
    assert first["has_more"] is True


async def test_coach_list_is_for_trainers(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    for account in (
        await create_coach(container, trainer.id),
        await create_user(container, Role.PLAYER),
        await create_user(container, Role.SUPER_ADMIN),
    ):
        response = await client.get(COACHES, headers=await sign_in(client, account))
        assert response.status_code == 403
```

In `test_personal_data_repr.py` add a `CoachSummaryView` with the existing secrets (name, phone, email).

**Step 2: Implement.** `app/repositories/coach_repo.py`:

```python
class CoachRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def page(
        self, trainer_id: UUID, *, is_active: bool, after: UUID | None, limit: int
    ) -> list[tuple[CoachProfile, Profile, str]]:
        """Each association with the coach's name and email."""
        query = (
            select(CoachProfile, Profile, User.email)
            .join(User, User.id == CoachProfile.user_id)
            .join(Profile, Profile.user_id == CoachProfile.user_id)
            .where(CoachProfile.trainer_id == trainer_id, CoachProfile.is_active == is_active)
        )
        if after is not None:
            query = query.where(CoachProfile.id > after)
        rows = await self._s.execute(query.order_by(CoachProfile.id).limit(limit + 1))
        return [(coach, profile, email) for coach, profile, email in rows.all()]
```

`coach_service.py`:

```python
@dataclass(frozen=True, kw_only=True)
class CoachSummaryView(CoachProfileView):
    user_id: UUID
    first_name: str = field(repr=False)
    last_name: str = field(repr=False)
    email: str = field(repr=False)
    phone: str | None = field(repr=False)

    async def list_coaches(
        self, trainer_id: UUID, *, is_active: bool, cursor: str | None, limit: int
    ) -> CursorPage[CoachSummaryView]:
        after = decode_cursor(cursor) if cursor else None
        async with self._db.transaction() as session:
            rows = await CoachRepository(session).page(
                trainer_id, is_active=is_active, after=after, limit=limit
            )
        page = paginate(rows, limit, lambda row: row[0].id)
        items = [
            CoachSummaryView(
                **asdict(_view(coach)),
                user_id=coach.user_id,
                first_name=profile.first_name,
                last_name=profile.last_name,
                email=email,
                phone=profile.phone,
            )
            for coach, profile, email in page.items
        ]
        return CursorPage(items, page.next_cursor, page.has_more)
```

`schemas.py`:

```python
class CoachFilter(PageParams):
    is_active: bool = True


class CoachSummary(CoachProfileOut):
    user_id: UUID
    first_name: str
    last_name: str
    email: str  # plain str on output, as in MeResponse
    phone: str | None
```

`coach_routes.py` (register it in `app/main.py`):

```python
router = APIRouter(prefix="/trainer/coaches", tags=["trainer"])


@router.get(
    "",
    response_model=Page[CoachSummary],
    summary="Own coaches",
    responses=error_responses(401, 403, 422, 429),
)
async def list_coaches(
    params: Annotated[CoachFilter, Query()], container: ContainerDep, scope: TrainerScopeDep
) -> Page[CoachSummary]:
    page = await container.coaches.list_coaches(scope.trainer_id, **params.model_dump())
    return Page[CoachSummary].model_validate(page)
```

**Step 3:** `uv run pytest tests/e2e/test_trainer_coaches.py tests/unit`, then the checks.

Commit: `feat(identity): list a trainer's coaches`

---

## Task 7: Specs and changelog

**Files:** `specs/api-designer-spec.md`, `specs/architect-architecture.md`, `tasks/TASK-001/requirements-analyst-requirements.md`, `CHANGELOG.md`, `DEVELOPMENT.md` (verify Task 3's section).

- API spec, own-account notes: record P1-P4, P6-P10; upload keys start with `uploads/`, confirm stores a copy under `avatars/`; `502 STORAGE_UNAVAILABLE` on confirm; A6 is built. Remove the "cannot learn a coach's id" line under "Not covered by any endpoint", and "An adult cannot edit their own player profile" becomes "... except the name, which follows `PATCH /me`". Add that `POST /trainer/coaches/{id}/deactivate` is not built yet.
- Architecture: in the availability notes, `tzdata` is now a dependency; add under security that confirm checks a copy and matches the first bytes to the content type, and that the local S3 server is versitygw.
- Requirements: tick slice 9.
- `CHANGELOG.md` under `[Unreleased]`: own profile editing, avatars, coach profiles, coach list.

Check `uv run pip-audit` and `uv run pytest --cov` (at least 85%).

Commit: `docs: slice 9 spec updates`

---

## For later slices

- **Erasure (slice 12):** delete the `avatars/` objects of `profiles.avatar_key` and `player_profiles.avatar_key` through `delete_stored_object`, clear both columns, and clear coach `bio`, `credentials`, `certifications`.
- **Cleanup of `avatars/` (slice 12, decided after review):** add a periodic job that deletes `avatars/` objects no row refers to. A failed confirm queues its copy for deletion, but a crash, or a deletion that fails all 5 attempts, still leaves a file that erasure cannot find.
- **Photo metadata:** kept as uploaded. Remove it before anyone except the owner and the parent can see avatars.
