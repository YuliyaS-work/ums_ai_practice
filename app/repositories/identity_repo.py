from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.enums import LinkStatus, OneTimeTokenKind, Role, UserStatus
from app.models.identity import (
    CoachProfile,
    OneTimeToken,
    PlayerProfile,
    Profile,
    RefreshToken,
    TrainerPlayerLink,
    TrainerProfile,
    User,
)


@dataclass(frozen=True)
class Principal:
    """Who is calling, read from the database on every request."""

    user_id: UUID
    role: Role
    status: UserStatus
    must_change_password: bool
    is_email_verified: bool
    is_child: bool
    trainer_id: UUID | None  # trainer, or active coach of an active trainer
    player_profile_id: UUID | None  # the caller's own profile, adult or child


class IdentityRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def get_user(self, user_id: UUID) -> User | None:
        return await self._s.get(User, user_id)

    async def lock_user(self, user_id: UUID) -> User | None:
        """Waits for a concurrent change to the row. Held until commit."""
        return await self._s.scalar(
            select(User)
            .where(User.id == user_id)
            .with_for_update(key_share=True)  # FOR NO KEY UPDATE: child rows can still be added
            .execution_options(populate_existing=True)
        )

    async def get_user_by_identifier(self, identifier: str) -> User | None:
        # Usernames cannot contain "@", so the two never collide.
        column = User.email if "@" in identifier else User.username
        return await self._s.scalar(select(User).where(column == identifier))

    async def fold_identifier(self, identifier: str) -> str:
        """Lower-cased by the database, as `citext` compares. Python's `lower()` differs."""
        folded: str = (await self._s.execute(select(func.lower(identifier)))).scalar_one()
        return folded

    async def get_profile(self, user_id: UUID) -> Profile | None:
        return await self._s.get(Profile, user_id)

    async def get_principal(self, user_id: UUID) -> Principal | None:
        trainer_account = aliased(User)
        coach_of = (
            select(CoachProfile.trainer_id)
            .join(trainer_account, trainer_account.id == CoachProfile.trainer_id)
            .where(
                CoachProfile.user_id == User.id,
                CoachProfile.is_active,
                trainer_account.status == UserStatus.ACTIVE,
            )
            .correlate(User)
            .scalar_subquery()
        )
        own_trainer = (
            select(TrainerProfile.user_id).where(TrainerProfile.user_id == User.id)
        ).scalar_subquery()
        is_child = exists().where(PlayerProfile.login_user_id == User.id)
        own_profile = (
            select(PlayerProfile.id)
            .where(
                or_(
                    PlayerProfile.login_user_id == User.id,
                    (PlayerProfile.owner_user_id == User.id) & ~PlayerProfile.is_dependent,
                )
            )
            .limit(1)
            .scalar_subquery()
        )
        row = (
            await self._s.execute(
                select(
                    User.id,
                    User.role,
                    User.status,
                    User.must_change_password,
                    User.is_email_verified,
                    is_child.label("is_child"),
                    func.coalesce(own_trainer, coach_of).label("trainer_id"),
                    own_profile.label("player_profile_id"),
                ).where(User.id == user_id)
            )
        ).one_or_none()
        if row is None:
            return None
        return Principal(
            user_id=row.id,
            role=row.role,
            status=row.status,
            must_change_password=row.must_change_password,
            is_email_verified=row.is_email_verified,
            is_child=row.is_child,
            trainer_id=row.trainer_id,
            player_profile_id=row.player_profile_id,
        )

    async def linked_profile_ids(
        self, trainer_id: UUID, user_id: UUID, *, is_child: bool
    ) -> list[UUID]:
        """The caller's profiles with an active link to an active trainer."""
        mine = (
            PlayerProfile.login_user_id == user_id
            if is_child
            else PlayerProfile.owner_user_id == user_id
        )
        rows = await self._s.scalars(
            select(PlayerProfile.id)
            .join(TrainerPlayerLink, TrainerPlayerLink.player_profile_id == PlayerProfile.id)
            .join(User, User.id == TrainerPlayerLink.trainer_id)
            .where(
                TrainerPlayerLink.trainer_id == trainer_id,
                TrainerPlayerLink.status == LinkStatus.ACTIVE,
                User.status == UserStatus.ACTIVE,
                PlayerProfile.deleted_at.is_(None),
                mine,
            )
            .order_by(PlayerProfile.id)
        )
        return list(rows)

    def add(
        self,
        entity: User
        | Profile
        | TrainerProfile
        | CoachProfile
        | PlayerProfile
        | RefreshToken
        | OneTimeToken,
    ) -> None:
        self._s.add(entity)

    async def flush(self) -> None:
        await self._s.flush()

    async def lock_family(self, family_id: UUID) -> None:
        """Held until commit. Row locks alone let a revocation miss a token that a concurrent
        rotation has inserted but not committed."""
        await self._s.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(str(family_id), 0)))
        )

    async def lock_refresh_token(self, token_hash: str) -> RefreshToken | None:
        """Reads the row again, even if this session has seen it before."""
        return await self._s.scalar(
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def get_refresh_token(self, token_hash: str) -> RefreshToken | None:
        return await self._s.scalar(
            select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        )

    async def revoke_family(self, family_id: UUID, at: datetime) -> int:
        """Returns how many tokens this call revoked."""
        revoked = await self._s.scalars(
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=at)
            .returning(RefreshToken.id)
        )
        return len(revoked.all())

    async def revoke_user_sessions(self, user_id: UUID, at: datetime) -> None:
        """Takes each family lock first, so a rotation in flight cannot leave a live token."""
        families = await self._s.scalars(
            select(RefreshToken.family_id)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .distinct()
            .order_by(RefreshToken.family_id)  # one order for all callers: no deadlock
        )
        for family_id in families.all():
            await self.lock_family(family_id)
        await self._s.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=at)
        )

    async def get_one_time_token(self, token_hash: str) -> OneTimeToken | None:
        return await self._s.scalar(
            select(OneTimeToken).where(OneTimeToken.token_hash == token_hash)
        )

    async def lock_one_time_token(self, token_hash: str) -> OneTimeToken | None:
        """Reads the row again, even if this session has seen it before."""
        return await self._s.scalar(
            select(OneTimeToken)
            .where(OneTimeToken.token_hash == token_hash)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def consume_one_time_tokens(
        self, user_id: UUID, kinds: Collection[OneTimeTokenKind], at: datetime
    ) -> None:
        await self._s.execute(
            update(OneTimeToken)
            .where(
                OneTimeToken.user_id == user_id,
                OneTimeToken.kind.in_([kind.value for kind in kinds]),
                OneTimeToken.consumed_at.is_(None),
            )
            .values(consumed_at=at)
        )

    async def purge_tokens(self, expired_before: datetime) -> None:
        await self._s.execute(delete(RefreshToken).where(RefreshToken.expires_at < expired_before))
        await self._s.execute(delete(OneTimeToken).where(OneTimeToken.expires_at < expired_before))
