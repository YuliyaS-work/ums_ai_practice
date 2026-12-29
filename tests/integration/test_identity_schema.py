"""Account rules the database enforces on its own."""

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.enums import Role
from app.core.ids import new_id
from app.db.unit_of_work import Database
from app.models.identity import CoachProfile, TrainerProfile, User


def user(role: Role, **kwargs: str) -> User:
    return User(id=new_id(), role=role, password_hash="x", **kwargs)


async def save(db: Database, *entities: object) -> None:
    async with db.transaction() as session:
        for entity in entities:
            session.add(entity)
            await session.flush()


async def test_an_account_needs_an_email_or_a_username(db: Database) -> None:
    with pytest.raises(IntegrityError, match="has_identifier"):
        await save(db, user(Role.PLAYER))


async def test_only_a_player_may_lack_an_email(db: Database) -> None:
    await save(db, user(Role.PLAYER, username="kid"))
    with pytest.raises(IntegrityError, match="email_unless_player"):
        await save(db, user(Role.COACH, username="coach"))


@pytest.mark.parametrize("column", ["email", "username"])
async def test_identifiers_are_unique_regardless_of_case(db: Database, column: str) -> None:
    await save(db, user(Role.PLAYER, **{column: "Sam@x.io"}))
    with pytest.raises(IntegrityError, match=column):
        await save(db, user(Role.PLAYER, **{column: "sam@X.IO"}))


async def test_a_coach_has_at_most_one_active_trainer(db: Database) -> None:
    owners = [user(Role.TRAINER, email=f"t{n}@x.io") for n in range(2)]
    coach = user(Role.COACH, email="c@x.io")
    await save(db, *owners, coach)
    await save(
        db, *(TrainerProfile(user_id=o.id, business_name="b", slug=str(o.id)) for o in owners)
    )
    await save(db, CoachProfile(user_id=coach.id, trainer_id=owners[0].id, is_active=False))
    await save(db, CoachProfile(user_id=coach.id, trainer_id=owners[0].id))
    with pytest.raises(IntegrityError, match="uq_coach_one_active_trainer"):
        await save(db, CoachProfile(user_id=coach.id, trainer_id=owners[1].id))
