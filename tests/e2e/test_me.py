from uuid import UUID

import httpx
import pytest

from app.bootstrap import Container
from app.core.enums import Role, UserStatus
from app.models.identity import PlayerProfile, User
from tests.factories import (
    create_coach,
    create_player_profile,
    create_trainer,
    create_user,
    family,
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


async def test_patch_me_changes_only_supplied_fields(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER)
    headers = await sign_in(client, account)
    body: dict[str, str | None] = {"first_name": "Ann", "phone": "+48123456789", "school": "North"}
    assert (await client.patch(ME, json=body, headers=headers)).status_code == 200
    body = {"school": None, "timezone": "Europe/Warsaw"}
    profile = (await client.patch(ME, json=body, headers=headers)).json()["profile"]
    assert profile == {
        "first_name": "Ann",
        "last_name": "User",
        "phone": "+48123456789",
        "school": None,
        "timezone": "Europe/Warsaw",
        "avatar_url": None,
    }


@pytest.mark.parametrize(
    "body",
    [
        {"role": "super_admin"},
        {"status": "active"},
        {"email": "other@example.com"},
        {"first_name": None},
        {"last_name": ""},
        {"timezone": None},
        {"timezone": "Mars/Base"},
        {"phone": "12345"},
        {"school": "a\u0000b"},
    ],
)
async def test_patch_me_refuses(
    client: httpx.AsyncClient, container: Container, body: dict[str, object]
) -> None:
    account = await create_user(container, Role.PLAYER)
    response = await client.patch(ME, json=body, headers=await sign_in(client, account))
    assert response.status_code == 422


async def test_child_may_edit_school_and_timezone_only(
    client: httpx.AsyncClient, container: Container
) -> None:
    kin = await family(container)
    headers = await sign_in(client, kin.child)
    ok = await client.patch(ME, json={"school": "North", "timezone": "UTC"}, headers=headers)
    assert ok.status_code == 200
    refused = await client.patch(ME, json={"school": "South", "first_name": "X"}, headers=headers)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "FIELD_NOT_ALLOWED"
    assert refused.json()["error"]["details"] == {"fields": ["first_name"]}
    assert (await client.get(ME, headers=headers)).json()["profile"]["school"] == "North"


async def test_renaming_renames_the_own_player_profile_only(
    client: httpx.AsyncClient, container: Container
) -> None:
    kin = await family(container)
    headers = await sign_in(client, kin.parent)
    own_id = (await client.get(ME, headers=headers)).json()["player_profile_id"]
    await client.patch(ME, json={"first_name": "Ann", "last_name": "Lee"}, headers=headers)
    async with container.db.transaction() as session:
        own = await session.get_one(PlayerProfile, UUID(own_id))
        child = await session.get_one(PlayerProfile, kin.child_profile_id)
    assert (own.display_name, child.display_name) == ("Ann Lee", "Player")


async def test_patch_me_waits_for_a_pending_password_change(
    client: httpx.AsyncClient, container: Container
) -> None:
    account = await create_user(container, Role.PLAYER, must_change_password=True)
    response = await client.patch(ME, json={}, headers=await sign_in(client, account))
    assert response.json()["error"]["code"] == "PASSWORD_CHANGE_REQUIRED"


async def test_a_childs_school_is_shared_with_the_parent(
    client: httpx.AsyncClient, container: Container
) -> None:
    kin = await family(container)
    parent, child = await sign_in(client, kin.parent), await sign_in(client, kin.child)
    player = f"/api/v1/me/players/{kin.child_profile_id}"

    edited = await client.patch(ME, json={"school": "North"}, headers=child)
    assert edited.json()["profile"]["school"] == "North"
    assert (await client.get(player, headers=parent)).json()["school"] == "North"

    await client.patch(player, json={"school": "South"}, headers=parent)
    assert (await client.get(ME, headers=child)).json()["profile"]["school"] == "South"

    await client.patch(ME, json={"school": None}, headers=child)
    assert (await client.get(player, headers=parent)).json()["school"] is None
