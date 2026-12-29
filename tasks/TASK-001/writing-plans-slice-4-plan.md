# Slice 4: Trainer Provisioning and Account Recovery Implementation Plan

**Task:** TASK-001

> **For Claude:** Implement with the `coder` skill on branch `feature/task-001-accounts`, task by task.

**Goal:** Let a super admin create a trainer who sets a password from an emailed link, and let users verify their email, change their password, and recover a forgotten one (FR-101, FR-002).

**Architecture:** Routes call services; an email is queued through the existing outbox inside the transaction that calls for it. The worker job creates the one-time token, stores only its hash, and sends the link through an `EmailSender` port with an SMTP adapter. Every password change locks the user row, ends all sessions, and cancels outstanding password links.

**Tech Stack:** The existing stack (FastAPI 0.170, SQLAlchemy 2.0 async, PostgreSQL 16, Redis 7, ARQ, argon2-cffi, zxcvbn, limits, pytest). No new Python dependency and no migration: `one_time_tokens` came with slice 1. Mail uses `smtplib`; Mailpit is added to `compose.yaml` for local use.

**Sources:** [design](brainstorm-design.md), [requirements](requirements-analyst-requirements.md), [API spec](../../specs/api-designer-spec.md), [architecture](../../specs/architect-architecture.md), [Epic-01](../../Task/Epics/Epic-01_User_Management_Authentication_SPEC.md) (US-01.01, sections 8, 10, 12), [first plan](writing-plans-plan.md).

---

## Open product decisions

None of these blocks implementation: each has a default that the plan builds.

| # | Question | Default in this plan | Who decides |
|:---:|:---|:---|:---|
| D1 | Which email provider is used in production? | Any SMTP server, set with `UMS_SMTP_*`. A provider with only an HTTP API needs a second adapter | Deployment, client |
| D2 | What are the client application's page addresses? No client exists yet | `{UMS_APP_BASE_URL}/set-password`, `/reset-password`, `/verify-email`, each with `#token=...` | Client |
| D3 | Does setting a password from the invite satisfy "forced password change on first login" (Epic section 3)? | Yes. The trainer never receives a temporary password, so there is nothing to change at first login, and `must_change_password` is cleared | Client |
| D4 | Does a super admin need to resend an expired invite? No endpoint is specified | No. The trainer uses "forgot password", which also activates a pending account | Client |
| D5 | Does a password reset also prove the email address? | Yes, the account is marked verified: the link reached that address | Client |
| D6 | One endpoint for setup and reset tokens (API spec A5)? | Shared: `password-reset/confirm` | Client |
| D7 | Access tokens stay valid for up to 15 minutes after a password change or reset (API spec A3). Acceptable? | Yes. Refresh tokens are revoked at once | Client |
| D8 | Rate limits. Anyone can use up another person's 5 reset requests per hour | 5/hour per identifier (spec) and 10/min per IP (added); confirm and verify share 10/min per IP (added); password change 5/min and resend 5/hour per user (spec) | Client |
| D9 | Which emails are required at launch (Q-01.04)? Should a password change notify the owner? | Only the three link emails, plain text, English | Client |

## Choices made while planning

These differ from, or add to, the specs. Change them in review if they are wrong.

- **The worker creates the token.** Epic section 12 passes `setup_token_id` or `token_id` to the job, but only the hash is stored, so a job could not rebuild the link from an id. Payloads are `{"user_id": ...}`. A retried job sends a second valid link; using either one cancels the rest.
- **The setup token is accepted by `password-reset/confirm` only**, and only while the trainer is still `pending`.
- **`verify-email` accepts verification tokens only.** Email-change tokens arrive with `POST /me/email-change` (a later slice). That slice must also cancel outstanding verification and reset tokens when an address changes.
- **No first verification email is sent here.** Registration (slice 5) queues it with `queue_mail`. Until then `verify-email/resend` is the only sender.
- **Audit:** provisioning records `trainer.created`. Password changes and verification record `user.updated` with the changed field names, because Epic-07's action list is closed.
- **Failure behaviour:** the three public endpoints refuse requests (`503`) when Redis is down. Password change and resend need a token and stay open (architecture section 9).
- **Reset requests do one extra insert for a known address.** The answer is identical, and the timing difference of a single insert is accepted.
- **A mail outage longer than about 30 seconds drops the email** after five attempts and logs `job_dead_lettered`. The user asks again; an invited trainer uses "forgot password".
- **Test secrets are random.** Task 1 also replaces the two literals in `tests/support.py` and `tests/conftest.py`. They remain in git history.

## Before you start

- Work from the worktree root on `feature/task-001-accounts`. Phase 0 and slices 1-3 are already there.
- Start Docker Desktop, then `docker compose up -d --wait`. Task 1 adds the `mailpit` service; run the command again after it. Tests do not need Mailpit.
- `uv sync`. On a Windows console that is not UTF-8, `lint-imports` needs `PYTHONUTF8=1`.
- Before Task 1, `uv run pytest` shows **214 passed**.
- A "Modify" block is a unified diff against the file as the earlier tasks left it. Copy code as written.
- **Tests never contain a password or token literal.** Use `new_password()`, `PASSWORD`, or `secrets.token_urlsafe()`. GitGuardian scans every commit.

**How this plan was checked:** the tasks were built as commits in a copy of the branch, against PostgreSQL 16 and Redis 7 from `compose.yaml` on Windows. At each commit the full test suite, ruff, format, mypy, and the import contracts passed. Each task's tests failed before its code. Every code block below is generated from those commits. **Not run:** the Mailpit container, delivery through a real SMTP server, and CI on GitHub.

---

## Task 1: Email sender and random test secrets

Adds the `EmailSender` port, its SMTP adapter, the mail settings, and a local mail catcher. Also removes the password and JWT secret literals from the test support files.

**Files:**
- Modify: `app/core/config.py`
- Create: `app/integrations/smtp_email.py`
- Create: `app/services/ports/email_sender.py`
- Modify: `compose.yaml`
- Test: `tests/conftest.py`
- Test: `tests/support.py`
- Test: `tests/unit/test_smtp_email.py`

**Step 1: Write the failing tests**

**Modify `tests/conftest.py`** (written out, not as a diff, so that the old value is not repeated here)

Add `import secrets` under `import os`. In the `os.environ.setdefault("UMS_JWT_SECRET", ...)` line, replace the string literal with:

```python
secrets.token_urlsafe(48)
```

**Modify `tests/support.py`** (written out, not as a diff, so that the old value is not repeated here)

Add `import secrets` under `import asyncio`. Replace the `PASSWORD = ...` line with:

```python
def new_password() -> str:
    """Random on every call, so no credential is ever written into the repository."""
    return secrets.token_urlsafe(24)


PASSWORD = new_password()
```

**Create `tests/unit/test_smtp_email.py`**

```python
import secrets
import smtplib
from email.message import EmailMessage
from typing import Any, ClassVar

import pytest

from app.core.config import Settings
from app.integrations.smtp_email import SmtpEmailSender
from app.services.ports.email_sender import Email, EmailDeliveryError


class FakeSMTP:
    instances: ClassVar[list["FakeSMTP"]] = []
    failure: ClassVar[Exception | None] = None

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.address, self.timeout = (host, port), timeout
        self.calls: list[str] = []
        self.sent: list[EmailMessage] = []
        FakeSMTP.instances.append(self)

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *args: object) -> None:
        self.calls.append("quit")

    def starttls(self, *, context: Any) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append("login")

    def send_message(self, message: EmailMessage) -> None:
        if FakeSMTP.failure:
            raise FakeSMTP.failure
        self.sent.append(message)


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSMTP.instances, FakeSMTP.failure = [], None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)


MESSAGE = Email(to="ann@example.com", subject="Hello", body="Body text\n")


async def test_sends_a_plain_text_message() -> None:
    await SmtpEmailSender("localhost", 1025, "no-reply@example.com").send(MESSAGE)
    [server] = FakeSMTP.instances
    [sent] = server.sent
    assert server.address == ("localhost", 1025)
    assert server.calls == ["quit"]
    assert (sent["From"], sent["To"], sent["Subject"]) == (
        "no-reply@example.com",
        "ann@example.com",
        "Hello",
    )
    assert sent.get_content() == "Body text\n"


async def test_encrypts_before_signing_in() -> None:
    sender = SmtpEmailSender(
        "mail.example.com",
        587,
        "no-reply@example.com",
        starttls=True,
        username="mailer",
        password=secrets.token_urlsafe(16),
    )
    await sender.send(MESSAGE)
    assert FakeSMTP.instances[0].calls == ["starttls", "login", "quit"]


async def test_a_failure_does_not_carry_the_address() -> None:
    FakeSMTP.failure = smtplib.SMTPRecipientsRefused({MESSAGE.to: (550, b"no such user")})
    with pytest.raises(EmailDeliveryError) as err:
        await SmtpEmailSender("localhost", 1025, "no-reply@example.com").send(MESSAGE)
    assert str(err.value) == "SMTPRecipientsRefused"
    assert err.value.__cause__ is None
    assert err.value.__suppress_context__


def test_an_email_keeps_its_contents_out_of_repr() -> None:
    assert MESSAGE.to not in repr(MESSAGE)
    assert MESSAGE.body not in repr(MESSAGE)


def settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"jwt_secret": secrets.token_urlsafe(48), **overrides}
    return Settings(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
def test_a_local_mail_server_needs_no_encryption(host: str) -> None:
    assert settings(smtp_host=host).smtp_starttls is False


def test_a_remote_mail_server_requires_encryption() -> None:
    with pytest.raises(ValueError, match="UMS_SMTP_STARTTLS"):
        settings(smtp_host="mail.example.com")
    assert settings(smtp_host="mail.example.com", smtp_starttls=True).smtp_starttls
```

**Step 2: Run them to see them fail**

Run: `uv run pytest -q tests/unit/test_smtp_email.py`

Expected: a collection error, `ModuleNotFoundError: No module named 'app.integrations.smtp_email'`

**Step 3: Implement**

**Modify `app/core/config.py`**

```diff
--- a/app/core/config.py
+++ b/app/core/config.py
@@ -1,8 +1,10 @@
 from functools import lru_cache
 
-from pydantic import Field, SecretStr
+from pydantic import Field, SecretStr, model_validator
 from pydantic_settings import BaseSettings, SettingsConfigDict
 
+LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
+
 
 class Settings(BaseSettings):
     """Read from the process environment only. No env file is loaded."""
@@ -26,6 +28,22 @@ class Settings(BaseSettings):
     login_limit_per_identifier: str = "5/minute"
     default_limit: str = "300/minute"
 
+    # Where emailed links point. The client application serves those pages.
+    app_base_url: str = "http://localhost:3000"
+    email_from: str = "no-reply@ums.localhost"
+    smtp_host: str = "localhost"
+    smtp_port: int = 1025
+    smtp_starttls: bool = False
+    smtp_username: str | None = None
+    smtp_password: SecretStr | None = None
+
+    @model_validator(mode="after")
+    def encrypted_mail_unless_local(self) -> "Settings":
+        """Emails carry one-time links, which must not cross a network in clear text."""
+        if self.smtp_host not in LOCAL_HOSTS and not self.smtp_starttls:
+            raise ValueError("UMS_SMTP_STARTTLS must be true for a remote SMTP server")
+        return self
+
 
 @lru_cache
 def get_settings() -> Settings:
```

**Create `app/integrations/smtp_email.py`**

```python
"""The only module that imports `smtplib`."""

import asyncio
import smtplib
import ssl
from email.message import EmailMessage

from app.services.ports.email_sender import Email, EmailDeliveryError


class SmtpEmailSender:
    def __init__(
        self,
        host: str,
        port: int,
        from_address: str,
        *,
        starttls: bool = False,
        username: str | None = None,
        password: str | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._host, self._port, self._from = host, port, from_address
        self._starttls, self._username, self._password = starttls, username, password
        self._timeout = timeout_seconds

    async def send(self, email: Email) -> None:
        try:
            await asyncio.to_thread(self._send, email)
        except OSError as err:  # smtplib.SMTPException is a subclass
            raise EmailDeliveryError(type(err).__name__) from None

    def _send(self, email: Email) -> None:
        message = EmailMessage()
        message["From"] = self._from
        message["To"] = email.to
        message["Subject"] = email.subject
        message.set_content(email.body)
        with smtplib.SMTP(self._host, self._port, timeout=self._timeout) as server:
            if self._starttls:
                server.starttls(context=ssl.create_default_context())
            if self._username and self._password:
                server.login(self._username, self._password)
            server.send_message(message)
```

**Create `app/services/ports/email_sender.py`**

