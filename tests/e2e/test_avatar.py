import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bootstrap import Container
from app.core.enums import Role
from app.core.errors import ExternalServiceError
from app.models.identity import PlayerProfile, Profile
from app.models.system import OutboxJob
from app.repositories.player_repo import PlayerRepository
from tests.factories import create_player_profile, create_user, family, sign_in
from tests.fakes import FakeStorage

AVATAR = "/api/v1/me/avatar"
CONFIRM = "/api/v1/me/avatar/confirm"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(24)


async def queued_deletions(container: Container) -> list[str]:
    async with container.db.transaction() as session:
        jobs = await session.scalars(
            select(OutboxJob).where(OutboxJob.job_name == "delete_stored_object")
        )
        return [job.payload["key"] for job in jobs]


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
    assert await queued_deletions(container) == [old]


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


async def test_failing_signing_hides_the_avatar_but_blocks_nothing(
    client: httpx.AsyncClient, container: Container, storage: FakeStorage
) -> None:
    kin = await family(container)
    parent = await sign_in(client, kin.parent)
    player = f"/api/v1/me/players/{kin.child_profile_id}"
    await upload(client, storage, parent)
    await upload(client, storage, parent, avatar=f"{player}/avatar")
    storage.signing_fails = True

    headers = await sign_in(client, kin.parent)  # sign-in builds the profile too
    me = await client.get("/api/v1/me", headers=headers)
    assert (me.status_code, me.json()["profile"]["avatar_url"]) == (200, None)
    patched = await client.patch("/api/v1/me", json={"school": "North"}, headers=headers)
    assert (patched.status_code, patched.json()["profile"]["school"]) == (200, "North")
    players = await client.get("/api/v1/me/players", headers=headers)
    assert [item["avatar_url"] for item in players.json()["items"]] == [None]

    request = {"content_type": "image/png", "size_bytes": len(PNG)}
    for avatar in (AVATAR, f"{player}/avatar"):
        refused = await client.put(avatar, json=request, headers=headers)
        assert refused.status_code == 502
        assert refused.json()["error"]["code"] == "STORAGE_UNAVAILABLE"


@pytest.mark.parametrize(
    ("failing", "body"), [("inspect", PNG), ("delete", b"not an image")], ids=["check", "delete"]
)
async def test_storage_failing_during_confirm_queues_the_copy_for_deletion(
    client: httpx.AsyncClient,
    container: Container,
    storage: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    failing: str,
    body: bytes,
) -> None:
    async def fail(_key: str) -> None:
        raise ExternalServiceError("STORAGE_UNAVAILABLE", "File storage is unavailable")

    headers = await sign_in(client, await create_user(container, Role.PLAYER))
    monkeypatch.setattr(storage, failing, fail)
    response = await upload(client, storage, headers, body)

    assert response.status_code == 502
    [final] = [key for key in storage.objects if key.startswith("avatars/")]
    assert await queued_deletions(container) == [final]


async def test_failed_copy_queues_the_target_for_deletion(
    client: httpx.AsyncClient,
    container: Container,
    storage: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def time_out(source: str, target: str) -> bool:
        storage.objects[target] = storage.objects[source]  # done, but the answer was lost
        raise ExternalServiceError("STORAGE_UNAVAILABLE", "File storage is unavailable")

    headers = await sign_in(client, await create_user(container, Role.PLAYER))
    monkeypatch.setattr(storage, "copy", time_out)
    assert (await upload(client, storage, headers)).status_code == 502
    [final] = [key for key in storage.objects if key.startswith("avatars/")]
    assert await queued_deletions(container) == [final]


async def test_failed_save_queues_the_copy_for_deletion(
    container: Container, storage: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = await create_user(container, Role.PLAYER)
    ticket_ = await container.avatars.ticket(account.id, content_type="image/png", size_bytes=32)
    storage.objects[ticket_.key] = (PNG, "image/png")
    lock = PlayerRepository.lock_avatar_holder
    calls = 0

    async def fail_once(self: PlayerRepository, *args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("database")
        return await lock(self, *args, **kwargs)

    monkeypatch.setattr(PlayerRepository, "lock_avatar_holder", fail_once)
    with pytest.raises(RuntimeError, match="database"):
        await container.avatars.confirm(account.id, ticket_.key)

    [final] = [key for key in storage.objects if key.startswith("avatars/")]
    assert await queued_deletions(container) == [final]


async def test_a_commit_that_reports_an_error_keeps_the_saved_file(
    container: Container, storage: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = await create_user(container, Role.PLAYER)
    ticket_ = await container.avatars.ticket(account.id, content_type="image/png", size_bytes=32)
    storage.objects[ticket_.key] = (PNG, "image/png")
    transaction = container.db.transaction
    calls = 0

    @asynccontextmanager
    async def lose_the_first_answer() -> AsyncIterator[AsyncSession]:
        nonlocal calls
        calls += 1
        first = calls == 1
        async with transaction() as session:
            yield session
        if first:
            raise ConnectionError("lost")

    monkeypatch.setattr(container.db, "transaction", lose_the_first_answer)
    with pytest.raises(ConnectionError):
        await container.avatars.confirm(account.id, ticket_.key)
    monkeypatch.undo()

    async with container.db.transaction() as session:
        saved = (await session.get_one(Profile, account.id)).avatar_key
    assert saved in storage.objects
    assert await queued_deletions(container) == []


async def test_child_removed_while_confirming(
    client: httpx.AsyncClient,
    container: Container,
    storage: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kin = await family(container)
    parent = await sign_in(client, kin.parent)
    player = f"/api/v1/me/players/{kin.child_profile_id}"
    inspect = storage.inspect

    async def remove_then_inspect(key: str) -> Any:
        assert (await client.delete(player, headers=parent)).status_code == 204
        return await inspect(key)

    monkeypatch.setattr(storage, "inspect", remove_then_inspect)
    response = await upload(client, storage, parent, avatar=f"{player}/avatar")

    assert response.status_code == 404
    [final] = [key for key in storage.objects if key.startswith("avatars/")]
    assert await queued_deletions(container) == [final]
    async with container.db.transaction() as session:
        child = await session.get_one(PlayerProfile, kin.child_profile_id)
        assert child.avatar_key is None


async def test_two_confirms_at_the_same_time_keep_one_file(
    client: httpx.AsyncClient,
    container: Container,
    storage: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    account = await create_user(container, Role.PLAYER)
    headers = await sign_in(client, account)
    keys = [(await ticket(client, headers))["key"] for _ in range(2)]
    for key in keys:
        storage.objects[key] = (PNG, "image/png")
    together = asyncio.Barrier(2)
    inspect = storage.inspect

    async def meet_then_inspect(key: str) -> Any:
        await together.wait()  # both have copied, neither has saved
        return await inspect(key)

    monkeypatch.setattr(storage, "inspect", meet_then_inspect)
    async with asyncio.timeout(20):
        responses = await asyncio.gather(
            *[client.post(CONFIRM, json={"key": key}, headers=headers) for key in keys]
        )

    assert [response.status_code for response in responses] == [200, 200]
    async with container.db.transaction() as session:
        saved = (await session.get_one(Profile, account.id)).avatar_key
    [replaced] = await queued_deletions(container)
    assert set(storage.objects) == {saved, replaced}
    assert saved != replaced
