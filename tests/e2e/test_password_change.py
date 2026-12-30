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
