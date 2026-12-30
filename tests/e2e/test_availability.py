import asyncio
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select, update

from app.bootstrap import Container
from app.core.enums import LinkStatus, Role, UserStatus
from app.models.identity import CoachProfile, PlayerProfile, User
from tests.factories import (
    Account,
    Family,
    create_coach,
    create_player_profile,
    create_trainer,
    create_user,
    family,
    link,
    sign_in,
)

MINE = "/api/v1/me/availability"
Windows = list[dict[str, Any]]


def window(weekday: int, start: str, end: str, **extra: object) -> dict[str, Any]:
    return {
        "weekday": weekday,
        "start_time": f"{start}:00",
        "end_time": f"{end}:00",
        "is_available": True,
        **extra,
    }


WEEK = [window(0, "16:00", "18:00"), window(2, "09:00", "10:30", is_available=False)]


def of_dependent(profile_id: UUID) -> str:
    return f"/api/v1/me/players/{profile_id}/availability"


def of_player(profile_id: UUID) -> str:
    return f"/api/v1/trainer/players/{profile_id}/availability"


def of_coach(coach_id: UUID) -> str:
    return f"/api/v1/trainer/coaches/{coach_id}/availability"


async def put(
    client: httpx.AsyncClient, url: str, auth: dict[str, str], windows: Windows
) -> httpx.Response:
    return await client.put(url, json={"windows": windows}, headers=auth)


async def coach_id_of(container: Container, coach: Account) -> UUID:
    async with container.db.transaction() as session:
        found = await session.scalar(
            select(CoachProfile.id).where(CoachProfile.user_id == coach.id)
        )
    assert found
    return found


@pytest.mark.parametrize("who", ["player", "child", "coach"])
async def test_own_week_is_saved_replaced_and_cleared(
    client: httpx.AsyncClient, container: Container, who: str
) -> None:
    f = await family(container)
    coach = await create_coach(container, f.trainer.id)
    account = {"player": f.parent, "child": f.child, "coach": coach}[who]
    auth = await sign_in(client, account)

    saved = await put(client, MINE, auth, WEEK)
    read = await client.get(MINE, headers=auth)
    replaced = await put(client, MINE, auth, [window(4, "08:00", "09:00")])
    cleared = await put(client, MINE, auth, [])

    assert saved.status_code == 200, saved.text
    assert read.json() == {"timezone": "UTC", "windows": WEEK} == saved.json()
    assert replaced.json()["windows"] == [window(4, "08:00", "09:00")]
    assert (
        cleared.json()["windows"] == [] == (await client.get(MINE, headers=auth)).json()["windows"]
    )


@pytest.mark.parametrize(
    ("windows", "code"),
    [
        ([window(0, "16:00", "18:00"), window(0, "17:00", "19:00")], "OVERLAPPING_WINDOWS"),
        ([window(0, "18:00", "18:00")], "VALIDATION_ERROR"),
        ([window(0, "19:00", "18:00")], "VALIDATION_ERROR"),
        ([window(7, "16:00", "18:00")], "VALIDATION_ERROR"),
        ([window(0, "16:00", "18:00", start_time="16:00:00+02:00")], "VALIDATION_ERROR"),
    ],
)
async def test_bad_windows_are_refused_and_the_old_week_stays(
    client: httpx.AsyncClient, container: Container, windows: Windows, code: str
) -> None:
    f = await family(container)
    auth = await sign_in(client, f.parent)
    await put(client, MINE, auth, WEEK)

    refused = await put(client, MINE, auth, windows)

    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == code
    assert (await client.get(MINE, headers=auth)).json()["windows"] == WEEK


