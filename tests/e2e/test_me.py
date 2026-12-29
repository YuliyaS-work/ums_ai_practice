import httpx

from app.bootstrap import Container
from app.core.enums import Role, UserStatus
from app.models.identity import User
from tests.factories import (
    create_coach,
    create_player_profile,
    create_trainer,
    create_user,
    sign_in,
)

ME = "/api/v1/me"


async def test_me_requires_a_token(client: httpx.AsyncClient) -> None:
    for headers in ({}, {"Authorization": "Bearer nonsense"}):
        response = await client.get(ME, headers=headers)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"


async def test_me_reports_trainer_id_for_trainer_and_active_coach(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    coach = await create_coach(container, trainer.id)
    for account in (trainer, coach):
        response = await client.get(ME, headers=await sign_in(client, account))
        assert response.json()["trainer_id"] == str(trainer.id)


async def test_me_marks_a_child_account(client: httpx.AsyncClient, container: Container) -> None:
    parent = await create_user(container, Role.PLAYER)
    child = await create_user(container, Role.PLAYER, username="kid_1")
    profile = await create_player_profile(container, parent.id, login_id=child.id, dependent=True)
    me = (await client.get(ME, headers=await sign_in(client, child))).json()
    assert (me["is_child"], me["player_profile_id"]) == (True, str(profile))
    me = (await client.get(ME, headers=await sign_in(client, parent))).json()
    assert (me["is_child"], me["player_profile_id"]) == (False, None)


async def test_deactivation_takes_effect_on_the_next_request(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER)
    headers = await sign_in(client, account)
    async with container.db.transaction() as session:
        user = await session.get_one(User, account.id)
        user.status = UserStatus.INACTIVE
    assert (await client.get(ME, headers=headers)).status_code == 401


async def test_me_is_allowed_while_a_password_change_is_pending(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER, must_change_password=True)
    response = await client.get(ME, headers=await sign_in(client, account))
    assert response.json()["must_change_password"] is True
