import asyncio
import json

import httpx
import pytest
from sqlalchemy import select

from app.bootstrap import Container
from app.core.enums import Role, UserStatus
from app.core.rate_limit import RateLimiter
from app.models.admin import AuditAction, AuditLog
from tests.factories import Account, create_user, sign_in
from tests.support import PASSWORD, FakeClock, new_password, silent_redis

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
        await client.post(LOGIN, json=body(active.email, PASSWORD[::-1])),
        await client.post(LOGIN, json=body("nobody@example.com")),
        await client.post(LOGIN, json=body(other.email)),
    ]
    assert [r.status_code for r in responses] == [401, 401, 401]
    assert len({r.text for r in responses}) == 1
    assert code(responses[0]) == "INVALID_CREDENTIALS"


async def test_validation_error_never_echoes_the_password(client: httpx.AsyncClient) -> None:
    response = await client.post(
        LOGIN, json={"identifier": "a@b.co", "password": "x" * 200, "extra": "marker-value"}
    )
    assert response.status_code == 422
    assert "marker-value" not in response.text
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


async def test_another_spelling_of_an_identifier_shares_its_limit(
    client: httpx.AsyncClient,
) -> None:
    # The database reads U+0130 as "i", so both spellings find the same account.
    wrong = {"identifier": "nina@example.com", "password": new_password()}
    for _ in range(5):
        await client.post(LOGIN, json=wrong)
    response = await client.post(LOGIN, json=wrong | {"identifier": "n\u0130na@example.com"})
    assert response.status_code == 429


async def test_login_limit_per_ip(client: httpx.AsyncClient) -> None:
    statuses = [
        (await client.post(LOGIN, json=body(f"u{n}@example.com"))).status_code for n in range(11)
    ]
    assert statuses == [401] * 10 + [429]


@pytest.mark.parametrize("field", ["identifier", "password"])
@pytest.mark.parametrize("escape", [r"\u0000", r"\ud800"])
async def test_text_that_cannot_be_stored_or_hashed_is_rejected(
    client: httpx.AsyncClient, field: str, escape: str
) -> None:
    values = {"identifier": "who@example.com", "password": PASSWORD, field: "abc@x.io#"}
    content = json.dumps(values).replace("#", escape)
    response = await client.post(
        LOGIN, content=content, headers={"content-type": "application/json"}
    )
    assert response.status_code == 422, response.text


async def test_login_is_refused_while_the_limiter_cannot_count(
    client: httpx.AsyncClient, container: Container
) -> None:
    async with silent_redis() as url:
        working, container.limiter = container.limiter, RateLimiter(url, timeout_seconds=0.1)
        try:
            response = await client.post(LOGIN, json=body("who@example.com"))
        finally:
            await container.limiter.aclose()
            container.limiter = working
    assert (response.status_code, code(response)) == (503, "SERVICE_UNAVAILABLE")


async def test_refresh_stays_available_while_the_limiter_cannot_count(
    client: httpx.AsyncClient, container: Container
) -> None:
    """Failing closed would end every session during a Redis outage (architecture section 9)."""
    token = (await login(client, await create_user(container, Role.PLAYER)))["refresh_token"]
    async with silent_redis() as url:
        working, container.limiter = container.limiter, RateLimiter(url, timeout_seconds=0.1)
        try:
            response = await client.post(REFRESH, json={"refresh_token": token})
        finally:
            await container.limiter.aclose()
            container.limiter = working
    assert response.status_code == 200
