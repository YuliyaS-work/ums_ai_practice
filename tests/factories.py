from dataclasses import dataclass
from datetime import date
from uuid import UUID

import httpx

from app.bootstrap import Container
from app.core.enums import Gender, LinkSource, LinkStatus, Role, UserStatus
from app.core.ids import new_id
from app.models.identity import (
    CoachProfile,
    PlayerProfile,
    Profile,
    TrainerPlayerLink,
    TrainerProfile,
    User,
)
from tests.support import PASSWORD


@dataclass(frozen=True)
class Account:
    id: UUID
    email: str | None
    username: str | None


def new_email() -> str:
    return f"{new_id().hex}@example.com"


async def create_user(
    container: Container,
    role: Role,
    *,
    email: str | None = None,
    username: str | None = None,
    status: UserStatus = UserStatus.ACTIVE,
    must_change_password: bool = False,
    verified: bool = False,
) -> Account:
    user_id = new_id()
    if email is None and username is None:
        email = f"{user_id.hex}@example.com"
    async with container.db.transaction() as session:
        session.add(
            User(
                id=user_id,
                email=email,
                username=username,
                password_hash=await container.passwords.hash(PASSWORD),
                role=role,
                status=status,
                must_change_password=must_change_password,
                is_email_verified=verified,
            )
        )
        await session.flush()
        session.add(Profile(user_id=user_id, first_name="Test", last_name="User"))
    return Account(user_id, email, username)


async def create_trainer(container: Container, **kwargs: object) -> Account:
    trainer = await create_user(container, Role.TRAINER, **kwargs)  # type: ignore[arg-type]
    async with container.db.transaction() as session:
        session.add(
            TrainerProfile(
                user_id=trainer.id, business_name="Hoops", slug=f"hoops-{trainer.id.hex}"
            )
        )
    return trainer


async def create_coach(
    container: Container, trainer_id: UUID, *, active: bool = True, verified: bool = True
) -> Account:
    coach = await create_user(container, Role.COACH, verified=verified)
    async with container.db.transaction() as session:
        session.add(CoachProfile(user_id=coach.id, trainer_id=trainer_id, is_active=active))
    return coach


async def create_player_profile(
    container: Container, owner_id: UUID, *, login_id: UUID | None = None, dependent: bool = False
) -> UUID:
    profile_id = new_id()
    async with container.db.transaction() as session:
        session.add(
            PlayerProfile(
                id=profile_id,
                owner_user_id=owner_id,
                login_user_id=login_id,
                display_name="Player",
                birth_date=date(2015 if dependent else 1990, 1, 1),
                gender=Gender.UNDISCLOSED,
                is_dependent=dependent,
            )
        )
    return profile_id


async def link(
    container: Container,
    trainer_id: UUID,
    profile_id: UUID,
    status: LinkStatus = LinkStatus.ACTIVE,
) -> None:
    async with container.db.transaction() as session:
        session.add(
            TrainerPlayerLink(
                trainer_id=trainer_id,
                player_profile_id=profile_id,
                source=LinkSource.SHARE_LINK,
                status=status,
            )
        )


async def sign_in(client: httpx.AsyncClient, account: Account) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={"identifier": account.email or account.username, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['tokens']['access_token']}"}
