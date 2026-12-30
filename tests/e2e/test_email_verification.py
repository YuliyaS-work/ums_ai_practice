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

    verified = await client.post(
        VERIFY, json={"token": token_in(mailbox.sent[-1])}, headers=await sign_in(client, account)
    )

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
    auth = await sign_in(client, account)
    assert (await client.post(VERIFY, json={"token": first}, headers=auth)).status_code == 204
    for token in (first, second):
        response = await client.post(VERIFY, json={"token": token}, headers=auth)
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
    auth = await sign_in(client, account)  # after the clock: access tokens expire too
    for value in (token, secrets.token_urlsafe(32)):
        response = await client.post(VERIFY, json={"token": value}, headers=auth)
        assert code(response) == "INVALID_TOKEN"
    assert not await is_verified(container, account)


async def test_a_reset_token_does_not_verify(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    await container.mail.send(OneTimeTokenKind.PASSWORD_RESET, account.id)
    response = await client.post(
        VERIFY, json={"token": token_in(mailbox.sent[-1])}, headers=await sign_in(client, account)
    )
    assert code(response) == "INVALID_TOKEN"


async def test_only_the_account_itself_can_verify(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(container, mailbox, account)
    other = await sign_in(client, await create_user(container, Role.PLAYER))

    anonymous = await client.post(VERIFY, json={"token": token})
    foreign = await client.post(VERIFY, json={"token": token}, headers=other)

    assert anonymous.status_code == 401
    assert (foreign.status_code, code(foreign)) == (422, "INVALID_TOKEN")
    assert not await is_verified(container, account)
    owner = await sign_in(client, account)
    assert (await client.post(VERIFY, json={"token": token}, headers=owner)).status_code == 204


async def test_a_child_may_not_verify(client: httpx.AsyncClient, container: Container) -> None:
    parent = await create_user(container, Role.PLAYER)
    child = await create_user(container, Role.PLAYER, username=f"kid_{secrets.token_hex(4)}")
    await create_player_profile(container, parent.id, login_id=child.id, dependent=True)
    response = await client.post(
        VERIFY, json={"token": secrets.token_urlsafe(32)}, headers=await sign_in(client, child)
    )
    assert response.status_code == 403


async def test_a_deactivated_account_cannot_verify(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(container, Role.PLAYER)
    token = await emailed_token(container, mailbox, account)
    auth = await sign_in(client, account)
    async with container.db.transaction() as session:
        (await session.get_one(User, account.id)).status = UserStatus.INACTIVE
    response = await client.post(VERIFY, json={"token": token}, headers=auth)
    assert response.status_code == 401
    assert not await is_verified(container, account)


@pytest.mark.parametrize(
    "body", [{}, {"token": secrets.token_hex(4)}, {"token": new_password(), "x": 1}]
)
async def test_malformed_input_is_rejected(
    client: httpx.AsyncClient, container: Container, body: dict[str, object]
) -> None:
    auth = await sign_in(client, await create_user(container, Role.PLAYER))
    assert (await client.post(VERIFY, json=body, headers=auth)).status_code == 422


async def test_verification_is_refused_without_the_limiter(
    client: httpx.AsyncClient, container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = await sign_in(client, await create_user(container, Role.PLAYER))
    async with silent_redis() as url:
        limiter = type(container.limiter)(url, timeout_seconds=0.2)
        monkeypatch.setattr(container, "limiter", limiter)
        try:
            response = await client.post(
                VERIFY, json={"token": secrets.token_urlsafe(32)}, headers=auth
            )
        finally:
            await limiter.aclose()
    assert response.status_code == 503
