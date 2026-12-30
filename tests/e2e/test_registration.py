import secrets
from collections.abc import Callable
from uuid import UUID

import httpx
import pytest
from sqlalchemy import func, select

from app.bootstrap import Container
from app.core.enums import Role, ShareLinkKind
from app.models.identity import PlayerProfile, ShareLink, User
from tests.factories import create_trainer, create_user, new_email
from tests.fakes import FakeEmailSender
from tests.jobs import queued_jobs, run_email_jobs
from tests.support import new_password

REGISTER = "/api/v1/auth/register"


def person(**extra: object) -> dict[str, object]:
    return {
        "email": new_email(),
        "password": new_password(),
        "first_name": "Sam",
        "last_name": "Lee",
        "personal_data_consent": True,
        **extra,
    }


def player(**extra: object) -> dict[str, object]:
    return person(**{"birth_date": "1990-05-01", "gender": "undisclosed", **extra})


async def static_link(container: Container, trainer_id: UUID) -> ShareLink:
    return await container.share_links.issue(
        trainer_id, kind=ShareLinkKind.PLAYER_STATIC, target_email=None
    )


async def coach_link(container: Container, trainer_id: UUID, email: str | None) -> ShareLink:
    return await container.share_links.issue(
        trainer_id, kind=ShareLinkKind.COACH_UNIQUE, target_email=email
    )


async def test_player_registers_and_is_linked(
    client: httpx.AsyncClient, container: Container, mailbox: FakeEmailSender
) -> None:
    trainer = await create_trainer(container)
    link = await static_link(container, trainer.id)

    response = await client.post(f"{REGISTER}?share_code={link.code}", json=player())

    assert response.status_code == 201, response.text
    user = response.json()["user"]
    assert user["status"] == "active" and user["is_email_verified"] is False
    assert user["player_profile_id"]
    assert {name for name, _ in await queued_jobs(container)} == {
        "send_verification_email",
        "send_welcome_email",
    }
    await run_email_jobs(container)
    assert len(mailbox.sent) == 2


async def test_a_static_link_deactivated_during_hashing_creates_nothing(
    client: httpx.AsyncClient, container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = await static_link(container, (await create_trainer(container)).id)
    hash_password = container.passwords.hash

    async def deactivate_then_hash(password: str) -> str:
        async with container.db.transaction() as session:
            (await session.get_one(ShareLink, link.id)).is_active = False
        return await hash_password(password)

    monkeypatch.setattr(container.passwords, "hash", deactivate_then_hash)
    data = player()

    response = await client.post(f"{REGISTER}?share_code={link.code}", json=data)

    assert response.status_code == 404, response.text
    async with container.db.transaction() as session:
        query = select(func.count()).select_from(User).where(User.email == data["email"])
        assert await session.scalar(query) == 0
    assert await queued_jobs(container) == []


async def test_invited_coach_registers_and_other_cases_are_refused(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    taken = await create_user(container, Role.PLAYER)
    email = new_email()
    link = await coach_link(container, trainer.id, email)
    url = f"{REGISTER}?share_code={link.code}"

    wrong = await client.post(url, json=person())
    assert wrong.json()["error"]["code"] == "LINK_EMAIL_MISMATCH"
    theirs = await coach_link(container, trainer.id, taken.email)
    refused = await client.post(
        f"{REGISTER}?share_code={theirs.code}", json=person(email=taken.email)
    )
    assert refused.json()["error"]["code"] == "EMAIL_HAS_OTHER_ROLE"
    ok = await client.post(url, json=person(email=email.upper()))
    assert ok.status_code == 201
    assert ok.json()["user"]["role"] == "coach"
    assert ok.json()["user"]["trainer_id"] == str(trainer.id)


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        (lambda: player(birth_date="2015-01-01"), 422, "INVALID_AGE"),
        (lambda: person(), 422, "VALIDATION_ERROR"),
        (lambda: player(password=secrets.token_hex(4)), 422, "WEAK_PASSWORD"),
    ],
)
async def test_bad_player_registrations_create_nothing(
    client: httpx.AsyncClient,
    container: Container,
    body: Callable[[], dict[str, object]],
    status: int,
    code: str,
) -> None:
    link = await static_link(container, (await create_trainer(container)).id)
    response = await client.post(f"{REGISTER}?share_code={link.code}", json=body())
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    async with container.db.transaction() as session:
        assert await session.scalar(select(func.count()).select_from(PlayerProfile)) == 0


@pytest.mark.parametrize("consent", ["omitted", None, False, "true", 1])
@pytest.mark.parametrize("role", [Role.PLAYER, Role.COACH])
async def test_registration_without_consent_creates_nothing(
    client: httpx.AsyncClient, container: Container, role: Role, consent: object
) -> None:
    trainer = await create_trainer(container)
    if role is Role.COACH:
        data = person()
        link = await coach_link(container, trainer.id, str(data["email"]))
    else:
        data = player()
        link = await static_link(container, trainer.id)
    if consent == "omitted":
        del data["personal_data_consent"]
    else:
        data["personal_data_consent"] = consent

    response = await client.post(f"{REGISTER}?share_code={link.code}", json=data)

    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert [f["field"] for f in error["details"]["fields"]] == ["personal_data_consent"]
    async with container.db.transaction() as session:
        query = select(func.count()).select_from(User).where(User.email == data["email"])
        assert await session.scalar(query) == 0
        assert (await session.get_one(ShareLink, link.id)).use_count == 0
    assert await queued_jobs(container) == []


@pytest.mark.parametrize("role", [Role.PLAYER, Role.COACH])
async def test_registration_stores_when_consent_was_given(
    client: httpx.AsyncClient, container: Container, role: Role
) -> None:
    trainer = await create_trainer(container)
    if role is Role.COACH:
        data = person()
        link = await coach_link(container, trainer.id, str(data["email"]))
    else:
        data = player()
        link = await static_link(container, trainer.id)
    before = container.clock.now()

    response = await client.post(f"{REGISTER}?share_code={link.code}", json=data)

    assert response.status_code == 201, response.text
    async with container.db.transaction() as session:
        user = await session.get_one(User, UUID(response.json()["user"]["id"]))
        assert user.personal_data_consent_at is not None
        assert before <= user.personal_data_consent_at <= container.clock.now()


async def test_registration_hides_why_a_code_is_invalid(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    off = await static_link(container, trainer.id)
    await container.share_links.deactivate(trainer.id, off.id)
    known = await create_user(container, Role.PLAYER)
    answers = [
        await client.post(f"{REGISTER}?share_code={code}", json=player(email=known.email))
        for code in (off.code, secrets.token_urlsafe(16), "x")
    ]
    assert {a.status_code for a in answers} == {404}
    assert len({a.text for a in answers}) == 1


async def test_existing_email_is_told_to_log_in(
    client: httpx.AsyncClient, container: Container
) -> None:
    link = await static_link(container, (await create_trainer(container)).id)
    known = await create_user(container, Role.PLAYER)
    response = await client.post(
        f"{REGISTER}?share_code={link.code}", json=player(email=known.email)
    )
    assert response.status_code == 409
    assert response.json()["error"]["details"] == {"action": "login_then_redeem"}


async def test_registration_is_limited_per_address(
    client: httpx.AsyncClient, container: Container
) -> None:
    assert container.settings.register_limit_per_ip == "60/hour"
    container.settings = container.settings.model_copy(update={"register_limit_per_ip": "2/hour"})
    url = f"{REGISTER}?share_code={secrets.token_urlsafe(16)}"

    answers = [(await client.post(url, json=player())).status_code for _ in range(3)]

    assert answers == [404, 404, 429]