```python
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Email:
    # Out of repr: the address is personal data and the body holds a one-time link.
    to: str = field(repr=False)
    subject: str
    body: str = field(repr=False)


class EmailDeliveryError(Exception):
    """Carries the failure's type name only: provider errors quote the recipient."""


class EmailSender(Protocol):
    async def send(self, email: Email) -> None:
        """Raise `EmailDeliveryError` when the message was not accepted."""
        ...
```

**Modify `compose.yaml`**

```diff
--- a/compose.yaml
+++ b/compose.yaml
@@ -10,6 +10,10 @@ services:
       test: ["CMD-SHELL", "pg_isready -U postgres -d ums_test"]
       interval: 2s
       retries: 30
+  mailpit:
+    # Catches all local mail. Read it at http://localhost:8025.
+    image: axllent/mailpit:v1.21
+    ports: ["127.0.0.1:1025:1025", "[::1]:1025:1025", "127.0.0.1:8025:8025", "[::1]:8025:8025"]
   redis:
     image: redis:7
     ports: ["127.0.0.1:6380:6379", "[::1]:6380:6379"]
```

**Step 4: Run the tests and the checks**

Run: `uv run pytest -q tests/unit/test_smtp_email.py`

Expected: **8 passed** (222 in the full suite)

Then: `uv run ruff check . && uv run ruff format --check . && uv run mypy app tests scripts && uv run lint-imports`
Expected: all pass, 5 contracts kept.

**Step 5: Commit**

```bash
git add app/core/config.py app/integrations/smtp_email.py app/services/ports/email_sender.py compose.yaml tests/conftest.py tests/support.py tests/unit/test_smtp_email.py
git commit -m "feat(email): SMTP email sender; generate test secrets at random"
```

---

## Task 2: One-time links sent by worker jobs

`queue_mail` writes an outbox row. The job checks that the account can still use the link, stores the token hash, commits, then sends. `create_app` and `build_container` take an `email_sender` so tests can capture mail.

**Files:**
- Modify: `app/bootstrap.py`
- Modify: `app/core/enums.py`
- Create: `app/jobs/emails.py`
- Modify: `app/main.py`
- Modify: `app/repositories/identity_repo.py`
- Create: `app/services/account_mail.py`
- Modify: `app/worker.py`
- Test: `tests/fakes.py`
- Test: `tests/fixtures_app.py`
- Test: `tests/integration/test_account_mail.py`
- Test: `tests/jobs.py`

**Step 1: Write the failing tests**

**Create `tests/fakes.py`**

```python
import re

from app.services.ports.email_sender import Email, EmailDeliveryError

TOKEN_IN_LINK = re.compile(r"#token=([A-Za-z0-9_-]+)")


class FakeEmailSender:
    def __init__(self) -> None:
        self.sent: list[Email] = []
        self.failing = False

    async def send(self, email: Email) -> None:
        if self.failing:
            raise EmailDeliveryError("SMTPServerDisconnected")
        self.sent.append(email)


def token_in(email: Email) -> str:
    match = TOKEN_IN_LINK.search(email.body)
    assert match, "the email has no link"
    return match.group(1)
```

**Modify `tests/fixtures_app.py`**

```diff
--- a/tests/fixtures_app.py
+++ b/tests/fixtures_app.py
@@ -8,14 +8,20 @@ import pytest
 from app.bootstrap import Container, build_container
 from app.core.config import Settings
 from app.main import create_app
+from tests.fakes import FakeEmailSender
 from tests.support import FakeClock
 
 
+@pytest.fixture
+def mailbox() -> FakeEmailSender:
+    return FakeEmailSender()
+
+
 @pytest.fixture
 async def app_client(
-    settings: Settings, clean: None, clock: FakeClock
+    settings: Settings, clean: None, clock: FakeClock, mailbox: FakeEmailSender
 ) -> AsyncIterator[tuple[httpx.AsyncClient, Container]]:
-    app = create_app(settings, clock)
+    app = create_app(settings, clock, mailbox)
     container: Container = app.state.container
     await container.redis.flushdb()
     transport = httpx.ASGITransport(app=app)
@@ -36,9 +42,9 @@ def container(app_client: tuple[httpx.AsyncClient, Container]) -> Container:
 
 @pytest.fixture
 async def bare_container(
-    settings: Settings, clean: None, clock: FakeClock
+    settings: Settings, clean: None, clock: FakeClock, mailbox: FakeEmailSender
 ) -> AsyncIterator[Container]:
-    container = build_container(settings, clock)
+    container = build_container(settings, clock, mailbox)
     await container.redis.flushdb()
     yield container
     await container.aclose()
```

**Create `tests/integration/test_account_mail.py`**

```python
from datetime import timedelta

import pytest
from arq import Retry, Worker
from sqlalchemy import select

from app.bootstrap import Container
from app.core.enums import OneTimeTokenKind, Role, UserStatus
from app.db.outbox import QueueName
from app.integrations.arq_queue import queue_key
from app.jobs import emails
from app.models.identity import OneTimeToken
from app.services.account_mail import JOB_FOR_KIND, queue_mail
from app.services.ports.email_sender import EmailDeliveryError
from app.worker import REDIS_SETTINGS, DefaultWorker
from tests.factories import Account, create_trainer, create_user
from tests.fakes import FakeEmailSender, token_in
from tests.jobs import queued_jobs, run_email_jobs
from tests.support import FakeClock


async def stored_tokens(container: Container) -> list[OneTimeToken]:
    async with container.db.transaction() as session:
        return list(await session.scalars(select(OneTimeToken)))


async def queue(container: Container, kind: OneTimeTokenKind, account: Account) -> None:
    async with container.db.transaction() as session:
        await queue_mail(session, kind, account.id)


@pytest.mark.parametrize(
    ("kind", "path", "lifetime"),
    [
        (OneTimeTokenKind.PASSWORD_RESET, "/reset-password", timedelta(hours=1)),
        (OneTimeTokenKind.EMAIL_VERIFICATION, "/verify-email", timedelta(hours=24)),
    ],
)
async def test_the_job_emails_a_link_and_stores_only_the_hash(
    bare_container: Container,
    mailbox: FakeEmailSender,
    clock: FakeClock,
    kind: OneTimeTokenKind,
    path: str,
    lifetime: timedelta,
) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    await queue(bare_container, kind, account)
    assert await queued_jobs(bare_container) == [(JOB_FOR_KIND[kind], {"user_id": str(account.id)})]

    await run_email_jobs(bare_container)

    [email] = mailbox.sent
    [row] = await stored_tokens(bare_container)
    token = token_in(email)
    assert email.to == account.email
    assert f"{bare_container.settings.app_base_url}{path}#token={token}" in email.body
    assert row.token_hash != token
    assert (row.kind, row.consumed_at) == (kind.value, None)
    assert row.expires_at == clock.now() + lifetime


async def test_a_setup_link_goes_only_to_a_pending_trainer(
    bare_container: Container, mailbox: FakeEmailSender
) -> None:
    pending = await create_trainer(bare_container, status=UserStatus.PENDING)
    for account in (pending, await create_trainer(bare_container)):
        await queue(bare_container, OneTimeTokenKind.TRAINER_SETUP, account)
    await run_email_jobs(bare_container)
    assert [email.to for email in mailbox.sent] == [pending.email]
    assert "/set-password#token=" in mailbox.sent[0].body


@pytest.mark.parametrize("status", [UserStatus.INACTIVE, UserStatus.DELETED, UserStatus.PENDING])
async def test_nothing_is_sent_to_an_account_that_cannot_use_it(
    bare_container: Container, mailbox: FakeEmailSender, status: UserStatus
) -> None:
    account = await create_user(bare_container, Role.PLAYER, status=status)
    for kind in (OneTimeTokenKind.PASSWORD_RESET, OneTimeTokenKind.EMAIL_VERIFICATION):
        await queue(bare_container, kind, account)
    await run_email_jobs(bare_container)
    assert mailbox.sent == []
    assert await stored_tokens(bare_container) == []


async def test_a_failed_delivery_is_retried(
    bare_container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    payload = {"user_id": str(account.id)}
    ctx = {"container": bare_container, "job_try": 1}
    mailbox.failing = True
    with pytest.raises(Retry) as retry:
        await emails.send_password_reset(ctx, payload)
    assert isinstance(retry.value.__cause__, EmailDeliveryError)
    mailbox.failing = False
    await emails.send_password_reset(ctx, payload)
    assert len(mailbox.sent) == 1


async def test_a_queued_email_travels_through_the_relay_and_the_worker(
    bare_container: Container, mailbox: FakeEmailSender, clock: FakeClock
) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    await queue(bare_container, OneTimeTokenKind.PASSWORD_RESET, account)
    clock.advance(seconds=5)  # the outbox row is stamped by the database clock
    assert await bare_container.relay.relay() == 1
    worker = Worker(
        functions=DefaultWorker.functions,
        queue_name=queue_key(QueueName.DEFAULT),
        redis_settings=REDIS_SETTINGS,
        burst=True,
        handle_signals=False,
        poll_delay=0.05,
        ctx={"container": bare_container},
    )
    try:
        await worker.main()
    finally:
        # Not `worker.close()`: with signal handling off it sends SIGUSR1, which Windows lacks.
        await worker.pool.aclose(close_connection_pool=True)
    assert [email.to for email in mailbox.sent] == [account.email]
```

**Create `tests/jobs.py`**

```python
"""Run what the services queued, without a worker process."""

from sqlalchemy import select

from app.bootstrap import Container
from app.jobs import emails
from app.models.system import OutboxJob


async def queued_jobs(container: Container) -> list[tuple[str, dict[str, str]]]:
    async with container.db.transaction() as session:
        rows = await session.scalars(
            select(OutboxJob).where(OutboxJob.dispatched_at.is_(None)).order_by(OutboxJob.id)
        )
        return [(row.job_name, row.payload) for row in rows]


async def run_email_jobs(container: Container) -> None:
    async with container.db.transaction() as session:
        rows = await session.scalars(
            select(OutboxJob).where(OutboxJob.dispatched_at.is_(None)).order_by(OutboxJob.id)
        )
        jobs = []
        for row in rows:
            row.dispatched_at = container.clock.now()
            jobs.append((row.job_name, row.payload))
    for name, payload in jobs:
        await getattr(emails, name)({"container": container, "job_try": 1}, payload)
```

**Step 2: Run them to see them fail**

Run: `uv run pytest -q tests/integration/test_account_mail.py`

Expected: a collection error, `ImportError: cannot import name 'OneTimeTokenKind'`

**Step 3: Implement**

**Modify `app/bootstrap.py`**

```diff
--- a/app/bootstrap.py
+++ b/app/bootstrap.py
@@ -13,12 +13,15 @@ from app.core.security import Passwords, TokenCodec
 from app.db.engine import create_engine
 from app.db.unit_of_work import Database
 from app.integrations.arq_queue import ArqJobQueue
+from app.integrations.smtp_email import SmtpEmailSender
+from app.services.account_mail import AccountMail
 from app.services.audit_partitions import AuditPartitions
 from app.services.audit_service import AuditService
 from app.services.auth_service import AuthService
 from app.services.feature_flag_service import FeatureFlagService
 from app.services.idempotency import IdempotencyGuard
 from app.services.outbox_relay import OutboxRelay
+from app.services.ports.email_sender import EmailSender
 from app.services.user_service import UserService
 
 
@@ -34,6 +37,7 @@ class Container:
     audit: AuditService
     auth: AuthService
     users: UserService
+    mail: AccountMail
     feature_flags: FeatureFlagService
     idempotency: IdempotencyGuard
     relay: OutboxRelay
@@ -53,7 +57,21 @@ class Container:
                     self.passwords.close()
 
 
-def build_container(settings: Settings, clock: Clock | None = None) -> Container:
+def _smtp_sender(settings: Settings) -> EmailSender:
+    password = settings.smtp_password
+    return SmtpEmailSender(
+        settings.smtp_host,
+        settings.smtp_port,
+        settings.email_from,
+        starttls=settings.smtp_starttls,
+        username=settings.smtp_username,
+        password=password.get_secret_value() if password else None,
+    )
+
+
+def build_container(
+    settings: Settings, clock: Clock | None = None, email_sender: EmailSender | None = None
+) -> Container:
     clock = clock or SystemClock()
     engine = create_engine(settings)
     db = Database(engine)
@@ -77,6 +95,9 @@ def build_container(settings: Settings, clock: Clock | None = None) -> Container
         audit=audit,
         auth=AuthService(db, passwords, tokens, audit, clock, settings.refresh_token_ttl_days),
         users=UserService(db, passwords, audit),
+        mail=AccountMail(
+            db, tokens, email_sender or _smtp_sender(settings), clock, settings.app_base_url
+        ),
         feature_flags=FeatureFlagService(db, redis),
         idempotency=IdempotencyGuard(db, clock),
         relay=OutboxRelay(db, ArqJobQueue(redis), clock),
```

