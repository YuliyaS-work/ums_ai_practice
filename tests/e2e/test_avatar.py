from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.bootstrap import Container
from app.core.enums import Role
from app.models.system import OutboxJob
from tests.factories import create_player_profile, create_user, family, sign_in
from tests.fakes import FakeStorage

AVATAR = "/api/v1/me/avatar"
CONFIRM = "/api/v1/me/avatar/confirm"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(24)


async def ticket(
    client: httpx.AsyncClient, headers: dict[str, str], body: bytes = PNG, avatar: str = AVATAR
) -> dict[str, Any]:
    request = {"content_type": "image/png", "size_bytes": len(body)}
    response = await client.put(avatar, json=request, headers=headers)
    assert response.status_code == 200, response.text
    issued: dict[str, Any] = response.json()
    return issued


async def upload(
    client: httpx.AsyncClient,
    storage: FakeStorage,
    headers: dict[str, str],
    body: bytes = PNG,
    content_type: str = "image/png",
    avatar: str = AVATAR,
) -> httpx.Response:
    # The ticket declares a valid size; what gets stored is up to the test.
    key = (await ticket(client, headers, PNG, avatar))["key"]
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


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        (b"\xff\xd8\xff" + bytes(20), "image/jpeg"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"),
    ],
)
async def test_jpeg_and_webp_are_accepted(
    client: httpx.AsyncClient,
    container: Container,
    storage: FakeStorage,
    body: bytes,
    content_type: str,
) -> None:
    headers = await sign_in(client, await create_user(container, Role.PLAYER))
    response = await upload(client, storage, headers, body, content_type)
    assert response.status_code == 200, response.text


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


async def test_missing_object_is_not_found(client: httpx.AsyncClient, container: Container) -> None:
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
    ids=["svg", "html-type", "wrong-type", "empty", "too-big"],
)
async def test_stored_object_is_checked_and_removed(
    client: httpx.AsyncClient,
    container: Container,
    storage: FakeStorage,
    body: bytes,
    content_type: str,
) -> None:
    headers = await sign_in(client, await create_user(container, Role.PLAYER))
    response = await upload(client, storage, headers, body, content_type)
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


async def test_upload_tickets_are_rate_limited(
    client: httpx.AsyncClient, container: Container
) -> None:
    headers = await sign_in(client, await create_user(container, Role.PLAYER))
    for _ in range(20):
        await ticket(client, headers)
    request = {"content_type": "image/png", "size_bytes": len(PNG)}
    assert (await client.put(AVATAR, json=request, headers=headers)).status_code == 429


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
