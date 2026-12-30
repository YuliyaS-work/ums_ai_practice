import secrets
from uuid import UUID

import httpx

from app.bootstrap import Container
from app.core.enums import Role, UserStatus
from app.core.ids import new_id
from app.services.avatar_service import AvatarUrls
from app.services.dependent_service import DependentService
from tests.e2e.test_dependents import PLAYERS, parent
from tests.factories import (
    Account,
    create_player_profile,
    create_trainer,
    create_user,
    link,
    sign_in,
)


async def family(
    client: httpx.AsyncClient, container: Container
) -> tuple[Account, UUID, UUID, Account, dict[str, str]]:
    account, own, auth = await parent(client, container)
    trainer = await create_trainer(container)
    await link(container, trainer.id, own)
    child = await create_player_profile(container, account.id, dependent=True)
    return account, own, child, trainer, auth


async def test_adding_and_removing_a_trainer(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, child, trainer, auth = await family(client, container)
    url = f"{PLAYERS}/{child}/trainers"
    body = {"trainer_id": str(trainer.id)}

    assert (await client.post(url, json=body, headers=auth)).status_code == 201
    assert (await client.post(url, json=body, headers=auth)).status_code == 200
    for _ in range(2):
        assert (await client.delete(f"{url}/{trainer.id}", headers=auth)).status_code == 204
    links = (await client.get(f"{PLAYERS}/{child}", headers=auth)).json()["trainers"]
    assert [t["status"] for t in links] == ["inactive"]
    assert (await client.post(url, json=body, headers=auth)).status_code == 201

    stranger = {"trainer_id": str((await create_trainer(container)).id)}
    assert (await client.post(url, json=stranger, headers=auth)).status_code == 404
    _, _, other = await parent(client, container)
    assert (await client.delete(f"{url}/{trainer.id}", headers=other)).status_code == 404


async def test_future_commitments_block_removal(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, child, trainer, auth = await family(client, container)
    await link(container, trainer.id, child)
    rsvp = new_id()

    class Booked:
        async def blocking_rsvp_ids(self, trainer_id: UUID, player_profile_id: UUID) -> list[UUID]:
            return [rsvp]

    container.dependents = DependentService(
        container.db, container.clock, AvatarUrls(container.storage, 900), [Booked()]
    )
    for url in (f"{PLAYERS}/{child}/trainers/{trainer.id}", f"{PLAYERS}/{child}"):
        response = await client.delete(url, headers=auth)
        assert response.status_code == 409
        assert response.json()["error"]["details"] == {"rsvp_ids": [str(rsvp)]}


async def test_removing_a_dependent_hides_it_and_ends_its_login(
    client: httpx.AsyncClient, container: Container
) -> None:
    account, _, _, trainer, auth = await family(client, container)
    login = await create_user(container, Role.PLAYER, username=f"kid_{secrets.token_hex(4)}")
    child = await create_player_profile(container, account.id, login_id=login.id, dependent=True)
    await link(container, trainer.id, child)
    childs = await sign_in(client, login)

    assert (await client.delete(f"{PLAYERS}/{child}", headers=auth)).status_code == 204
    assert (await client.get(f"{PLAYERS}/{child}", headers=auth)).status_code == 404
    assert (await client.get("/api/v1/me", headers=childs)).status_code == 401


async def test_contexts_list_each_trainer_with_the_linked_profiles(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, own, child, trainer, auth = await family(client, container)
    await link(container, trainer.id, child)
    closed = await create_trainer(container, status=UserStatus.INACTIVE)
    await link(container, closed.id, own)

    items = (await client.get("/api/v1/me/contexts", headers=auth)).json()["items"]

    assert [c["trainer_id"] for c in items] == [str(trainer.id)]
    assert {p["id"] for p in items[0]["player_profiles"]} == {str(own), str(child)}


async def test_a_child_sees_only_its_own_profile_in_contexts(
    client: httpx.AsyncClient, container: Container
) -> None:
    account, _, sibling, trainer, _ = await family(client, container)
    login = await create_user(container, Role.PLAYER, username=f"kid_{secrets.token_hex(4)}")
    child = await create_player_profile(container, account.id, login_id=login.id, dependent=True)
    for profile in (child, sibling):
        await link(container, trainer.id, profile)

    response = await client.get("/api/v1/me/contexts", headers=await sign_in(client, login))

    profiles = response.json()["items"][0]["player_profiles"]
    assert [p["id"] for p in profiles] == [str(child)]


async def test_unlinking_a_trainer_that_was_never_linked_is_not_found(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, child, trainer, auth = await family(client, container)
    url = f"{PLAYERS}/{child}/trainers/{trainer.id}"
    assert (await client.delete(url, headers=auth)).status_code == 404