**Modify `app/core/enums.py`**

```diff
--- a/app/core/enums.py
+++ b/app/core/enums.py
@@ -22,6 +22,15 @@ class Gender(StrEnum):
     UNDISCLOSED = "undisclosed"
 
 
+class OneTimeTokenKind(StrEnum):
+    """Matches the check constraint on `one_time_tokens.kind`."""
+
+    EMAIL_VERIFICATION = "email_verification"
+    PASSWORD_RESET = "password_reset"  # noqa: S105
+    TRAINER_SETUP = "trainer_setup"
+    EMAIL_CHANGE = "email_change"
+
+
 class LinkSource(StrEnum):
     SHARE_LINK = "share_link"
     EVENT_REGISTRATION = "event_registration"
```

**Create `app/jobs/emails.py`**

```python
"""Delivery is at-least-once: a repeated job sends a second, equally valid link."""

from typing import Any
from uuid import UUID

from app.core.enums import OneTimeTokenKind
from app.jobs.retry import resilient


async def _send(ctx: dict[str, Any], kind: OneTimeTokenKind, payload: dict[str, str]) -> None:
    await ctx["container"].mail.send(kind, UUID(payload["user_id"]))


@resilient
async def send_trainer_invite(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await _send(ctx, OneTimeTokenKind.TRAINER_SETUP, payload)


@resilient
async def send_password_reset(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await _send(ctx, OneTimeTokenKind.PASSWORD_RESET, payload)


@resilient
async def send_verification_email(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await _send(ctx, OneTimeTokenKind.EMAIL_VERIFICATION, payload)
```

**Modify `app/main.py`**

```diff
--- a/app/main.py
+++ b/app/main.py
@@ -11,6 +11,7 @@ from app.bootstrap import build_container
 from app.core.clock import Clock
 from app.core.config import Settings, get_settings
 from app.core.logging import configure_logging
+from app.services.ports.email_sender import EmailSender
 
 
 def api_router() -> APIRouter:
@@ -21,10 +22,14 @@ def api_router() -> APIRouter:
     return router
 
 
-def create_app(settings: Settings | None = None, clock: Clock | None = None) -> FastAPI:
+def create_app(
+    settings: Settings | None = None,
+    clock: Clock | None = None,
+    email_sender: EmailSender | None = None,
+) -> FastAPI:
     """Run with `uvicorn --factory app.main:create_app --no-access-log`."""
     configure_logging()
-    container = build_container(settings or get_settings(), clock)
+    container = build_container(settings or get_settings(), clock, email_sender)
 
     @asynccontextmanager
     async def lifespan(_: FastAPI) -> AsyncIterator[None]:
```

**Modify `app/repositories/identity_repo.py`**

```diff
--- a/app/repositories/identity_repo.py
+++ b/app/repositories/identity_repo.py
@@ -132,7 +132,7 @@ class IdentityRepository:
         )
         return list(rows)
 
-    def add(self, entity: User | Profile | RefreshToken) -> None:
+    def add(self, entity: User | Profile | TrainerProfile | RefreshToken | OneTimeToken) -> None:
         self._s.add(entity)
 
     async def flush(self) -> None:
```

**Create `app/services/account_mail.py`**

```python
"""One-time links sent by email: trainer setup, password reset, and email verification.

Only a token's hash is stored, so the job that sends the email is also the one that creates the
token. The queued payload carries a user id and nothing else.
"""

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.enums import OneTimeTokenKind, Role, UserStatus
from app.core.security import TokenCodec
from app.db.outbox import QueueName, add_job
from app.db.unit_of_work import Database
from app.models.identity import OneTimeToken, User
from app.repositories.identity_repo import IdentityRepository
from app.services.ports.email_sender import Email, EmailSender


@dataclass(frozen=True)
class _Template:
    job: str
    lifetime: timedelta
    path: str
    subject: str
    action: str


TEMPLATES = {
    OneTimeTokenKind.TRAINER_SETUP: _Template(
        "send_trainer_invite",
        timedelta(hours=24),
        "set-password",
        "Set up your trainer account",
        "set your password and activate your account",
    ),
    OneTimeTokenKind.PASSWORD_RESET: _Template(
        "send_password_reset",
        timedelta(hours=1),
        "reset-password",
        "Reset your password",
        "choose a new password",
    ),
    OneTimeTokenKind.EMAIL_VERIFICATION: _Template(
        "send_verification_email",
        timedelta(hours=24),
        "verify-email",
        "Confirm your email address",
        "confirm your email address",
    ),
}
JOB_FOR_KIND = {kind: template.job for kind, template in TEMPLATES.items()}


def can_set_password(user: User) -> bool:
    """A provisioned trainer is pending until the first password is set."""
    return user.status is UserStatus.ACTIVE or is_awaiting_setup(user)


def is_awaiting_setup(user: User) -> bool:
    return user.status is UserStatus.PENDING and user.role is Role.TRAINER


def _still_wanted(user: User, kind: OneTimeTokenKind) -> bool:
    """The account may have changed since the job was queued."""
    if kind is OneTimeTokenKind.TRAINER_SETUP:
        return is_awaiting_setup(user)
    if kind is OneTimeTokenKind.PASSWORD_RESET:
        return can_set_password(user)
    return user.status is UserStatus.ACTIVE and not user.is_email_verified


async def queue_mail(session: AsyncSession, kind: OneTimeTokenKind, user_id: UUID) -> None:
    """Call inside the transaction of the change that calls for the email."""
    await add_job(session, QueueName.DEFAULT, JOB_FOR_KIND[kind], {"user_id": str(user_id)})


class AccountMail:
    def __init__(
        self, db: Database, tokens: TokenCodec, sender: EmailSender, clock: Clock, base_url: str
    ) -> None:
        self._db, self._tokens, self._sender, self._clock = db, tokens, sender, clock
        self._base_url = base_url.rstrip("/")

    async def send(self, kind: OneTimeTokenKind, user_id: UUID) -> None:
        """A retry issues a fresh token. Earlier ones stay valid until one of them is used."""
        template = TEMPLATES[kind]
        token = self._tokens.new_opaque_token()
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            user = await repo.get_user(user_id)
            if user is None or user.email is None or not _still_wanted(user, kind):
                return
            repo.add(
                OneTimeToken(
                    user_id=user.id,
                    kind=kind.value,
                    token_hash=self._tokens.hash_token(token),
                    expires_at=self._clock.now() + template.lifetime,
                )
            )
        # After the commit: no network call inside a transaction, and the link must work on arrival.
        # The token travels in the fragment, which browsers never send to a server.
        link = f"{self._base_url}/{template.path}#token={token}"
        hours = int(template.lifetime.total_seconds() // 3600)
        await self._sender.send(
            Email(
                to=user.email,
                subject=template.subject,
                body=(
                    f"Open this link to {template.action}:\n\n{link}\n\n"
                    f"It works once and expires in {hours} h. "
                    "If you did not expect this email, ignore it.\n"
                ),
            )
        )
```

**Modify `app/worker.py`**

```diff
--- a/app/worker.py
+++ b/app/worker.py
@@ -11,7 +11,7 @@ from app.core.config import get_settings
 from app.core.logging import configure_logging
 from app.db.outbox import QueueName
 from app.integrations.arq_queue import queue_key
-from app.jobs import maintenance
+from app.jobs import emails, maintenance
 from app.jobs.retry import JOB_TIMEOUT_SECONDS, MAX_TRIES
 
 
@@ -49,7 +49,11 @@ class DefaultWorker:
     on_shutdown = shutdown
     max_tries = MAX_TRIES
     job_timeout = JOB_TIMEOUT_SECONDS
-    functions: ClassVar[list[Any]] = []
+    functions: ClassVar[list[Any]] = [
+        emails.send_trainer_invite,
+        emails.send_password_reset,
+        emails.send_verification_email,
+    ]
     cron_jobs: ClassVar[list[Any]] = [
         # Daily and at start-up rather than monthly: idempotent, and a missed run cannot hurt.
         cron(maintenance.create_audit_partitions, hour=1, minute=0, run_at_startup=True),
```

**Step 4: Run the tests and the checks**

Run: `uv run pytest -q tests/integration/test_account_mail.py`

Expected: **8 passed** (230 in the full suite)

Then: `uv run ruff check . && uv run ruff format --check . && uv run mypy app tests scripts && uv run lint-imports`
Expected: all pass, 5 contracts kept.

**Step 5: Commit**

```bash
git add app/bootstrap.py app/core/enums.py app/jobs/emails.py app/main.py app/repositories/identity_repo.py app/services/account_mail.py app/worker.py tests/fakes.py tests/fixtures_app.py tests/integration/test_account_mail.py tests/jobs.py
git commit -m "feat(identity): one-time email links sent by worker jobs"
```

---

## Task 3: Trainer provisioning

`POST /api/v1/admin/users/trainers` (US-01.01). The user, profile, trainer profile, audit row, and invite job commit together. The unique constraints decide between `EMAIL_TAKEN` and `SLUG_TAKEN`; there is no pre-check.

**Files:**
- Create: `app/api/v1/identity/admin_routes.py`
- Modify: `app/api/v1/identity/schemas.py`
- Modify: `app/core/security.py`
- Modify: `app/main.py`
- Modify: `app/services/user_service.py`
- Test: `tests/e2e/test_provisioning.py`

**Step 1: Write the failing tests**

**Create `tests/e2e/test_provisioning.py`**

```python
import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import func, select

from app.bootstrap import Container
from app.core.enums import Role, UserStatus
from app.models.admin import AuditAction, AuditLog
from app.models.identity import Profile, TrainerProfile, User
from tests.factories import create_coach, create_trainer, create_user, sign_in
from tests.jobs import queued_jobs

TRAINERS = "/api/v1/admin/users/trainers"


def request_body(**overrides: object) -> dict[str, object]:
    unique = uuid.uuid4().hex
    body: dict[str, object] = {
        "email": f"{unique}@example.com",
        "first_name": "Bob",
        "last_name": "Ray",
        "business_name": "Hoops",
        "slug": f"hoops-{unique}",
    }
    return body | overrides


async def admin_headers(client: httpx.AsyncClient, container: Container) -> dict[str, str]:
    return await sign_in(client, await create_user(container, Role.SUPER_ADMIN))


async def count(container: Container, model: type) -> int:
    async with container.db.transaction() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_a_super_admin_provisions_a_pending_trainer(
    client: httpx.AsyncClient, container: Container
) -> None:
    headers = await admin_headers(client, container)
    body = request_body(phone="+15550100200")

    response = await client.post(TRAINERS, json=body, headers=headers)

    assert response.status_code == 201, response.text
    created = response.json()
    assert created == {
        "id": created["id"],
        "email": body["email"],
        "business_name": "Hoops",
        "slug": body["slug"],
        "status": "pending",
    }
    trainer_id = uuid.UUID(created["id"])
    async with container.db.transaction() as session:
        user = await session.get(User, trainer_id)
        profile = await session.get(Profile, trainer_id)
        trainer = await session.get(TrainerProfile, trainer_id)
        [audit] = await session.scalars(
            select(AuditLog).where(AuditLog.action == AuditAction.TRAINER_CREATED)
        )
    assert user is not None and profile is not None and trainer is not None
    assert (user.role, user.status) == (Role.TRAINER, UserStatus.PENDING)
    assert user.must_change_password and not user.is_email_verified
    assert profile.phone == "+15550100200"
    assert (audit.subject_id, audit.trainer_id) == (trainer_id, trainer_id)
    assert await queued_jobs(container) == [("send_trainer_invite", {"user_id": str(trainer_id)})]


@pytest.mark.parametrize(("duplicated", "code"), [("email", "EMAIL_TAKEN"), ("slug", "SLUG_TAKEN")])
async def test_a_duplicate_leaves_no_rows(
    client: httpx.AsyncClient, container: Container, duplicated: str, code: str
) -> None:
    headers = await admin_headers(client, container)
    first = request_body()
    assert (await client.post(TRAINERS, json=first, headers=headers)).status_code == 201
    before = [await count(container, model) for model in (User, Profile, TrainerProfile)]
    value = str(first[duplicated]).upper() if duplicated == "email" else first[duplicated]

    response = await client.post(
        TRAINERS, json=request_body(**{duplicated: value}), headers=headers
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code
    assert [await count(container, m) for m in (User, Profile, TrainerProfile)] == before
    assert len(await queued_jobs(container)) == 1


async def test_parallel_requests_for_one_email_create_one_trainer(
    client: httpx.AsyncClient, container: Container
) -> None:
    headers = await admin_headers(client, container)
    email = f"{uuid.uuid4().hex}@example.com"
    responses = await asyncio.gather(
        *(client.post(TRAINERS, json=request_body(email=email), headers=headers) for _ in range(5))
    )
    assert sorted(r.status_code for r in responses) == [201, 409, 409, 409, 409]
    assert await count(container, TrainerProfile) == 1


async def test_only_a_super_admin_may_provision(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    accounts = [
        trainer,
        await create_coach(container, trainer.id),
        await create_user(container, Role.PLAYER),
    ]
    for account in accounts:
        headers = await sign_in(client, account)
        response = await client.post(TRAINERS, json=request_body(), headers=headers)
        assert response.status_code == 403, account
    assert (await client.post(TRAINERS, json=request_body())).status_code == 401


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("email", "not-an-email"),
        ("slug", "Has Spaces"),
        ("phone", "0100"),
        ("business_name", ""),
        ("role", "super_admin"),
    ],
)
async def test_invalid_input_is_rejected(
    client: httpx.AsyncClient, container: Container, field: str, value: str
) -> None:
    headers = await admin_headers(client, container)
    response = await client.post(TRAINERS, json=request_body(**{field: value}), headers=headers)
    assert response.status_code == 422
    assert response.json()["error"]["details"]["fields"][0]["field"] == field
```

