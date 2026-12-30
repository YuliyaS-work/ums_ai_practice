import secrets
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select

from app.bootstrap import Container
from app.core.enums import Role, UserStatus
from app.core.errors import NotAuthenticatedError
from app.models.identity import CoachProfile, ShareLink, User
from app.services.auth_service import ClientInfo
from app.services.registration_service import Registration
from tests.e2e.test_registration import REGISTER, coach_link, static_link
from tests.factories import (
    Account,
    create_coach,
    create_player_profile,
    create_trainer,
    create_user,
    sign_in,
)
from tests.fakes import FakeEmailSender
from tests.jobs import queued_jobs, run_email_jobs


async def redeem(
    client: httpx.AsyncClient,
    account: Account,
    link: ShareLink,
    body: dict[str, object] | None = None,
) -> httpx.Response:
    return await client.post(
        f"{REGISTER}?share_code={link.code}", json=body, headers=await sign_in(client, account)
    )


async def adult(container: Container, *, verified: bool = True) -> tuple[Account, UUID]:
    account = await create_user(container, Role.PLAYER, verified=verified)
    return account, await create_player_profile(container, account.id)


async def verify_email(container: Container, user_id: UUID) -> None:
    async with container.db.transaction() as session:
        (await session.get_one(User, user_id)).is_email_verified = True


async def test_player_redeems_once_and_again(
    client: httpx.AsyncClient, container: Container
) -> None:
    link = await static_link(container, (await create_trainer(container)).id)
    account, profile = await adult(container)
    for _ in range(2):
        response = await redeem(client, account, link)
        assert response.status_code == 200, response.text
        assert response.json()["player_profile_ids"] == [str(profile)]
    async with container.db.transaction() as session:
        assert (await session.get_one(ShareLink, link.id)).use_count == 1


async def test_parent_chooses_which_profiles_to_link(
    client: httpx.AsyncClient, container: Container
) -> None:
    link = await static_link(container, (await create_trainer(container)).id)
    account, _ = await adult(container)
    kid = await create_player_profile(container, account.id, dependent=True)
    _, stranger = await adult(container)

    cases: list[tuple[dict[str, object] | None, int]] = [
        (None, 422),
        ({"player_profile_ids": []}, 422),
        ({"player_profile_ids": [str(stranger)]}, 404),
        ({"player_profile_ids": [str(kid)]}, 200),
    ]
    for body, status in cases:
        assert (await redeem(client, account, link, body)).status_code == status


@pytest.mark.parametrize(
    ("who", "kind", "code"),
    [
        ("unverified", "player", "EMAIL_NOT_VERIFIED"),
        ("coach", "player", "WRONG_LINK_KIND"),
        ("player", "coach", "EMAIL_HAS_OTHER_ROLE"),
        ("busy_coach", "coach", "COACH_ALREADY_ASSIGNED"),
    ],
)
async def test_refused_redemptions(
    client: httpx.AsyncClient, container: Container, who: str, kind: str, code: str
) -> None:
    trainer, other = await create_trainer(container), await create_trainer(container)
    if who in ("coach", "busy_coach"):
        account = await create_coach(container, other.id)
        await verify_email(container, account.id)
    else:
        account, _ = await adult(container, verified=who == "player")
    link = (
        await static_link(container, trainer.id)
        if kind == "player"
        else await coach_link(container, trainer.id, account.email)
    )
    response = await redeem(client, account, link)
    assert response.json()["error"]["code"] == code


async def test_a_returning_coach_gets_the_old_row_back(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    coach = await create_coach(container, trainer.id, active=False)
    await verify_email(container, coach.id)

    response = await redeem(client, coach, await coach_link(container, trainer.id, coach.email))

    assert response.status_code == 200, response.text
    async with container.db.transaction() as session:
        rows = await session.scalars(select(CoachProfile).where(CoachProfile.user_id == coach.id))
        assert [(r.trainer_id, r.is_active) for r in rows] == [(trainer.id, True)]


async def test_an_account_deactivated_after_authentication_cannot_redeem(
    container: Container,
) -> None:
    link = await static_link(container, (await create_trainer(container)).id)
    account, _ = await adult(container)
    async with container.db.transaction() as session:
        (await session.get_one(User, account.id)).status = UserStatus.INACTIVE

    with pytest.raises(NotAuthenticatedError):
        await container.registration.redeem(link.code, account.id, Registration(), ClientInfo())


async def test_free_coach_joins_a_trainer(client: httpx.AsyncClient, container: Container) -> None:
    old, new = await create_trainer(container), await create_trainer(container)
    coach = await create_coach(container, old.id, active=False)
    await verify_email(container, coach.id)
    response = await redeem(client, coach, await coach_link(container, new.id, coach.email))
    assert response.json() == {"trainer_id": str(new.id), "player_profile_ids": []}


async def test_trainer_cannot_accept_an_invitation(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    response = await redeem(client, trainer, await static_link(container, trainer.id))
    assert response.status_code == 403


async def test_child_is_refused_and_the_parent_is_told(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    trainer = await create_trainer(container)
    link = await static_link(container, trainer.id)
    parent, _ = await adult(container)
    child = await create_user(container, Role.PLAYER, username=f"kid_{secrets.token_hex(4)}")
    await create_player_profile(container, parent.id, login_id=child.id, dependent=True)

    for _ in range(2):
        response = await redeem(client, child, link)
        assert response.json()["error"]["code"] == "CHILD_CANNOT_REDEEM"

    assert [n for n, _ in await queued_jobs(container)] == ["notify_parent_share_link_blocked"]
    await run_email_jobs(container)
    assert mailbox.sent[0].to == parent.email


@pytest.mark.parametrize("consent", [True, False])
@pytest.mark.parametrize("role", [Role.PLAYER, Role.COACH])
async def test_a_signed_in_redemption_refuses_the_consent_field(
    client: httpx.AsyncClient, container: Container, role: Role, consent: bool
) -> None:
    trainer = await create_trainer(container)
    if role is Role.COACH:
        account = await create_coach(container, trainer.id, active=False)
        await verify_email(container, account.id)
        link = await coach_link(container, trainer.id, account.email)
    else:
        account, _ = await adult(container)
        link = await static_link(container, trainer.id)

    response = await redeem(client, account, link, {"personal_data_consent": consent})

    assert response.status_code == 422, response.text
    fields = response.json()["error"]["details"]["fields"]
    assert [f["field"] for f in fields] == ["personal_data_consent"]
    async with container.db.transaction() as session:
        assert (await session.get_one(ShareLink, link.id)).use_count == 0
        assert (await session.get_one(User, account.id)).personal_data_consent_at is None