async def test_ten_parallel_replacements_leave_exactly_one_of_them(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    auth = await sign_in(client, f.parent)
    # Different weekdays too: without a lock the result would be a union, not a refusal.
    weeks = [[window(n % 7, f"{n:02d}:00", f"{n:02d}:30")] for n in range(10)]

    got = await asyncio.gather(*(put(client, MINE, auth, week) for week in weeks))

    assert [r.status_code for r in got] == [200] * 10
    assert (await client.get(MINE, headers=auth)).json()["windows"] in weeks


async def test_parent_and_child_share_one_week(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    parent, child = await sign_in(client, f.parent), await sign_in(client, f.child)
    url = of_dependent(f.child_profile_id)

    await put(client, url, parent, WEEK)
    seen_by_child = (await client.get(MINE, headers=child)).json()["windows"]
    await put(client, MINE, child, [window(5, "10:00", "11:00")])
    seen_by_parent = (await client.get(url, headers=parent)).json()["windows"]

    assert seen_by_child == WEEK
    assert seen_by_parent == [window(5, "10:00", "11:00")]


async def test_trainer_reads_a_linked_player_and_an_own_coach(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    coach = await create_coach(container, f.trainer.id)
    await put(client, MINE, await sign_in(client, f.child), WEEK)
    await put(client, MINE, await sign_in(client, coach), WEEK[:1])
    auth = await sign_in(client, f.trainer)

    player = await client.get(of_player(f.child_profile_id), headers=auth)
    read = await client.get(of_coach(await coach_id_of(container, coach)), headers=auth)

    assert player.json()["windows"] == WEEK
    assert read.json()["windows"] == WEEK[:1]


async def test_other_families_and_trainers_find_nothing(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    coach = await create_coach(container, f.trainer.id)
    coach_id = await coach_id_of(container, coach)
    other = await create_user(container, Role.PLAYER)
    await create_player_profile(container, other.id)
    stranger = await create_trainer(container)
    theirs = await sign_in(client, other)
    outsider = await sign_in(client, stranger)
    parent = await sign_in(client, f.parent)
    async with container.db.transaction() as session:
        own = await session.scalar(
            select(PlayerProfile.id).where(
                PlayerProfile.owner_user_id == f.parent.id, ~PlayerProfile.is_dependent
            )
        )
    assert own

    refused = [
        await client.get(of_dependent(f.child_profile_id), headers=theirs),
        await put(client, of_dependent(f.child_profile_id), theirs, WEEK),
        await client.get(of_dependent(own), headers=parent),
        await client.get(of_player(f.child_profile_id), headers=outsider),
        await client.get(of_coach(coach_id), headers=outsider),
    ]

    assert [r.status_code for r in refused] == [404] * len(refused)


async def test_ended_links_children_and_coaches_are_not_found(
    client: httpx.AsyncClient, container: Container
) -> None:
    f: Family = await family(container)
    unlinked = await create_user(container, Role.PLAYER)
    profile = await create_player_profile(container, unlinked.id)
    await link(container, f.trainer.id, profile, LinkStatus.INACTIVE)
    coach = await create_coach(container, f.trainer.id, active=False)
    trainer, parent = await sign_in(client, f.trainer), await sign_in(client, f.parent)

    inactive_link = await client.get(of_player(profile), headers=trainer)
    old_coach = await client.get(of_coach(await coach_id_of(container, coach)), headers=trainer)
    await client.delete(f"/api/v1/me/players/{f.child_profile_id}", headers=parent)
    removed = [
        await client.get(of_dependent(f.child_profile_id), headers=parent),
        await client.get(of_player(f.child_profile_id), headers=trainer),
    ]

    assert [r.status_code for r in (inactive_link, old_coach, *removed)] == [404] * 4


async def test_coach_of_an_inactive_trainer_has_no_availability(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    coach = await create_coach(container, trainer.id)
    async with container.db.transaction() as session:
        await session.execute(
            update(User).where(User.id == trainer.id).values(status=UserStatus.INACTIVE)
        )

    got = await client.get(MINE, headers=await sign_in(client, coach))

    assert got.status_code == 404


async def test_roles_without_the_right_are_refused(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    coach = await create_coach(container, f.trainer.id)
    unverified = await create_coach(container, f.trainer.id, verified=False)
    child, trainer = await sign_in(client, f.child), await sign_in(client, f.trainer)

    refused = [
        await client.get(of_dependent(f.child_profile_id), headers=child),
        await client.get(of_player(f.child_profile_id), headers=child),
        await client.get(MINE, headers=trainer),
        await put(client, MINE, trainer, WEEK),
        await client.get(of_player(f.child_profile_id), headers=await sign_in(client, coach)),
        await client.get(MINE, headers=await sign_in(client, unverified)),
    ]

    assert [r.status_code for r in refused] == [403] * len(refused)
    assert refused[-1].json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