**Step 2: Run them to see them fail**

Run: `uv run pytest -q tests/e2e/test_provisioning.py`

Expected: failures with `404`: the route does not exist

**Step 3: Implement**

**Create `app/api/v1/identity/admin_routes.py`**

```python
from fastapi import APIRouter

from app.api.deps import ContainerDep, SuperAdminScopeDep
from app.api.errors import error_responses
from app.api.v1.identity.schemas import TrainerProvisionRequest, TrainerProvisionResponse

router = APIRouter(prefix="/admin/users", tags=["admin-users"])


@router.post(
    "/trainers",
    status_code=201,
    response_model=TrainerProvisionResponse,
    summary="Create a trainer account and send the setup link",
    responses=error_responses(401, 403, 409, 422, 429),
)
async def provision_trainer(
    payload: TrainerProvisionRequest, container: ContainerDep, scope: SuperAdminScopeDep
) -> TrainerProvisionResponse:
    view = await container.users.provision_trainer(scope.admin_id, **payload.model_dump())
    return TrainerProvisionResponse.model_validate(view)
```

**Modify `app/api/v1/identity/schemas.py`**

```diff
--- a/app/api/v1/identity/schemas.py
+++ b/app/api/v1/identity/schemas.py
@@ -1,7 +1,7 @@
 from typing import Annotated, Literal
 from uuid import UUID
 
-from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
+from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator
 
 from app.core.enums import Role, UserStatus
 
@@ -35,6 +35,29 @@ class RefreshRequest(RequestModel):
     refresh_token: str = Field(min_length=20, max_length=200)
 
 
+Email = Annotated[EmailStr, Field(max_length=254)]
+Name = Annotated[str, Field(min_length=1, max_length=100)]
+Phone = Annotated[str, Field(pattern=r"^\+[1-9]\d{6,14}$")]
+Slug = Annotated[str, Field(min_length=3, max_length=63, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
+
+
+class TrainerProvisionRequest(RequestModel):
+    email: Email
+    first_name: Name
+    last_name: Name
+    phone: Phone | None = None
+    business_name: str = Field(min_length=1, max_length=200)
+    slug: Slug
+
+
+class TrainerProvisionResponse(ResponseModel):
+    id: UUID
+    email: str  # plain str on output, as in MeResponse
+    business_name: str
+    slug: str
+    status: UserStatus
+
+
 class TokenPair(ResponseModel):
     access_token: str
     refresh_token: str
```

**Modify `app/core/security.py`**

```diff
--- a/app/core/security.py
+++ b/app/core/security.py
@@ -40,6 +40,10 @@ class Passwords:
         loop = asyncio.get_running_loop()
         return await loop.run_in_executor(self._hash_pool, self._argon.hash, password)
 
+    async def unusable_hash(self) -> str:
+        """For an account that must set a password before it can sign in."""
+        return await self.hash(secrets.token_urlsafe(32))
+
     async def verify(self, password_hash: str | None, password: str) -> bool:
         """A missing hash still costs one verification, so unknown accounts take as long."""
         loop = asyncio.get_running_loop()
```

**Modify `app/main.py`**

```diff
--- a/app/main.py
+++ b/app/main.py
@@ -6,7 +6,7 @@ from fastapi import APIRouter, FastAPI
 from app.api.errors import register_error_handlers
 from app.api.middleware import RequestContextMiddleware
 from app.api.v1 import health
-from app.api.v1.identity import auth_routes, me_routes
+from app.api.v1.identity import admin_routes, auth_routes, me_routes
 from app.bootstrap import build_container
 from app.core.clock import Clock
 from app.core.config import Settings, get_settings
@@ -19,6 +19,7 @@ def api_router() -> APIRouter:
     router.include_router(health.router)
     router.include_router(auth_routes.router)
     router.include_router(me_routes.router)
+    router.include_router(admin_routes.router)
     return router
 
 
```

**Modify `app/services/user_service.py`**

```diff
--- a/app/services/user_service.py
+++ b/app/services/user_service.py
@@ -3,14 +3,15 @@ from uuid import UUID
 
 from sqlalchemy.exc import IntegrityError
 
-from app.core.enums import Role, UserStatus
+from app.core.enums import OneTimeTokenKind, Role, UserStatus
 from app.core.errors import ConflictError, NotFoundError
 from app.core.ids import new_id
 from app.core.security import Passwords
 from app.db.unit_of_work import Database
 from app.models.admin import AuditAction
-from app.models.identity import Profile, User
+from app.models.identity import Profile, TrainerProfile, User
 from app.repositories.identity_repo import IdentityRepository
+from app.services.account_mail import queue_mail
 from app.services.audit_service import AuditService
 
 
@@ -40,6 +41,19 @@ class MeView:
     profile: ProfileView
 
 
+@dataclass(frozen=True)
+class TrainerView:
+    id: UUID
+    email: str
+    business_name: str
+    slug: str
+    status: UserStatus
+
+
+def _violated_constraint(err: IntegrityError) -> str | None:
+    return getattr(getattr(err.orig, "__cause__", None), "constraint_name", None)
+
+
 class UserService:
     def __init__(self, db: Database, passwords: Passwords, audit: AuditService) -> None:
         self._db, self._passwords, self._audit = db, passwords, audit
@@ -74,6 +88,61 @@ class UserService:
             ),
         )
 
+    async def provision_trainer(
+        self,
+        admin_id: UUID,
+        *,
+        email: str,
+        first_name: str,
+        last_name: str,
+        phone: str | None,
+        business_name: str,
+        slug: str,
+    ) -> TrainerView:
+        """The account, both profiles, the audit row, and the invite commit together."""
+        # Outside the transaction: hashing must not hold a database connection.
+        password_hash = await self._passwords.unusable_hash()
+        user_id = new_id()
+        async with self._db.transaction() as session:
+            repo = IdentityRepository(session)
+            repo.add(
+                User(
+                    id=user_id,
+                    email=email,
+                    password_hash=password_hash,
+                    role=Role.TRAINER,
+                    status=UserStatus.PENDING,
+                    must_change_password=True,
+                )
+            )
+            # The unique constraints decide, so two parallel requests cannot both succeed.
+            try:
+                await repo.flush()
+                repo.add(
+                    Profile(
+                        user_id=user_id, first_name=first_name, last_name=last_name, phone=phone
+                    )
+                )
+                repo.add(TrainerProfile(user_id=user_id, business_name=business_name, slug=slug))
+                await repo.flush()
+            except IntegrityError as err:
+                constraint = _violated_constraint(err)
+                if constraint == "uq_users_email":
+                    raise ConflictError("EMAIL_TAKEN", "Email is already registered") from err
+                if constraint == "uq_trainer_profiles_slug":
+                    raise ConflictError("SLUG_TAKEN", "Slug is already in use") from err
+                raise
+            await self._audit.record(
+                action=AuditAction.TRAINER_CREATED,
+                actor_user_id=admin_id,
+                subject_type="user",
+                subject_id=user_id,
+                trainer_id=user_id,
+                details={"role": Role.TRAINER.value},
+            )
+            await queue_mail(session, OneTimeTokenKind.TRAINER_SETUP, user_id)
+        return TrainerView(user_id, email, business_name, slug, UserStatus.PENDING)
+
     async def create_super_admin(
         self, *, email: str, password: str, first_name: str, last_name: str
     ) -> UUID:
```

**Step 4: Run the tests and the checks**

Run: `uv run pytest -q tests/e2e/test_provisioning.py`

Expected: **10 passed** (240 in the full suite)

Then: `uv run ruff check . && uv run ruff format --check . && uv run mypy app tests scripts && uv run lint-imports`
Expected: all pass, 5 contracts kept.

**Step 5: Commit**

```bash
git add app/api/v1/identity/admin_routes.py app/api/v1/identity/schemas.py app/core/security.py app/main.py app/services/user_service.py tests/e2e/test_provisioning.py
git commit -m "feat(identity): super admin provisions a trainer"
```

---

## Task 4: Forgot and reset password, and trainer setup

`password-reset/request` always answers `202`. `password-reset/confirm` serves both reset and setup links. The token is checked before any hashing, then checked again under the user row lock. `revoke_user_sessions` takes each token family lock so that a concurrent refresh cannot leave a live token.

**Files:**
- Modify: `app/api/v1/identity/auth_routes.py`
- Modify: `app/api/v1/identity/schemas.py`
- Modify: `app/bootstrap.py`
- Modify: `app/core/config.py`
- Modify: `app/repositories/identity_repo.py`
- Create: `app/services/credentials.py`
- Create: `app/services/recovery_service.py`
- Test: `tests/e2e/test_password_recovery.py`

**Step 1: Write the failing tests**

**Create `tests/e2e/test_password_recovery.py`**

