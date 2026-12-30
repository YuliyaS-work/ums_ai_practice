import asyncio
import secrets
from uuid import UUID

import httpx
from sqlalchemy import func, select, update

from app.bootstrap import Container
from app.core.enums import UserStatus
from app.models.admin import AuditLog
from app.models.identity import User
from tests.e2e.test_dependents import PLAYERS, kid, parent
from tests.support import new_password, new_username

LOGIN = "/api/v1/auth/login"


async def add_child(client: httpx.AsyncClient, auth: dict[str, str], name: str = "Mia Lee") -> str:
    made = await client.post(PLAYERS, json=kid(display_name=name), headers=auth)
    return f"{PLAYERS}/{made.json()['id']}"


async def put_login(
    client: httpx.AsyncClient, url: str, auth: dict[str, str], name: str, password: str
) -> httpx.Response:
    return await client.put(
        f"{url}/login", json={"username": name, "password": password}, headers=auth
    )


async def sign(client: httpx.AsyncClient, name: str, password: str) -> httpx.Response:
    return await client.post(LOGIN, json={"identifier": name, "password": password})


async def test_child_signs_in_and_reset_and_disable_end_sessions(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, auth = await parent(client, container)
    url = await add_child(client, auth)
    name, first, second = new_username(), new_password(), new_password()

    made = await put_login(client, url, auth, name, first)
    assert made.json() == {"username": name, "is_active": True}
    old = (await sign(client, name, first)).json()
    assert old["user"]["is_child"] is True

    await put_login(client, url, auth, name, second)
    refreshed = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": old["tokens"]["refresh_token"]}
    )
    assert refreshed.status_code == 401
    assert (await sign(client, name, first)).status_code == 401

    signed = (await sign(client, name, second)).json()
    child = {"Authorization": f"Bearer {signed['tokens']['access_token']}"}
    assert (await client.get(PLAYERS, headers=child)).status_code == 403
    for _ in range(2):
        assert (await client.delete(f"{url}/login", headers=auth)).status_code == 204
    assert (await client.get("/api/v1/me", headers=child)).status_code == 401
    assert (await sign(client, name, second)).status_code == 401
    assert (await client.get(url, headers=auth)).json()["login"] == {
        "username": name,
        "is_active": False,
    }


async def test_put_after_delete_reactivates_the_same_account(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, auth = await parent(client, container)
    url = await add_child(client, auth)
    name, password = new_username(), new_password()

    never_made = await client.delete(f"{url}/login", headers=auth)
    assert (await client.get(url, headers=auth)).json()["login"] is None
    await put_login(client, url, auth, name, password)
    before = (await sign(client, name, password)).json()["user"]["id"]
    await client.delete(f"{url}/login", headers=auth)
    renamed = new_username()
    again = await put_login(client, url, auth, renamed, password)

    assert never_made.status_code == 204
    assert again.json() == {"username": renamed, "is_active": True}
    assert (await sign(client, renamed, password)).json()["user"]["id"] == before


async def test_another_parent_cannot_set_or_disable_a_login(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, auth = await parent(client, container)
    url = await add_child(client, auth)
    name, password = new_username(), new_password()
    await put_login(client, url, auth, name, password)
    _, _, other = await parent(client, container)

    put = await put_login(client, url, other, new_username(), new_password())
    deleted = await client.delete(f"{url}/login", headers=other)

    assert (put.status_code, deleted.status_code) == (404, 404)
    assert (await sign(client, name, password)).status_code == 200


async def test_a_taken_username_is_refused_on_create_and_rename(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, first = await parent(client, container)
    taken = new_username()
    await put_login(client, await add_child(client, first), first, taken, new_password())
    _, _, auth = await parent(client, container)
    url = await add_child(client, auth, "Noa Kim")
    name, password = new_username(), new_password()

    on_create = await put_login(client, url, auth, taken.upper(), password)
    assert (await client.get(url, headers=auth)).json()["login"] is None
    await put_login(client, url, auth, name, password)
    on_rename = await put_login(client, url, auth, taken.upper(), new_password())

    for response in (on_create, on_rename):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "USERNAME_TAKEN"
    assert (await sign(client, name, password)).status_code == 200


async def test_weak_passwords_and_email_like_usernames_are_refused(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, auth = await parent(client, container)
    url = await add_child(client, auth)

    weak = await put_login(client, url, auth, new_username(), secrets.token_hex(2))
    email_like = await put_login(client, url, auth, f"{new_username()}@x", new_password())

    assert weak.json()["error"]["code"] == "WEAK_PASSWORD"
    assert (weak.status_code, email_like.status_code) == (422, 422)


async def test_audit_rows_hold_no_username_or_password(
    client: httpx.AsyncClient, container: Container
) -> None:
    account, _, auth = await parent(client, container)
    url = await add_child(client, auth)
    name, password = new_username(), new_password()
    await put_login(client, url, auth, name, password)
    await put_login(client, url, auth, name, password)
    await client.delete(f"{url}/login", headers=auth)

    async with container.db.transaction() as session:
        rows = list(
            await session.scalars(
                select(AuditLog).where(AuditLog.actor_user_id == account.id).order_by(AuditLog.id)
            )
        )

    assert [row.action.value for row in rows] == [
        "user.created",
        "user.updated",
        "user.deactivated",
    ]
    assert all(isinstance(row.subject_id, UUID) for row in rows)
    assert [row.details for row in rows] == [{"via": "parent"}] * 3


async def test_a_deleted_login_is_not_restored(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, auth = await parent(client, container)
    url = await add_child(client, auth)
    name, password = new_username(), new_password()
    await put_login(client, url, auth, name, password)
    async with container.db.transaction() as session:
        await session.execute(
            update(User).where(User.username == name).values(status=UserStatus.DELETED)
        )

    got = await put_login(client, url, auth, new_username(), new_password())

    assert (got.status_code, got.json()["error"]["code"]) == (409, "LOGIN_DELETED")
    async with container.db.transaction() as session:
        user = await session.scalar(select(User).where(User.username == name))
    assert user and user.status is UserStatus.DELETED


async def test_setting_a_login_is_limited_per_parent(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, auth = await parent(client, container)
    url = await add_child(client, auth)
    name, password = new_username(), new_password()

    got = [await put_login(client, url, auth, name, password) for _ in range(6)]
    _, _, other = await parent(client, container)
    theirs = await put_login(
        client, await add_child(client, other), other, new_username(), new_password()
    )

    assert [r.status_code for r in got] == [200] * 5 + [429]
    assert got[-1].headers["Retry-After"]
    assert theirs.status_code == 200


async def test_parallel_first_logins_make_one_account(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, auth = await parent(client, container)
    url = await add_child(client, auth)
    name, password = new_username(), new_password()
    count = select(func.count()).select_from(User)
    async with container.db.transaction() as session:
        before = await session.scalar(count)

    got = await asyncio.gather(*(put_login(client, url, auth, name, password) for _ in range(5)))

    assert [r.status_code for r in got] == [200] * 5
    async with container.db.transaction() as session:
        assert await session.scalar(count) == (before or 0) + 1
