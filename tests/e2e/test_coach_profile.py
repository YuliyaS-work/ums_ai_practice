import httpx
import pytest

from app.bootstrap import Container
from app.core.enums import Role
from tests.factories import create_coach, create_trainer, create_user, sign_in

PROFILE = "/api/v1/me/coach-profile"


async def test_coach_reads_and_edits_the_coach_profile(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    headers = await sign_in(client, await create_coach(container, trainer.id))
    empty = (await client.get(PROFILE, headers=headers)).json()
    assert empty["trainer_id"] == str(trainer.id)
    assert (empty["bio"], empty["certifications"], empty["is_public"]) == (None, [], False)

    body = {"bio": "Ten years", "certifications": [" FIBA "], "is_public": True}
    response = await client.patch(PROFILE, json=body, headers=headers)
    assert response.status_code == 200, response.text
    cleared = (await client.patch(PROFILE, json={"bio": None}, headers=headers)).json()
    assert (cleared["bio"], cleared["certifications"], cleared["is_public"]) == (
        None,
        ["FIBA"],
        True,
    )


@pytest.mark.parametrize(
    "body",
    [
        {"certifications": None},
        {"certifications": [""]},
        {"certifications": ["a\u0000b"]},
        {"certifications": ["x"] * 21},
        {"is_public": None},
        {"bio": "x" * 2001},
        {"is_active": False},
        {"trainer_id": "00000000-0000-0000-0000-000000000000"},
    ],
    ids=[
        "null-list",
        "empty-item",
        "nul-item",
        "too-many",
        "null-flag",
        "long-bio",
        "is-active",
        "trainer-id",
    ],
)
async def test_coach_profile_refuses(
    client: httpx.AsyncClient, container: Container, body: dict[str, object]
) -> None:
    trainer = await create_trainer(container)
    headers = await sign_in(client, await create_coach(container, trainer.id))
    assert (await client.patch(PROFILE, json=body, headers=headers)).status_code == 422


async def test_coach_profile_access(client: httpx.AsyncClient, container: Container) -> None:
    trainer = await create_trainer(container)
    cases = [
        (await create_coach(container, trainer.id, active=False), 404),
        (await create_coach(container, trainer.id, verified=False), 403),
        (await create_user(container, Role.PLAYER), 403),
        (trainer, 403),
    ]
    for account, status in cases:
        headers = await sign_in(client, account)
        assert (await client.get(PROFILE, headers=headers)).status_code == status
        assert (await client.patch(PROFILE, json={}, headers=headers)).status_code == status