```python
import asyncio
import contextvars
import secrets
import uuid

import httpx
import pytest
from sqlalchemy import select

from app.bootstrap import Container
from app.core.enums import OneTimeTokenKind, Role, UserStatus
from app.models.admin import AuditAction, AuditLog
from app.models.identity import OneTimeToken, User
from app.services.auth_service import ClientInfo
from tests.factories import Account, create_trainer, create_user, sign_in
from tests.fakes import FakeEmailSender, token_in
from tests.jobs import queued_jobs, run_email_jobs
from tests.support import PASSWORD, FakeClock, new_password, silent_redis

REQUEST = "/api/v1/auth/password-reset/request"
CONFIRM = "/api/v1/auth/password-reset/confirm"
LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"


def code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


def confirm_body(token: str, password: str) -> dict[str, str]:
    return {"token": token, "new_password": password}


async def login(client: httpx.AsyncClient, account: Account, password: str) -> httpx.Response:
    return await client.post(LOGIN, json={"identifier": account.email, "password": password})


async def emailed_token(
    client: httpx.AsyncClient,
    container: Container,
    mailbox: FakeEmailSender,
    account: Account,
) -> str:
    response = await client.post(REQUEST, json={"identifier": account.email})
    assert response.status_code == 202
    await run_email_jobs(container)
    return token_in(mailbox.sent[-1])


async def get_user(container: Container, account: Account) -> User:
    async with container.db.transaction() as session:
        user = await session.get(User, account.id)
    assert user is not None
    return user


async def test_reset_replaces_the_password_and_ends_every_session(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    sessions = [(await login(client, account, PASSWORD)).json()["tokens"] for _ in range(2)]
    token = await emailed_token(client, container, mailbox, account)
    password = new_password()

    response = await client.post(CONFIRM, json=confirm_body(token, password))

    assert response.status_code == 204, response.text
    assert (await login(client, account, PASSWORD)).status_code == 401
    assert (await login(client, account, password)).status_code == 200
    for tokens in sessions:
        refreshed = await client.post(REFRESH, json={"refresh_token": tokens["refresh_token"]})
        assert refreshed.status_code == 401
    user = await get_user(container, account)
    assert user.is_email_verified and not user.must_change_password
    async with container.db.transaction() as session:
        [audit] = await session.scalars(
            select(AuditLog).where(AuditLog.action == AuditAction.USER_UPDATED)
        )
    assert audit.details == {"changed": ["password"], "via": "password_reset"}


async def test_the_answer_does_not_reveal_whether_an_account_exists(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER)
    await create_user(container, Role.PLAYER, username="sam_10")
    inactive = await create_user(container, Role.PLAYER, status=UserStatus.INACTIVE)
    identifiers = [account.email, "nobody@example.com", "sam_10", inactive.email]

    responses = [await client.post(REQUEST, json={"identifier": i}) for i in identifiers]

    assert {(r.status_code, r.content) for r in responses} == {(202, b"")}
    assert await queued_jobs(container) == [("send_password_reset", {"user_id": str(account.id)})]


async def test_a_token_works_once(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(client, container, mailbox, account)
    assert (await client.post(CONFIRM, json=confirm_body(token, new_password()))).status_code == 204
    again = await client.post(CONFIRM, json=confirm_body(token, new_password()))
    assert (again.status_code, code(again)) == (422, "INVALID_TOKEN")


async def test_parallel_confirms_change_the_password_once(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(client, container, mailbox, account)
    responses = await asyncio.gather(
        *(client.post(CONFIRM, json=confirm_body(token, new_password())) for _ in range(5))
    )
    assert sorted(r.status_code for r in responses) == [204, 422, 422, 422, 422]


async def test_using_one_link_cancels_the_others(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    first = await emailed_token(client, container, mailbox, account)
    second = await emailed_token(client, container, mailbox, account)
    assert (
        await client.post(CONFIRM, json=confirm_body(second, new_password()))
    ).status_code == 204
    stale = await client.post(CONFIRM, json=confirm_body(first, new_password()))
    assert code(stale) == "INVALID_TOKEN"


async def test_an_expired_or_unknown_token_is_refused(
    client: httpx.AsyncClient,
    container: Container,
    mailbox: FakeEmailSender,
    clock: FakeClock,
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(client, container, mailbox, account)
    clock.advance(hours=1)
    for value in (token, secrets.token_urlsafe(32)):
        response = await client.post(CONFIRM, json=confirm_body(value, new_password()))
        assert (response.status_code, code(response)) == (422, "INVALID_TOKEN")
    assert (await login(client, account, PASSWORD)).status_code == 200


async def test_a_weak_password_keeps_the_token_usable(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(client, container, mailbox, account)
    for weak in (secrets.token_hex(4), secrets.choice("abcdefgh") * 16):
        response = await client.post(CONFIRM, json=confirm_body(token, weak))
        assert (response.status_code, code(response)) == (422, "WEAK_PASSWORD")
        assert weak not in response.text
    assert (await client.post(CONFIRM, json=confirm_body(token, new_password()))).status_code == 204


async def test_a_verification_token_cannot_set_a_password(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    await container.mail.send(OneTimeTokenKind.EMAIL_VERIFICATION, account.id)
    token = token_in(mailbox.sent[-1])
    response = await client.post(CONFIRM, json=confirm_body(token, new_password()))
    assert code(response) == "INVALID_TOKEN"


async def test_a_deactivated_account_cannot_use_its_token(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(client, container, mailbox, account)
    async with container.db.transaction() as session:
        user = await session.get_one(User, account.id)
        user.status = UserStatus.INACTIVE
    response = await client.post(CONFIRM, json=confirm_body(token, new_password()))
    assert code(response) == "INVALID_TOKEN"


async def test_a_provisioned_trainer_sets_a_password_from_the_invite(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    admin = await sign_in(client, await create_user(container, Role.SUPER_ADMIN))
    email = f"{uuid.uuid4().hex}@example.com"
    created = await client.post(
        "/api/v1/admin/users/trainers",
        json={
            "email": email,
            "first_name": "Bob",
            "last_name": "Ray",
            "business_name": "Hoops",
            "slug": f"hoops-{uuid.uuid4().hex}",
        },
        headers=admin,
    )
    assert created.status_code == 201
    await run_email_jobs(container)
    password = new_password()

    response = await client.post(CONFIRM, json=confirm_body(token_in(mailbox.sent[-1]), password))

    assert response.status_code == 204, response.text
    signed_in = await client.post(LOGIN, json={"identifier": email, "password": password})
    assert signed_in.status_code == 200
    user = signed_in.json()["user"]
    assert (user["status"], user["is_email_verified"], user["must_change_password"]) == (
        "active",
        True,
        False,
    )
    assert user["trainer_id"] == created.json()["id"]


async def test_a_trainer_whose_invite_expired_uses_reset(
    client: httpx.AsyncClient,
    container: Container,
    mailbox: FakeEmailSender,
    clock: FakeClock,
) -> None:
    trainer = await create_trainer(container, status=UserStatus.PENDING, must_change_password=True)
    await container.mail.send(OneTimeTokenKind.TRAINER_SETUP, trainer.id)
    invite = token_in(mailbox.sent[-1])
    clock.advance(hours=24)
    expired = await client.post(CONFIRM, json=confirm_body(invite, new_password()))
    assert code(expired) == "INVALID_TOKEN"

    token = await emailed_token(client, container, mailbox, trainer)
    assert (await client.post(CONFIRM, json=confirm_body(token, new_password()))).status_code == 204
    assert (await get_user(container, trainer)).status is UserStatus.ACTIVE


async def test_a_reset_racing_a_rotation_leaves_no_live_session(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    """The rotation's new token is not committed yet when the reset starts revoking."""
    account = await create_user(container, Role.PLAYER)
    auth = container.auth
    client_info = ClientInfo()
    first = (await auth.login(account.email or "", PASSWORD, client_info)).tokens.refresh_token
    token = await emailed_token(client, container, mailbox, account)
    async with container.db.transaction():
        second = (await auth.refresh(first, client_info)).refresh_token
        # An empty context, so the reset gets a transaction of its own.
        reset = asyncio.create_task(
            container.recovery.confirm_password_reset(token, new_password(), client_info),
            context=contextvars.Context(),
        )
        await asyncio.sleep(1.5)
        assert not reset.done()
    await reset
    response = await client.post(REFRESH, json={"refresh_token": second})
    assert response.status_code == 401


async def test_tokens_are_stored_hashed_and_marked_used(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(client, container, mailbox, account)
    await client.post(CONFIRM, json=confirm_body(token, new_password()))
    async with container.db.transaction() as session:
        [row] = await session.scalars(select(OneTimeToken))
    assert row.token_hash != token
    assert row.consumed_at is not None


async def test_requests_are_limited_per_identifier(client: httpx.AsyncClient) -> None:
    body = {"identifier": "who@example.com"}
    statuses = [(await client.post(REQUEST, json=body)).status_code for _ in range(6)]
    assert statuses == [202] * 5 + [429]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (REQUEST, {"identifier": "who@example.com"}),
        (CONFIRM, {"token": secrets.token_urlsafe(32), "new_password": new_password()}),
    ],
)
async def test_public_writes_are_refused_without_the_limiter(
    client: httpx.AsyncClient,
    container: Container,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    body: dict[str, str],
) -> None:
    async with silent_redis() as url:
        limiter = type(container.limiter)(url, timeout_seconds=0.2)
        monkeypatch.setattr(container, "limiter", limiter)
        try:
            response = await client.post(path, json=body)
        finally:
            await limiter.aclose()
    assert response.status_code == 503
```

**Step 2: Run them to see them fail**

Run: `uv run pytest -q tests/e2e/test_password_recovery.py`

Expected: failures with `404`: the routes do not exist

**Step 3: Implement**

**Modify `app/api/v1/identity/auth_routes.py`**

```diff
--- a/app/api/v1/identity/auth_routes.py
+++ b/app/api/v1/identity/auth_routes.py
@@ -1,6 +1,6 @@
 from typing import Annotated
 
-from fastapi import APIRouter, Depends
+from fastapi import APIRouter, Depends, Response
 
 from app.api.deps import ANYONE, ClientDep, ContainerDep, public, require
 from app.api.errors import error_responses
@@ -8,6 +8,8 @@ from app.api.v1.identity.schemas import (
     AuthResponse,
     LoginRequest,
     MeResponse,
+    PasswordResetConfirm,
+    PasswordResetRequest,
     RefreshRequest,
     TokenPair,
 )
@@ -29,6 +31,30 @@ async def limit_login(payload: LoginRequest, container: ContainerDep, client: Cl
     )
 
 
+async def limit_reset_request(
+    payload: PasswordResetRequest, container: ContainerDep, client: ClientDep
+) -> None:
+    settings = container.settings
+    await container.limiter.check(
+        settings.reset_limit_per_ip, "reset-ip", client.ip or "unknown", fail_closed=True
+    )
+    await container.limiter.check(
+        settings.reset_limit_per_identifier,
+        "reset-id",
+        payload.identifier.lower(),
+        fail_closed=True,
+    )
+
+
+async def limit_token_use(container: ContainerDep, client: ClientDep) -> None:
+    await container.limiter.check(
+        container.settings.token_use_limit_per_ip,
+        "one-time-token-ip",
+        client.ip or "unknown",
+        fail_closed=True,
+    )
+
+
 @router.post(
     "/login",
     response_model=AuthResponse,
@@ -69,3 +95,33 @@ async def logout(
     principal: Annotated[Principal, Depends(require(*ANYONE, allow_password_change=True))],
 ) -> None:
     await container.auth.logout(principal.user_id, payload.refresh_token)
+
+
+@router.post(
+    "/password-reset/request",
+    status_code=202,
+    response_class=Response,  # no body at all, not `null`
+    summary="Email a password reset link, if the account has one to send to",
+    responses=error_responses(422, 429, 503),
+    dependencies=[Depends(public(limited=False)), Depends(limit_reset_request)],
+)
+async def request_password_reset(
+    payload: PasswordResetRequest, container: ContainerDep
+) -> Response:
+    await container.recovery.request_password_reset(payload.identifier)
+    return Response(status_code=202)
+
+
+@router.post(
+    "/password-reset/confirm",
+    status_code=204,
+    summary="Set a new password with a reset or trainer setup link",
+    responses=error_responses(422, 429, 503),
+    dependencies=[Depends(public(limited=False)), Depends(limit_token_use)],
+)
+async def confirm_password_reset(
+    payload: PasswordResetConfirm, container: ContainerDep, client: ClientDep
+) -> None:
+    await container.recovery.confirm_password_reset(
+        payload.token, payload.new_password.get_secret_value(), client
+    )
```

**Modify `app/api/v1/identity/schemas.py`**

```diff
--- a/app/api/v1/identity/schemas.py
+++ b/app/api/v1/identity/schemas.py
@@ -58,6 +58,19 @@ class TrainerProvisionResponse(ResponseModel):
     status: UserStatus
 
 
+# Opaque: only its hash is ever looked up.
+OneTimeTokenValue = Annotated[str, Field(min_length=20, max_length=200)]
+
+
+class PasswordResetRequest(RequestModel):
+    identifier: str = Field(min_length=3, max_length=254, description="Email or username")
+
+
+class PasswordResetConfirm(RequestModel):
+    token: OneTimeTokenValue
+    new_password: SuppliedPassword
+
+
 class TokenPair(ResponseModel):
     access_token: str
     refresh_token: str
```

**Modify `app/bootstrap.py`**

```diff
--- a/app/bootstrap.py
+++ b/app/bootstrap.py
@@ -22,6 +22,7 @@ from app.services.feature_flag_service import FeatureFlagService
 from app.services.idempotency import IdempotencyGuard
 from app.services.outbox_relay import OutboxRelay
 from app.services.ports.email_sender import EmailSender
+from app.services.recovery_service import RecoveryService
 from app.services.user_service import UserService
 
 
@@ -38,6 +39,7 @@ class Container:
     auth: AuthService
     users: UserService
     mail: AccountMail
+    recovery: RecoveryService
     feature_flags: FeatureFlagService
     idempotency: IdempotencyGuard
     relay: OutboxRelay
@@ -98,6 +100,7 @@ def build_container(
         mail=AccountMail(
             db, tokens, email_sender or _smtp_sender(settings), clock, settings.app_base_url
         ),
+        recovery=RecoveryService(db, passwords, tokens, audit, clock),
         feature_flags=FeatureFlagService(db, redis),
         idempotency=IdempotencyGuard(db, clock),
         relay=OutboxRelay(db, ArqJobQueue(redis), clock),
```

**Modify `app/core/config.py`**

```diff
--- a/app/core/config.py
+++ b/app/core/config.py
@@ -26,6 +26,9 @@ class Settings(BaseSettings):
 
     login_limit_per_ip: str = "10/minute"
     login_limit_per_identifier: str = "5/minute"
+    reset_limit_per_ip: str = "10/minute"
+    reset_limit_per_identifier: str = "5/hour"
+    token_use_limit_per_ip: str = "10/minute"  # noqa: S105
     default_limit: str = "300/minute"
 
     # Where emailed links point. The client application serves those pages.
```

