import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import func, select

from app.bootstrap import Container
from app.core.enums import Role, UserStatus
from app.models.admin import AuditAction, AuditLog
from app.models.identity import Profile, TrainerProfile, User
from tests.factories import create_coach, create_trainer, create_user, sign_in
from tests.jobs import queued_jobs

TRAINERS = "/api/v1/admin/users/trainers"


def request_body(**overrides: object) -> dict[str, object]:
    unique = uuid.uuid4().hex
    body: dict[str, object] = {
        "email": f"{unique}@example.com",
        "first_name": "Bob",
        "last_name": "Ray",
        "business_name": "Hoops",
        "slug": f"hoops-{unique}",
    }
    return body | overrides


async def admin_headers(client: httpx.AsyncClient, container: Container) -> dict[str, str]:
    return await sign_in(client, await create_user(container, Role.SUPER_ADMIN))


async def count(container: Container, model: type) -> int:
    async with container.db.transaction() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_a_super_admin_provisions_a_pending_trainer(
    client: httpx.AsyncClient, container: Container
) -> None:
    headers = await admin_headers(client, container)
    body = request_body(phone="+15550100200")

    response = await client.post(TRAINERS, json=body, headers=headers)

    assert response.status_code == 201, response.text
    created = response.json()
    assert created == {
        "id": created["id"],
        "email": body["email"],
        "business_name": "Hoops",
        "slug": body["slug"],
        "status": "pending",
    }
    trainer_id = uuid.UUID(created["id"])
    async with container.db.transaction() as session:
        user = await session.get(User, trainer_id)
        profile = await session.get(Profile, trainer_id)
        trainer = await session.get(TrainerProfile, trainer_id)
        [audit] = await session.scalars(
            select(AuditLog).where(AuditLog.action == AuditAction.TRAINER_CREATED)
        )
    assert user is not None and profile is not None and trainer is not None
    assert (user.role, user.status) == (Role.TRAINER, UserStatus.PENDING)
    assert user.must_change_password and not user.is_email_verified
    assert profile.phone == "+15550100200"
    assert (audit.subject_id, audit.trainer_id) == (trainer_id, trainer_id)
    assert await queued_jobs(container) == [("send_trainer_invite", {"user_id": str(trainer_id)})]


@pytest.mark.parametrize(("duplicated", "code"), [("email", "EMAIL_TAKEN"), ("slug", "SLUG_TAKEN")])
async def test_a_duplicate_leaves_no_rows(
    client: httpx.AsyncClient, container: Container, duplicated: str, code: str
) -> None:
    headers = await admin_headers(client, container)
    first = request_body()
    assert (await client.post(TRAINERS, json=first, headers=headers)).status_code == 201
    before = [await count(container, model) for model in (User, Profile, TrainerProfile)]
    value = str(first[duplicated]).upper() if duplicated == "email" else first[duplicated]

    response = await client.post(
        TRAINERS, json=request_body(**{duplicated: value}), headers=headers
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code
    assert [await count(container, m) for m in (User, Profile, TrainerProfile)] == before
    assert len(await queued_jobs(container)) == 1


async def test_parallel_requests_for_one_email_create_one_trainer(
    client: httpx.AsyncClient, container: Container
) -> None:
    headers = await admin_headers(client, container)
    email = f"{uuid.uuid4().hex}@example.com"
    responses = await asyncio.gather(
        *(client.post(TRAINERS, json=request_body(email=email), headers=headers) for _ in range(5))
    )
    assert sorted(r.status_code for r in responses) == [201, 409, 409, 409, 409]
    assert await count(container, TrainerProfile) == 1


async def test_only_a_super_admin_may_provision(
    client: httpx.AsyncClient, container: Container
) -> None:
    trainer = await create_trainer(container)
    accounts = [
        trainer,
        await create_coach(container, trainer.id),
        await create_user(container, Role.PLAYER),
    ]
    for account in accounts:
        headers = await sign_in(client, account)
        response = await client.post(TRAINERS, json=request_body(), headers=headers)
        assert response.status_code == 403, account
    assert (await client.post(TRAINERS, json=request_body())).status_code == 401


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("email", "not-an-email"),
        ("slug", "Has Spaces"),
        ("phone", "0100"),
        ("business_name", ""),
        ("role", "super_admin"),
    ],
)
async def test_invalid_input_is_rejected(
    client: httpx.AsyncClient, container: Container, field: str, value: str
) -> None:
    headers = await admin_headers(client, container)
    response = await client.post(TRAINERS, json=request_body(**{field: value}), headers=headers)
    assert response.status_code == 422
    assert response.json()["error"]["details"]["fields"][0]["field"] == field


@pytest.mark.parametrize(
    ("email", "expected"),
    [("j\u00f6rg@example.com", 422), ("joerg@ex\u00e4mple.com", 201)],
    ids=["local-part", "domain"],
)
async def test_only_an_address_that_can_be_mailed_is_provisioned(
    client: httpx.AsyncClient, container: Container, email: str, expected: int
) -> None:
    headers = await admin_headers(client, container)
    response = await client.post(TRAINERS, json=request_body(email=email), headers=headers)
    assert response.status_code == expected, response.text
