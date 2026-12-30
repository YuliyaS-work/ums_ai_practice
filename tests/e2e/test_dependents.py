import asyncio
import secrets
from datetime import date
from uuid import UUID

import httpx
import pytest

from app.bootstrap import Container
from app.core.enums import Role
from tests.factories import (
    Account,
    create_player_profile,
    create_trainer,
    create_user,
    link,
    sign_in,
)
from tests.support import FakeClock

PLAYERS = "/api/v1/me/players"


def kid(**extra: object) -> dict[str, object]:
    return {"display_name": "Mia Lee", "birth_date": "2015-03-01", "gender": "female", **extra}


async def parent(
    client: httpx.AsyncClient, container: Container
) -> tuple[Account, UUID, dict[str, str]]:
    account = await create_user(container, Role.PLAYER)
    profile = await create_player_profile(container, account.id)
    return account, profile, await sign_in(client, account)


async def test_parent_creates_reads_and_edits_a_dependent(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, own, auth = await parent(client, container)
    mine, foreign = await create_trainer(container), await create_trainer(container)
    await link(container, mine.id, own)

    refused = await client.post(PLAYERS, json=kid(trainer_ids=[str(foreign.id)]), headers=auth)
    made = await client.post(PLAYERS, json=kid(trainer_ids=[str(mine.id)]), headers=auth)

    assert refused.status_code == 404 and made.status_code == 201
    assert [t["source"] for t in made.json()["trainers"]] == ["share_link"]
    assert "skill_level" not in made.text
    url = f"{PLAYERS}/{made.json()['id']}"
    assert (await client.get(url, headers=auth)).json() == made.json()
    assert len((await client.get(PLAYERS, headers=auth)).json()["items"]) == 1
    patched = await client.patch(
        url, json={"school": "North", "token_spend_requires_approval": False}, headers=auth
    )
    assert patched.json()["school"] == "North"
    assert patched.json()["display_name"] == "Mia Lee"
    assert (await client.patch(url, json={"gender": None}, headers=auth)).status_code == 422
    assert (await client.get(f"{PLAYERS}/{own}", headers=auth)).status_code == 404
    _, _, other = await parent(client, container)
    assert (await client.get(url, headers=other)).status_code == 404


async def test_another_parent_cannot_change_a_child(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, auth = await parent(client, container)
    url = f"{PLAYERS}/{(await client.post(PLAYERS, json=kid(), headers=auth)).json()['id']}"
    before = (await client.get(url, headers=auth)).json()
    _, own, other = await parent(client, container)
    trainer = await create_trainer(container)
    await link(container, trainer.id, own)  # a trainer the other family really has

    refused = [
        await client.patch(url, json={"school": "South"}, headers=other),
        await client.delete(url, headers=other),
        await client.post(f"{url}/trainers", json={"trainer_id": str(trainer.id)}, headers=other),
    ]

    assert [r.status_code for r in refused] == [404, 404, 404]
    assert (await client.get(url, headers=auth)).json() == before


async def test_a_child_login_may_not_manage_players(
    client: httpx.AsyncClient, container: Container
) -> None:
    account, _, _ = await parent(client, container)
    login = await create_user(container, Role.PLAYER, username=f"kid_{secrets.token_hex(4)}")
    child = await create_player_profile(container, account.id, login_id=login.id, dependent=True)
    auth = await sign_in(client, login)
    url = f"{PLAYERS}/{child}"

    refused = [
        await client.get(PLAYERS, headers=auth),
        await client.post(PLAYERS, json=kid(), headers=auth),
        await client.get(url, headers=auth),
        await client.patch(url, json={"school": "South"}, headers=auth),
        await client.delete(url, headers=auth),
        await client.post(f"{url}/trainers", json={"trainer_id": str(child)}, headers=auth),
        await client.delete(f"{url}/trainers/{child}", headers=auth),
    ]

    assert [r.status_code for r in refused] == [403] * len(refused)


# 1 January is never after today, so the age is exactly `years`.
@pytest.mark.parametrize(("years", "status"), [(0, 422), (1, 201), (18, 201), (19, 422)])
async def test_dependent_age_is_1_to_18(
    client: httpx.AsyncClient, container: Container, clock: FakeClock, years: int, status: int
) -> None:
    _, _, auth = await parent(client, container)
    born = date(clock.now().year - years, 1, 1)
    response = await client.post(PLAYERS, json=kid(birth_date=born.isoformat()), headers=auth)
    assert response.status_code == status


async def test_duplicates_need_consent_even_in_parallel(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, auth = await parent(client, container)
    got = await asyncio.gather(*(client.post(PLAYERS, json=kid(), headers=auth) for _ in range(5)))
    assert sorted(r.status_code for r in got) == [201, 409, 409, 409, 409]
    again = await client.post(
        f"{PLAYERS}?allow_duplicate=true", json=kid(display_name="mia lee"), headers=auth
    )
    assert again.status_code == 201


async def test_birth_date_edit_is_checked_and_the_list_pages(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, auth = await parent(client, container)
    made = [
        (await client.post(PLAYERS, json=kid(display_name=name), headers=auth)).json()["id"]
        for name in ("Mia", "Noa")
    ]

    too_old = await client.patch(
        f"{PLAYERS}/{made[0]}", json={"birth_date": "1990-01-01"}, headers=auth
    )
    first = (await client.get(f"{PLAYERS}?limit=1", headers=auth)).json()
    cursor = first["next_cursor"]
    second = (await client.get(f"{PLAYERS}?limit=1&cursor={cursor}", headers=auth)).json()

    assert too_old.json()["error"]["code"] == "INVALID_AGE"
    assert [p["id"] for p in first["items"] + second["items"]] == made
    assert second["has_more"] is False