**Modify `app/repositories/identity_repo.py`**

```diff
--- a/app/repositories/identity_repo.py
+++ b/app/repositories/identity_repo.py
@@ -1,3 +1,4 @@
+from collections.abc import Collection
 from dataclasses import dataclass
 from datetime import datetime
 from uuid import UUID
@@ -6,7 +7,7 @@ from sqlalchemy import delete, exists, func, or_, select, update
 from sqlalchemy.ext.asyncio import AsyncSession
 from sqlalchemy.orm import aliased
 
-from app.core.enums import LinkStatus, Role, UserStatus
+from app.core.enums import LinkStatus, OneTimeTokenKind, Role, UserStatus
 from app.models.identity import (
     CoachProfile,
     OneTimeToken,
@@ -169,6 +170,49 @@ class IdentityRepository:
         )
         return len(revoked.all())
 
+    async def revoke_user_sessions(self, user_id: UUID, at: datetime) -> None:
+        """Takes each family lock first, so a rotation in flight cannot leave a live token."""
+        families = await self._s.scalars(
+            select(RefreshToken.family_id)
+            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
+            .distinct()
+            .order_by(RefreshToken.family_id)  # one order for all callers: no deadlock
+        )
+        for family_id in families.all():
+            await self.lock_family(family_id)
+        await self._s.execute(
+            update(RefreshToken)
+            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
+            .values(revoked_at=at)
+        )
+
+    async def get_one_time_token(self, token_hash: str) -> OneTimeToken | None:
+        return await self._s.scalar(
+            select(OneTimeToken).where(OneTimeToken.token_hash == token_hash)
+        )
+
+    async def lock_one_time_token(self, token_hash: str) -> OneTimeToken | None:
+        """Reads the row again, even if this session has seen it before."""
+        return await self._s.scalar(
+            select(OneTimeToken)
+            .where(OneTimeToken.token_hash == token_hash)
+            .with_for_update()
+            .execution_options(populate_existing=True)
+        )
+
+    async def consume_one_time_tokens(
+        self, user_id: UUID, kinds: Collection[OneTimeTokenKind], at: datetime
+    ) -> None:
+        await self._s.execute(
+            update(OneTimeToken)
+            .where(
+                OneTimeToken.user_id == user_id,
+                OneTimeToken.kind.in_([kind.value for kind in kinds]),
+                OneTimeToken.consumed_at.is_(None),
+            )
+            .values(consumed_at=at)
+        )
+
     async def purge_tokens(self, expired_before: datetime) -> None:
         await self._s.execute(delete(RefreshToken).where(RefreshToken.expires_at < expired_before))
         await self._s.execute(delete(OneTimeToken).where(OneTimeToken.expires_at < expired_before))
```

**Create `app/services/credentials.py`**

```python
"""What every password change does, whether the caller signed in or holds an emailed link."""

from datetime import datetime

from app.core.enums import OneTimeTokenKind
from app.models.identity import Profile, User
from app.repositories.identity_repo import IdentityRepository

PASSWORD_TOKEN_KINDS = (OneTimeTokenKind.PASSWORD_RESET, OneTimeTokenKind.TRAINER_SETUP)


def password_inputs(user: User, profile: Profile) -> list[str]:
    """Words the strength check treats as guessable."""
    return [value for value in (user.email, user.username) if value] + [
        profile.first_name,
        profile.last_name,
    ]


async def replace_password(
    repo: IdentityRepository, user: User, password_hash: str, at: datetime
) -> None:
    """The caller holds the user row lock, so no login can slip in with the old password."""
    user.password_hash = password_hash
    user.must_change_password = False
    await repo.flush()  # the row changes before sessions are revoked
    await repo.revoke_user_sessions(user.id, at)
    await repo.consume_one_time_tokens(user.id, PASSWORD_TOKEN_KINDS, at)
```

**Create `app/services/recovery_service.py`**

```python
"""Password reset, trainer setup, and email verification. None of these needs a session."""

from uuid import UUID

from app.core.clock import Clock
from app.core.enums import OneTimeTokenKind, UserStatus
from app.core.errors import UnprocessableError
from app.core.security import Passwords, TokenCodec
from app.db.unit_of_work import Database
from app.models.admin import AuditAction
from app.models.identity import OneTimeToken
from app.repositories.identity_repo import IdentityRepository
from app.services.account_mail import can_set_password, is_awaiting_setup, queue_mail
from app.services.audit_service import AuditService
from app.services.auth_service import ClientInfo
from app.services.credentials import PASSWORD_TOKEN_KINDS, password_inputs, replace_password


def _invalid_token() -> UnprocessableError:
    return UnprocessableError("INVALID_TOKEN", "This link is invalid or has expired")


class RecoveryService:
    def __init__(
        self,
        db: Database,
        passwords: Passwords,
        tokens: TokenCodec,
        audit: AuditService,
        clock: Clock,
    ) -> None:
        self._db = db
        self._passwords = passwords
        self._tokens = tokens
        self._audit = audit
        self._clock = clock

    async def request_password_reset(self, identifier: str) -> None:
        """Silent whether or not anything is sent. Usernames have no address to send to."""
        if "@" not in identifier:
            return
        async with self._db.transaction() as session:
            user = await IdentityRepository(session).get_user_by_identifier(identifier)
            if user is not None and can_set_password(user):
                await queue_mail(session, OneTimeTokenKind.PASSWORD_RESET, user.id)

    async def confirm_password_reset(
        self, token: str, new_password: str, client: ClientInfo
    ) -> None:
        """Also completes trainer setup."""
        token_hash = self._tokens.hash_token(token)
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            row = await repo.get_one_time_token(token_hash)
            if row is None or not self._is_live(row, PASSWORD_TOKEN_KINDS):
                raise _invalid_token()
            user = await repo.get_user(row.user_id)
            profile = await repo.get_profile(row.user_id)
        if user is None or profile is None or not can_set_password(user):
            raise _invalid_token()
        # After the token check, so that guesses cost no hashing; outside the transaction.
        await self._passwords.validate_new(new_password, password_inputs(user, profile))
        password_hash = await self._passwords.hash(new_password)

        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            user = await repo.lock_user(user.id)
            row = await repo.lock_one_time_token(token_hash)
            if (
                user is None
                or row is None
                or not self._is_live(row, PASSWORD_TOKEN_KINDS)
                or not can_set_password(user)
            ):
                raise _invalid_token()
            if is_awaiting_setup(user):
                user.status = UserStatus.ACTIVE
            user.is_email_verified = True  # the link reached this address
            await replace_password(repo, user, password_hash, self._clock.now())
            await self._record_change(user.id, ["password"], row.kind, client)

    def _is_live(self, row: OneTimeToken, kinds: tuple[OneTimeTokenKind, ...]) -> bool:
        return row.kind in kinds and row.consumed_at is None and row.expires_at > self._clock.now()

    async def _record_change(
        self, user_id: UUID, changed: list[str], via: str, client: ClientInfo
    ) -> None:
        await self._audit.record(
            action=AuditAction.USER_UPDATED,
            actor_user_id=user_id,
            subject_type="user",
            subject_id=user_id,
            details={"changed": changed, "via": via},
            ip_hash=self._tokens.pseudonymise(client.ip),
        )
```

**Step 4: Run the tests and the checks**

Run: `uv run pytest -q tests/e2e/test_password_recovery.py`

Expected: **16 passed** (256 in the full suite)

Then: `uv run ruff check . && uv run ruff format --check . && uv run mypy app tests scripts && uv run lint-imports`
Expected: all pass, 5 contracts kept.

**Step 5: Commit**

```bash
git add app/api/v1/identity/auth_routes.py app/api/v1/identity/schemas.py app/bootstrap.py app/core/config.py app/repositories/identity_repo.py app/services/credentials.py app/services/recovery_service.py tests/e2e/test_password_recovery.py
git commit -m "feat(identity): forgot and reset password, and trainer setup"
```

---

## Task 5: Password change

`POST /api/v1/auth/password-change`, allowed while a change is still required. It ends every session and returns a new token pair.

**Files:**
- Modify: `app/api/v1/identity/auth_routes.py`
- Modify: `app/api/v1/identity/schemas.py`
- Modify: `app/core/config.py`
- Modify: `app/services/auth_service.py`
- Test: `tests/e2e/test_password_change.py`

**Step 1: Write the failing tests**

**Create `tests/e2e/test_password_change.py`**

```python
import secrets

import httpx
import pytest
from sqlalchemy import select

from app.bootstrap import Container
from app.core.enums import OneTimeTokenKind, Role
from app.models.admin import AuditAction, AuditLog
from tests.factories import Account, create_player_profile, create_user, sign_in
from tests.fakes import FakeEmailSender, token_in
from tests.support import PASSWORD, new_password

CHANGE = "/api/v1/auth/password-change"
LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"


def code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


def change_body(current: str, new: str) -> dict[str, str]:
    return {"current_password": current, "new_password": new}


async def tokens_for(client: httpx.AsyncClient, account: Account) -> dict[str, str]:
    response = await client.post(
        LOGIN, json={"identifier": account.email or account.username, "password": PASSWORD}
    )
    tokens: dict[str, str] = response.json()["tokens"]
    return tokens


async def refresh_status(client: httpx.AsyncClient, tokens: dict[str, str]) -> int:
    body = {"refresh_token": tokens["refresh_token"]}
    return (await client.post(REFRESH, json=body)).status_code


async def test_change_returns_a_new_pair_and_ends_the_other_sessions(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER)
    current, other = await tokens_for(client, account), await tokens_for(client, account)
    headers = {"Authorization": f"Bearer {current['access_token']}"}
    password = new_password()

    response = await client.post(CHANGE, json=change_body(PASSWORD, password), headers=headers)

    assert response.status_code == 200, response.text
    assert await refresh_status(client, current) == 401
    assert await refresh_status(client, other) == 401
    assert await refresh_status(client, response.json()) == 200
    signed_in = await client.post(LOGIN, json={"identifier": account.email, "password": password})
    assert signed_in.status_code == 200
    async with container.db.transaction() as session:
        [audit] = await session.scalars(
            select(AuditLog).where(AuditLog.action == AuditAction.USER_UPDATED)
        )
    assert audit.details == {"changed": ["password"], "via": "password_change"}


async def test_a_forced_change_opens_the_rest_of_the_api(
    client: httpx.AsyncClient, container: Container
) -> None:
    admin = await create_user(container, Role.SUPER_ADMIN, must_change_password=True)
    headers = await sign_in(client, admin)
    trainers = "/api/v1/admin/users/trainers"
    blocked = await client.post(trainers, json={}, headers=headers)
    assert code(blocked) == "PASSWORD_CHANGE_REQUIRED"

    changed = await client.post(CHANGE, json=change_body(PASSWORD, new_password()), headers=headers)

    fresh = {"Authorization": f"Bearer {changed.json()['access_token']}"}
    assert (await client.post(trainers, json={}, headers=fresh)).status_code == 422
    assert (await client.get("/api/v1/me", headers=fresh)).json()["must_change_password"] is False


async def test_a_child_may_change_its_password(
    client: httpx.AsyncClient, container: Container
) -> None:
    parent = await create_user(container, Role.PLAYER)
    child = await create_user(container, Role.PLAYER, username=f"kid_{secrets.token_hex(4)}")
    await create_player_profile(container, parent.id, login_id=child.id, dependent=True)
    headers = await sign_in(client, child)
    response = await client.post(
        CHANGE, json=change_body(PASSWORD, new_password()), headers=headers
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("current", "new", "expected"),
    [
        (new_password(), new_password(), "INVALID_CURRENT_PASSWORD"),
        (PASSWORD, PASSWORD, "PASSWORD_UNCHANGED"),
        (PASSWORD, secrets.token_hex(4), "WEAK_PASSWORD"),
    ],
    ids=["wrong-current", "unchanged", "weak"],
)
async def test_a_refused_change_leaves_everything_as_it_was(
    client: httpx.AsyncClient, container: Container, current: str, new: str, expected: str
) -> None:
    account = await create_user(container, Role.PLAYER)
    tokens = await tokens_for(client, account)
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    response = await client.post(CHANGE, json=change_body(current, new), headers=headers)

    assert (response.status_code, code(response)) == (422, expected)
    assert await refresh_status(client, tokens) == 200


async def test_a_change_cancels_outstanding_reset_links(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    await container.mail.send(OneTimeTokenKind.PASSWORD_RESET, account.id)
    headers = await sign_in(client, account)
    await client.post(CHANGE, json=change_body(PASSWORD, new_password()), headers=headers)
    response = await client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token_in(mailbox.sent[-1]), "new_password": new_password()},
    )
    assert code(response) == "INVALID_TOKEN"


async def test_attempts_are_limited_per_user(
    client: httpx.AsyncClient, container: Container
) -> None:
    headers = await sign_in(client, await create_user(container, Role.PLAYER))
    body = change_body(new_password(), new_password())
    statuses = [
        (await client.post(CHANGE, json=body, headers=headers)).status_code for _ in range(6)
    ]
    assert statuses == [422] * 5 + [429]


async def test_a_token_is_required(client: httpx.AsyncClient) -> None:
    response = await client.post(CHANGE, json=change_body(new_password(), new_password()))
    assert response.status_code == 401
```

