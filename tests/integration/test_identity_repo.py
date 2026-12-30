"""The queries that answer "who is calling" and keep refresh tokens."""

from datetime import UTC, date, datetime, timedelta

from app.core.enums import Gender, LinkSource, LinkStatus, Role, UserStatus
from app.core.ids import new_id
from app.db.unit_of_work import Database
from app.models.identity import (
    CoachProfile,
    PlayerProfile,
    Profile,
    RefreshToken,
    TrainerPlayerLink,
    TrainerProfile,
    User,
)
from app.repositories.identity_repo import IdentityRepository

NOW = datetime(2026, 1, 1, tzinfo=UTC)


async def add_user(repo: IdentityRepository, role: Role, name: str) -> User:
    user = User(
        id=new_id(),
        role=role,
        status=UserStatus.ACTIVE,
        email=f"{name}@x.io",
        username=name,
        password_hash="x",
    )
    repo.add(user)
    await repo.flush()
    repo.add(Profile(user_id=user.id, first_name="A", last_name="B"))
    return user


async def test_users_are_found_by_email_or_username(db: Database) -> None:
    async with db.transaction() as session:
        repo = IdentityRepository(session)
        user = await add_user(repo, Role.PLAYER, "ann")
        await repo.flush()
        for identifier in ("ANN@x.io", "Ann"):
            assert await repo.get_user_by_identifier(identifier) is user
        assert await repo.get_user_by_identifier("nobody") is None
        assert await repo.get_user(user.id) is user
        assert await repo.get_profile(user.id) is not None


async def test_principal_and_linked_profiles(db: Database) -> None:
    async with db.transaction() as session:
        repo = IdentityRepository(session)
        trainer = await add_user(repo, Role.TRAINER, "trainer")
        coach = await add_user(repo, Role.COACH, "coach")
        player = await add_user(repo, Role.PLAYER, "player")
        session.add(TrainerProfile(user_id=trainer.id, business_name="b", slug="b"))
        await repo.flush()
        session.add(CoachProfile(user_id=coach.id, trainer_id=trainer.id))
        profile = PlayerProfile(
            id=new_id(),
            owner_user_id=player.id,
            display_name="p",
            birth_date=date(1990, 1, 1),
            gender=Gender.UNDISCLOSED,
        )
        session.add(profile)
        await repo.flush()
        session.add(
            TrainerPlayerLink(
                trainer_id=trainer.id,
                player_profile_id=profile.id,
                source=LinkSource.ADMIN,
                status=LinkStatus.ACTIVE,
            )
        )
        await repo.flush()

        for account in (trainer, coach):
            principal = await repo.get_principal(account.id)
            assert principal is not None and principal.trainer_id == trainer.id
        principal = await repo.get_principal(player.id)
        assert principal is not None
        assert (principal.player_profile_id, principal.is_child) == (profile.id, False)
        assert await repo.get_principal(new_id()) is None
        linked = await repo.linked_profile_ids(trainer.id, player.id, is_child=False)
        assert linked == [profile.id]
        assert await repo.linked_profile_ids(trainer.id, player.id, is_child=True) == []
        profile.deleted_at = NOW  # the link stays active: removal must hide it on its own
        await repo.flush()
        assert await repo.linked_profile_ids(trainer.id, player.id, is_child=False) == []


async def test_refresh_tokens_are_revoked_by_family_and_purged(db: Database) -> None:
    family = new_id()
    async with db.transaction() as session:
        repo = IdentityRepository(session)
        user = await add_user(repo, Role.PLAYER, "sam")
        repo.add(
            RefreshToken(
                user_id=user.id,
                family_id=family,
                token_hash="h1",
                expires_at=NOW + timedelta(days=1),
            )
        )
        await repo.flush()
        await repo.revoke_family(family, NOW)
    async with db.transaction() as session:
        repo = IdentityRepository(session)
        row = await repo.lock_refresh_token("h1")
        assert row is not None and row.revoked_at == NOW
        await repo.purge_tokens(NOW + timedelta(days=2))
        session.expire_all()
        assert await repo.get_refresh_token("h1") is None
