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
    [(job, payload)] = await queued_jobs(container)
    assert (job, payload["user_id"]) == ("send_password_reset", str(account.id))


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


async def test_another_spelling_of_an_address_shares_its_limit(
    client: httpx.AsyncClient,
) -> None:
    # The database reads U+0130 as "i", so both spellings find the same account.
    for _ in range(5):
        await client.post(REQUEST, json={"identifier": "nina@example.com"})
    response = await client.post(REQUEST, json={"identifier": "n\u0130na@example.com"})
    assert response.status_code == 429


async def test_a_reset_queued_before_a_password_change_sends_nothing(
    client: httpx.AsyncClient,
    container: Container,
    mailbox: FakeEmailSender,
    clock: FakeClock,
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(client, container, mailbox, account)
    await client.post(REQUEST, json={"identifier": account.email})
    clock.advance(seconds=1)
    await client.post(CONFIRM, json=confirm_body(token, new_password()))

    await run_email_jobs(container)

    assert len(mailbox.sent) == 1
    clock.advance(seconds=1)
    await emailed_token(client, container, mailbox, account)  # a later request still works
    assert len(mailbox.sent) == 2


async def test_a_reset_job_waits_for_a_password_change_in_progress(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(client, container, mailbox, account)
    requested_at = container.clock.now()
    async with container.db.transaction():
        await container.recovery.confirm_password_reset(token, new_password(), ClientInfo())
        job = asyncio.create_task(
            container.mail.send(
                OneTimeTokenKind.PASSWORD_RESET, account.id, requested_at=requested_at
            ),
            context=contextvars.Context(),
        )
        await asyncio.sleep(0.5)
        assert not job.done()
    await job
    assert len(mailbox.sent) == 1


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