**Step 2: Run them to see them fail**

Run: `uv run pytest -q tests/e2e/test_password_change.py`

Expected: failures with `404`: the route does not exist

**Step 3: Implement**

**Modify `app/api/v1/identity/auth_routes.py`**

```diff
--- a/app/api/v1/identity/auth_routes.py
+++ b/app/api/v1/identity/auth_routes.py
@@ -8,6 +8,7 @@ from app.api.v1.identity.schemas import (
     AuthResponse,
     LoginRequest,
     MeResponse,
+    PasswordChangeRequest,
     PasswordResetConfirm,
     PasswordResetRequest,
     RefreshRequest,
@@ -55,6 +56,18 @@ async def limit_token_use(container: ContainerDep, client: ClientDep) -> None:
     )
 
 
+_password_changer = require(*ANYONE, allow_password_change=True)
+
+
+async def limit_password_change(
+    principal: Annotated[Principal, Depends(_password_changer)], container: ContainerDep
+) -> Principal:
+    await container.limiter.check(
+        container.settings.password_change_limit, "password-change", str(principal.user_id)
+    )
+    return principal
+
+
 @router.post(
     "/login",
     response_model=AuthResponse,
@@ -125,3 +138,25 @@ async def confirm_password_reset(
     await container.recovery.confirm_password_reset(
         payload.token, payload.new_password.get_secret_value(), client
     )
+
+
+@router.post(
+    "/password-change",
+    response_model=TokenPair,
+    summary="Change the password and end the other sessions",
+    responses=error_responses(401, 422, 429),
+)
+async def change_password(
+    payload: PasswordChangeRequest,
+    container: ContainerDep,
+    client: ClientDep,
+    principal: Annotated[Principal, Depends(limit_password_change)],
+) -> TokenPair:
+    return TokenPair.model_validate(
+        await container.auth.change_password(
+            principal.user_id,
+            payload.current_password.get_secret_value(),
+            payload.new_password.get_secret_value(),
+            client,
+        )
+    )
```

**Modify `app/api/v1/identity/schemas.py`**

```diff
--- a/app/api/v1/identity/schemas.py
+++ b/app/api/v1/identity/schemas.py
@@ -71,6 +71,11 @@ class PasswordResetConfirm(RequestModel):
     new_password: SuppliedPassword
 
 
+class PasswordChangeRequest(RequestModel):
+    current_password: SuppliedPassword
+    new_password: SuppliedPassword
+
+
 class TokenPair(ResponseModel):
     access_token: str
     refresh_token: str
```

**Modify `app/core/config.py`**

```diff
--- a/app/core/config.py
+++ b/app/core/config.py
@@ -29,6 +29,7 @@ class Settings(BaseSettings):
     reset_limit_per_ip: str = "10/minute"
     reset_limit_per_identifier: str = "5/hour"
     token_use_limit_per_ip: str = "10/minute"  # noqa: S105
+    password_change_limit: str = "5/minute"  # noqa: S105
     default_limit: str = "300/minute"
 
     # Where emailed links point. The client application serves those pages.
```

**Modify `app/services/auth_service.py`**

```diff
--- a/app/services/auth_service.py
+++ b/app/services/auth_service.py
@@ -4,7 +4,7 @@ from uuid import UUID
 
 from app.core.clock import Clock
 from app.core.enums import UserStatus
-from app.core.errors import NotAuthenticatedError
+from app.core.errors import NotAuthenticatedError, UnprocessableError
 from app.core.ids import new_id
 from app.core.security import AccessClaims, Passwords, TokenCodec
 from app.db.unit_of_work import Database
@@ -12,6 +12,7 @@ from app.models.admin import AuditAction
 from app.models.identity import RefreshToken
 from app.repositories.identity_repo import IdentityRepository, Principal
 from app.services.audit_service import AuditService
+from app.services.credentials import password_inputs, replace_password
 
 
 @dataclass(frozen=True)
@@ -37,6 +38,10 @@ def _invalid_credentials() -> NotAuthenticatedError:
     return NotAuthenticatedError("INVALID_CREDENTIALS", "Invalid credentials")
 
 
+def _wrong_current_password() -> UnprocessableError:
+    return UnprocessableError("INVALID_CURRENT_PASSWORD", "Current password is wrong")
+
+
 def _invalid_refresh() -> NotAuthenticatedError:
     return NotAuthenticatedError("INVALID_REFRESH_TOKEN", "Invalid refresh token")
 
@@ -140,6 +145,43 @@ class AuthService:
                 await repo.lock_family(row.family_id)
                 await repo.revoke_family(row.family_id, self._clock.now())
 
+    async def change_password(
+        self, user_id: UUID, current_password: str, new_password: str, client: ClientInfo
+    ) -> IssuedTokens:
+        """Ends every session, then starts one for the caller."""
+        async with self._db.transaction() as session:
+            repo = IdentityRepository(session)
+            user = await repo.get_user(user_id)
+            profile = await repo.get_profile(user_id)
+        if user is None or profile is None:
+            raise NotAuthenticatedError()
+        # Outside the transaction: hashing must not hold a database connection.
+        if not await self._passwords.verify(user.password_hash, current_password):
+            raise _wrong_current_password()
+        if new_password == current_password:
+            raise UnprocessableError("PASSWORD_UNCHANGED", "Choose a different password")
+        await self._passwords.validate_new(new_password, password_inputs(user, profile))
+        new_hash = await self._passwords.hash(new_password)
+
+        async with self._db.transaction() as session:
+            repo = IdentityRepository(session)
+            current = await repo.lock_user(user_id)
+            principal = await repo.get_principal(user_id)
+            if current is None or principal is None or principal.status is not UserStatus.ACTIVE:
+                raise NotAuthenticatedError()
+            if current.password_hash != user.password_hash:  # changed since it was verified
+                raise _wrong_current_password()
+            await replace_password(repo, current, new_hash, self._clock.now())
+            await self._audit.record(
+                action=AuditAction.USER_UPDATED,
+                actor_user_id=user_id,
+                subject_type="user",
+                subject_id=user_id,
+                details={"changed": ["password"], "via": "password_change"},
+                ip_hash=self._tokens.pseudonymise(client.ip),
+            )
+            return self._issue(repo, principal, new_id(), client)
+
     async def authenticate(self, access_token: str) -> Principal:
         claims = self._tokens.decode_access(access_token)
         async with self._db.transaction() as session:
```

**Step 4: Run the tests and the checks**

Run: `uv run pytest -q tests/e2e/test_password_change.py`

Expected: **9 passed** (265 in the full suite)

Then: `uv run ruff check . && uv run ruff format --check . && uv run mypy app tests scripts && uv run lint-imports`
Expected: all pass, 5 contracts kept.

**Step 5: Commit**

```bash
git add app/api/v1/identity/auth_routes.py app/api/v1/identity/schemas.py app/core/config.py app/services/auth_service.py tests/e2e/test_password_change.py
git commit -m "feat(identity): password change, including the forced first change"
```

---

## Task 6: Email verification

`POST /api/v1/auth/verify-email` (public) and `/verify-email/resend` (any account with its own address; a child gets `403`).

**Files:**
- Modify: `app/api/v1/identity/auth_routes.py`
- Modify: `app/api/v1/identity/schemas.py`
- Modify: `app/core/config.py`
- Modify: `app/services/recovery_service.py`
- Test: `tests/e2e/test_email_verification.py`

**Step 1: Write the failing tests**

**Create `tests/e2e/test_email_verification.py`**

```python
import secrets

import httpx
import pytest

from app.bootstrap import Container
from app.core.enums import OneTimeTokenKind, Role, UserStatus
from app.models.identity import User
from tests.factories import Account, create_player_profile, create_user, sign_in
from tests.fakes import FakeEmailSender, token_in
from tests.jobs import queued_jobs, run_email_jobs
from tests.support import FakeClock, new_password, silent_redis

VERIFY = "/api/v1/auth/verify-email"
RESEND = "/api/v1/auth/verify-email/resend"


def code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


async def is_verified(container: Container, account: Account) -> bool:
    async with container.db.transaction() as session:
        return (await session.get_one(User, account.id)).is_email_verified


async def test_resend_then_verify(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    response = await client.post(RESEND, headers=await sign_in(client, account))
    assert (response.status_code, response.content) == (202, b"")
    await run_email_jobs(container)

    verified = await client.post(VERIFY, json={"token": token_in(mailbox.sent[-1])})

    assert verified.status_code == 204, verified.text
    assert await is_verified(container, account)


async def test_resend_sends_nothing_once_verified(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER)
    async with container.db.transaction() as session:
        (await session.get_one(User, account.id)).is_email_verified = True
    response = await client.post(RESEND, headers=await sign_in(client, account))
    assert response.status_code == 202
    assert await queued_jobs(container) == []


async def test_a_child_may_not_resend(client: httpx.AsyncClient, container: Container) -> None:
    parent = await create_user(container, Role.PLAYER)
    child = await create_user(container, Role.PLAYER, username=f"kid_{secrets.token_hex(4)}")
    await create_player_profile(container, parent.id, login_id=child.id, dependent=True)
    response = await client.post(RESEND, headers=await sign_in(client, child))
    assert response.status_code == 403


async def test_resend_is_limited_per_user(client: httpx.AsyncClient, container: Container) -> None:
    headers = await sign_in(client, await create_user(container, Role.PLAYER))
    statuses = [(await client.post(RESEND, headers=headers)).status_code for _ in range(6)]
    assert statuses == [202] * 5 + [429]


async def emailed_token(container: Container, mailbox: FakeEmailSender, account: Account) -> str:
    await container.mail.send(OneTimeTokenKind.EMAIL_VERIFICATION, account.id)
    return token_in(mailbox.sent[-1])


async def test_a_token_works_once(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    first = await emailed_token(container, mailbox, account)
    second = await emailed_token(container, mailbox, account)
    assert (await client.post(VERIFY, json={"token": first})).status_code == 204
    for token in (first, second):
        response = await client.post(VERIFY, json={"token": token})
        assert (response.status_code, code(response)) == (422, "INVALID_TOKEN")


async def test_an_expired_or_unknown_token_is_refused(
    client: httpx.AsyncClient,
    container: Container,
    mailbox: FakeEmailSender,
    clock: FakeClock,
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(container, mailbox, account)
    clock.advance(hours=24)
    for value in (token, secrets.token_urlsafe(32)):
        response = await client.post(VERIFY, json={"token": value})
        assert code(response) == "INVALID_TOKEN"
    assert not await is_verified(container, account)


async def test_a_reset_token_does_not_verify(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    await container.mail.send(OneTimeTokenKind.PASSWORD_RESET, account.id)
    response = await client.post(VERIFY, json={"token": token_in(mailbox.sent[-1])})
    assert code(response) == "INVALID_TOKEN"


async def test_a_deactivated_account_cannot_verify(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(container, mailbox, account)
    async with container.db.transaction() as session:
        (await session.get_one(User, account.id)).status = UserStatus.INACTIVE
    assert code(await client.post(VERIFY, json={"token": token})) == "INVALID_TOKEN"


@pytest.mark.parametrize(
    "body", [{}, {"token": secrets.token_hex(4)}, {"token": new_password(), "x": 1}]
)
async def test_malformed_input_is_rejected(
    client: httpx.AsyncClient, body: dict[str, object]
) -> None:
    assert (await client.post(VERIFY, json=body)).status_code == 422


async def test_verification_is_refused_without_the_limiter(
    client: httpx.AsyncClient, container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with silent_redis() as url:
        limiter = type(container.limiter)(url, timeout_seconds=0.2)
        monkeypatch.setattr(container, "limiter", limiter)
        try:
            response = await client.post(VERIFY, json={"token": secrets.token_urlsafe(32)})
        finally:
            await limiter.aclose()
    assert response.status_code == 503
```

