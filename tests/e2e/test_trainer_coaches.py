import httpx

from app.bootstrap import Container
from app.core.enums import Role
from tests.factories import create_coach, create_trainer, create_user, sign_in

COACHES = "/api/v1/trainer/coaches"


async def test_trainer_lists_own_coaches_and_can_read_their_availability(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    coach = await create_coach(container, trainer.id)
    await create_coach(container, (await create_trainer(container)).id)
    former = await create_coach(container, trainer.id, active=False)
    headers = await sign_in(client, trainer)

    page = (await client.get(COACHES, headers=headers)).json()
    [item] = page["items"]
    assert (item["user_id"], item["email"]) == (str(coach.id), coach.email)
    assert (item["first_name"], item["last_name"], item["phone"]) == ("Test", "User", None)
    assert (page["has_more"], page["next_cursor"]) == (False, None)
    availability = await client.get(f"{COACHES}/{item['id']}/availability", headers=headers)
    assert availability.status_code == 200

    inactive = (await client.get(f"{COACHES}?is_active=false", headers=headers)).json()
    assert [i["user_id"] for i in inactive["items"]] == [str(former.id)]


async def test_coach_list_pages(client: httpx.AsyncClient, container: Container) -> None:
    trainer = await create_trainer(container)
    ids = [str((await create_coach(container, trainer.id)).id) for _ in range(3)]
    headers = await sign_in(client, trainer)
    first = (await client.get(f"{COACHES}?limit=2", headers=headers)).json()
    second = await client.get(f"{COACHES}?limit=2&cursor={first['next_cursor']}", headers=headers)
    seen = [i["user_id"] for i in first["items"] + second.json()["items"]]
    assert seen == ids
    assert first["has_more"] is True


async def test_coach_list_is_for_trainers(client: httpx.AsyncClient, container: Container) -> None:
    trainer = await create_trainer(container)
    for account in (
        await create_coach(container, trainer.id),
        await create_user(container, Role.PLAYER),
        await create_user(container, Role.SUPER_ADMIN),
    ):
        response = await client.get(COACHES, headers=await sign_in(client, account))
        assert response.status_code == 403