**Step 2: Run them to see them fail**

Run: `uv run pytest -q tests/e2e/test_email_verification.py`

Expected: failures with `404`: the routes do not exist

**Step 3: Implement**

**Modify `app/api/v1/identity/auth_routes.py`**

```diff
--- a/app/api/v1/identity/auth_routes.py
+++ b/app/api/v1/identity/auth_routes.py
@@ -2,7 +2,7 @@ from typing import Annotated
 
 from fastapi import APIRouter, Depends, Response
 
-from app.api.deps import ANYONE, ClientDep, ContainerDep, public, require
+from app.api.deps import ANYONE, Caller, ClientDep, ContainerDep, public, require
 from app.api.errors import error_responses
 from app.api.v1.identity.schemas import (
     AuthResponse,
@@ -13,6 +13,7 @@ from app.api.v1.identity.schemas import (
     PasswordResetRequest,
     RefreshRequest,
     TokenPair,
+    VerifyEmailRequest,
 )
 from app.repositories.identity_repo import Principal
 
@@ -68,6 +69,21 @@ async def limit_password_change(
     return principal
 
 
+# A child account has no email address of its own.
+_email_owner = require(*(caller for caller in Caller if caller is not Caller.CHILD))
+
+
+async def limit_verification_resend(
+    principal: Annotated[Principal, Depends(_email_owner)], container: ContainerDep
+) -> Principal:
+    await container.limiter.check(
+        container.settings.verification_resend_limit,
+        "verification-resend",
+        str(principal.user_id),
+    )
+    return principal
+
+
 @router.post(
     "/login",
     response_model=AuthResponse,
@@ -160,3 +176,31 @@ async def change_password(
             client,
         )
     )
+
+
+@router.post(
+    "/verify-email",
+    status_code=204,
+    summary="Confirm an email address with an emailed link",
+    responses=error_responses(422, 429, 503),
+    dependencies=[Depends(public(limited=False)), Depends(limit_token_use)],
+)
+async def verify_email(
+    payload: VerifyEmailRequest, container: ContainerDep, client: ClientDep
+) -> None:
+    await container.recovery.verify_email(payload.token, client)
+
+
+@router.post(
+    "/verify-email/resend",
+    status_code=202,
+    response_class=Response,
+    summary="Email a new verification link",
+    responses=error_responses(401, 403, 429),
+)
+async def resend_verification(
+    container: ContainerDep,
+    principal: Annotated[Principal, Depends(limit_verification_resend)],
+) -> Response:
+    await container.recovery.request_email_verification(principal.user_id)
+    return Response(status_code=202)
```

**Modify `app/api/v1/identity/schemas.py`**

```diff
--- a/app/api/v1/identity/schemas.py
+++ b/app/api/v1/identity/schemas.py
@@ -76,6 +76,10 @@ class PasswordChangeRequest(RequestModel):
     new_password: SuppliedPassword
 
 
+class VerifyEmailRequest(RequestModel):
+    token: OneTimeTokenValue
+
+
 class TokenPair(ResponseModel):
     access_token: str
     refresh_token: str
```

**Modify `app/core/config.py`**

```diff
--- a/app/core/config.py
+++ b/app/core/config.py
@@ -30,6 +30,7 @@ class Settings(BaseSettings):
     reset_limit_per_identifier: str = "5/hour"
     token_use_limit_per_ip: str = "10/minute"  # noqa: S105
     password_change_limit: str = "5/minute"  # noqa: S105
+    verification_resend_limit: str = "5/hour"
     default_limit: str = "300/minute"
 
     # Where emailed links point. The client application serves those pages.
```

**Modify `app/services/recovery_service.py`**

```diff
--- a/app/services/recovery_service.py
+++ b/app/services/recovery_service.py
@@ -79,6 +79,34 @@ class RecoveryService:
             await replace_password(repo, user, password_hash, self._clock.now())
             await self._record_change(user.id, ["password"], row.kind, client)
 
+    async def request_email_verification(self, user_id: UUID) -> None:
+        """Nothing is queued for a verified address or an account without one."""
+        async with self._db.transaction() as session:
+            user = await IdentityRepository(session).get_user(user_id)
+            if user is not None and user.email is not None and not user.is_email_verified:
+                await queue_mail(session, OneTimeTokenKind.EMAIL_VERIFICATION, user.id)
+
+    async def verify_email(self, token: str, client: ClientInfo) -> None:
+        kinds = (OneTimeTokenKind.EMAIL_VERIFICATION,)
+        token_hash = self._tokens.hash_token(token)
+        async with self._db.transaction() as session:
+            repo = IdentityRepository(session)
+            found = await repo.get_one_time_token(token_hash)
+            if found is None:
+                raise _invalid_token()
+            user = await repo.lock_user(found.user_id)
+            row = await repo.lock_one_time_token(token_hash)
+            if (
+                user is None
+                or row is None
+                or not self._is_live(row, kinds)
+                or user.status is not UserStatus.ACTIVE
+            ):
+                raise _invalid_token()
+            user.is_email_verified = True
+            await repo.consume_one_time_tokens(user.id, kinds, self._clock.now())
+            await self._record_change(user.id, ["is_email_verified"], row.kind, client)
+
     def _is_live(self, row: OneTimeToken, kinds: tuple[OneTimeTokenKind, ...]) -> bool:
         return row.kind in kinds and row.consumed_at is None and row.expires_at > self._clock.now()
 
```

**Step 4: Run the tests and the checks**

Run: `uv run pytest -q tests/e2e/test_email_verification.py`

Expected: **12 passed** (277 in the full suite)

Then: `uv run ruff check . && uv run ruff format --check . && uv run mypy app tests scripts && uv run lint-imports`
Expected: all pass, 5 contracts kept.

**Step 5: Commit**

```bash
git add app/api/v1/identity/auth_routes.py app/api/v1/identity/schemas.py app/core/config.py app/services/recovery_service.py tests/e2e/test_email_verification.py
git commit -m "feat(identity): email verification and resend"
```

---

## Task 7: Documentation, specs, and final verification

Records the mail settings and the behaviour that differs from the specs. The spec diffs were made against `specs/` as it is on this branch.

**Files:**
- Modify: `DEVELOPMENT.md`
- Modify: `specs/api-designer-spec.md`
- Modify: `specs/architect-architecture.md`

**Step 1: Make the changes**

**Modify `DEVELOPMENT.md`**

````diff
--- a/DEVELOPMENT.md
+++ b/DEVELOPMENT.md
@@ -8,19 +8,32 @@
 ## Start
 
 ```bash
-docker compose up -d --wait        # PostgreSQL on 5433, Redis on 6380
+docker compose up -d --wait        # PostgreSQL on 5433, Redis on 6380, Mailpit on 1025
 uv sync
 export UMS_JWT_SECRET="$(uv run python -c 'import secrets; print(secrets.token_urlsafe(48))')"
 uv run alembic upgrade head
 uv run python -m app.cli create-super-admin --email you@example.com --first-name A --last-name B
 uv run uvicorn --factory app.main:create_app --reload --no-access-log
 uv run arq app.worker.CriticalWorker   # outbox relay
-uv run arq app.worker.DefaultWorker    # maintenance crons
+uv run arq app.worker.DefaultWorker    # emails and maintenance crons
 ```
 
 PowerShell: set variables with `$env:UMS_JWT_SECRET = "..."`.
 On a Windows console that is not UTF-8, `lint-imports` needs `PYTHONUTF8=1`.
 
+## Email
+
+Both workers must run for an email to arrive: one relays the outbox, the other sends. Locally,
+Mailpit catches everything; read it at <http://localhost:8025>.
+
+| Setting | Default | Meaning |
+|:---|:---|:---|
+| `UMS_APP_BASE_URL` | `http://localhost:3000` | Client application that serves `/set-password`, `/reset-password`, `/verify-email` |
+| `UMS_EMAIL_FROM` | `no-reply@ums.localhost` | Sender address |
+| `UMS_SMTP_HOST`, `UMS_SMTP_PORT` | `localhost`, `1025` | SMTP server |
+| `UMS_SMTP_STARTTLS` | `false` | Must be `true` for any host that is not local |
+| `UMS_SMTP_USERNAME`, `UMS_SMTP_PASSWORD` | unset | Credentials, if the server needs them |
+
 ## Checks
 
 ```bash
````

**Modify `specs/api-designer-spec.md`**

```diff
--- a/specs/api-designer-spec.md
+++ b/specs/api-designer-spec.md
@@ -604,14 +604,15 @@ another user, is also `204` and changes nothing.
 ### [TASK-001] POST /auth/password-reset/request (2026-12-29)
 
 Public. `PasswordResetRequest` → `202` with no body, whether or not the account exists. A username
-sends nothing. Limit: 5/hour per identifier. Errors: `503 SERVICE_UNAVAILABLE`.
+sends nothing. Limit: 5/hour per identifier and 10/min per IP. Errors: `503 SERVICE_UNAVAILABLE`.
 
 ### [TASK-001] POST /auth/password-reset/confirm (2026-12-29)
 
 Public. `PasswordResetConfirm` → `204`. Revokes all sessions.
 **(proposed)** Also accepts the trainer setup token: it activates a `pending` trainer, clears
 `must_change_password`, and marks the email verified. A trainer whose invite expired uses reset.
-Errors: `422 INVALID_TOKEN`, `422 WEAK_PASSWORD`.
+Limit: 10/min per IP, shared with `verify-email`. Errors: `422 INVALID_TOKEN`, `422 WEAK_PASSWORD`,
+`503 SERVICE_UNAVAILABLE`.
 
 ### [TASK-001] POST /auth/password-change (2026-12-29)
 
@@ -622,7 +623,9 @@ revoked. Limit: 5/min per user. Errors: `422 INVALID_CURRENT_PASSWORD`, `422 WEA
 ### [TASK-001] POST /auth/verify-email (2026-12-29)
 
 Public. `VerifyEmailRequest` → `204`. **(proposed)** Accepts both verification and email-change tokens;
-an email-change token also applies the new address. Errors: `422 INVALID_TOKEN`, `409 EMAIL_TAKEN`.
+an email-change token also applies the new address. Errors: `422 INVALID_TOKEN`, `409 EMAIL_TAKEN`,
+`503 SERVICE_UNAVAILABLE`. Limit: 10/min per IP, shared with `password-reset/confirm`. Email-change
+tokens and `409 EMAIL_TAKEN` arrive with `POST /me/email-change`.
 
 ### [TASK-001] POST /auth/verify-email/resend (2026-12-29)
 
```

**Modify `specs/architect-architecture.md`**

```diff
--- a/specs/architect-architecture.md
+++ b/specs/architect-architecture.md
@@ -424,6 +424,9 @@ Each library is imported only by its wrapper, enforced by `import-linter`.
 #### 5. Security
 
 - [x] **Login limits** apply to the submitted identifier, email or username, and to the IP.
+- [x] **One-time tokens** are created by the job that emails them, because only the hash is stored.
+      Job payloads carry `user_id` only, which replaces the token ids in Epic-01 section 12. The link
+      puts the token in the URL fragment, so it reaches no server log.
 - [x] **Client hashes** (IP, user agent) use a key derived from the JWT secret, never the secret
       itself, which would let a stored hash serve as a token signature.
 - [x] **Hash cost changes:** login rehashes a password stored with other settings. Accounts that have
```

**Final verification**

```bash
docker compose up -d --wait
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
uv run lint-imports
uv run pytest --cov --cov-fail-under=85
uv run pip-audit
```

Expected: **277 passed**, coverage above 85%, 5 contracts kept, no known vulnerabilities.

**Manual check of real delivery** (not covered by the tests): start the API and both workers as in `DEVELOPMENT.md`, create a super admin, call `POST /api/v1/admin/users/trainers`, and open <http://localhost:8025>. The invite should arrive within a few seconds. Post the token from its link to `/api/v1/auth/password-reset/confirm`, then sign in.

Then run `/verify` and `/code-reviewer`.

**Step 2: Commit**

```bash
git add DEVELOPMENT.md specs/api-designer-spec.md specs/architect-architecture.md
git commit -m "docs: email setup and slice 4 spec updates"
```

---

## Not in this plan

- `POST /me/email-change`, `PATCH /admin/users/{id}`, deactivation, and resending an invite: later slices.
- The first verification email at registration: slice 5.
- `FORBIDDEN_WHILE_IMPERSONATING` on password change: the impersonation slice (11) must add it.
- A scope guard test for player and coach routes (review finding m5): this slice adds no such route.
