from collections.abc import Collection
from datetime import date
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LinkSource, LinkStatus, UserStatus
from app.core.ids import new_id
from app.models.identity import (
    CoachProfile,
    PlayerProfile,
    Profile,
    TrainerPlayerLink,
    TrainerProfile,
    User,
)


class PlayerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def upsert_link(
        self,
        trainer_id: UUID,
        profile_id: UUID,
        *,
        source: LinkSource,
        share_link_id: UUID | None,
    ) -> bool:
        """True when a link was created or reactivated."""
        statement = (
            insert(TrainerPlayerLink)
            .values(
                id=new_id(),
                trainer_id=trainer_id,
                player_profile_id=profile_id,
                source=source,
                share_link_id=share_link_id,
            )
            .on_conflict_do_update(
                index_elements=["trainer_id", "player_profile_id"],
                set_={"status": LinkStatus.ACTIVE, "updated_at": func.now()},
                where=TrainerPlayerLink.status == LinkStatus.INACTIVE,
            )
            .returning(TrainerPlayerLink.id)
        )
        return await self._s.scalar(statement) is not None

    async def owned(self, owner_id: UUID) -> list[PlayerProfile]:
        return list(
            await self._s.scalars(
                select(PlayerProfile)
                .where(PlayerProfile.owner_user_id == owner_id, PlayerProfile.deleted_at.is_(None))
                .order_by(PlayerProfile.id)
            )
        )

    async def parent_of_login(self, user_id: UUID) -> PlayerProfile | None:
        """The profile a child signs in as; its `owner_user_id` is the parent."""
        return await self._s.scalar(
            select(PlayerProfile).where(PlayerProfile.login_user_id == user_id)
        )

    async def logins_of(self, profile_ids: Collection[UUID]) -> dict[UUID, User]:
        """The login account of each profile that has one."""
        rows = await self._s.execute(
            select(PlayerProfile.id, User)
            .join(User, User.id == PlayerProfile.login_user_id)
            .where(PlayerProfile.id.in_(profile_ids))
            .execution_options(populate_existing=True)
        )
        return {profile_id: user for profile_id, user in rows.all()}

    async def active_coach_profile(self, user_id: UUID) -> CoachProfile | None:
        return await self._s.scalar(
            select(CoachProfile).where(CoachProfile.user_id == user_id, CoachProfile.is_active)
        )

    async def coach_profile(self, user_id: UUID, trainer_id: UUID) -> CoachProfile | None:
        """Active or not."""
        return await self._s.scalar(
            select(CoachProfile)
            .where(CoachProfile.user_id == user_id, CoachProfile.trainer_id == trainer_id)
            .order_by(CoachProfile.is_active.desc(), CoachProfile.joined_at.desc())
            .limit(1)
        )

    async def dependent(self, owner_id: UUID, profile_id: UUID) -> PlayerProfile | None:
        return await self._s.scalar(
            select(PlayerProfile).where(
                PlayerProfile.id == profile_id,
                PlayerProfile.owner_user_id == owner_id,
                PlayerProfile.is_dependent,
                PlayerProfile.deleted_at.is_(None),
            )
        )

    async def lock_avatar_holder(
        self, user_id: UUID, *, dependent_id: UUID | None
    ) -> Profile | PlayerProfile | None:
        """The row that holds the avatar: a dependent's player profile, otherwise the account's."""
        if dependent_id is None:
            return await self._s.scalar(
                select(Profile)
                .where(Profile.user_id == user_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        return await self._s.scalar(
            select(PlayerProfile)
            .where(
                PlayerProfile.id == dependent_id,
                PlayerProfile.owner_user_id == user_id,
                PlayerProfile.is_dependent,
                PlayerProfile.deleted_at.is_(None),
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )

    async def avatar_key_of_login(self, user_id: UUID) -> str | None:
        return await self._s.scalar(
            select(PlayerProfile.avatar_key).where(PlayerProfile.login_user_id == user_id)
        )

    async def dependents_page(
        self, owner_id: UUID, after: UUID | None, limit: int
    ) -> list[PlayerProfile]:
        query = select(PlayerProfile).where(
            PlayerProfile.owner_user_id == owner_id,
            PlayerProfile.is_dependent,
            PlayerProfile.deleted_at.is_(None),
        )
        if after is not None:
            query = query.where(PlayerProfile.id > after)
        return list(await self._s.scalars(query.order_by(PlayerProfile.id).limit(limit + 1)))

    async def exists_like(self, owner_id: UUID, name: str, birth_date: date) -> bool:
        found = await self._s.scalar(
            select(PlayerProfile.id)
            .where(
                PlayerProfile.owner_user_id == owner_id,
                PlayerProfile.deleted_at.is_(None),
                func.lower(PlayerProfile.display_name) == func.lower(name),
                PlayerProfile.birth_date == birth_date,
            )
            .limit(1)
        )
        return found is not None

    async def parent_links(
        self, owner_id: UUID, trainer_id: UUID
    ) -> list[tuple[TrainerPlayerLink, bool]]:
        """The parent's active links to an active trainer; the flag marks a dependent's."""
        rows = await self._s.execute(
            select(TrainerPlayerLink, PlayerProfile.is_dependent)
            .join(PlayerProfile, PlayerProfile.id == TrainerPlayerLink.player_profile_id)
            .join(User, User.id == TrainerPlayerLink.trainer_id)
            .where(
                PlayerProfile.owner_user_id == owner_id,
                PlayerProfile.deleted_at.is_(None),
                TrainerPlayerLink.trainer_id == trainer_id,
                TrainerPlayerLink.status == LinkStatus.ACTIVE,
                User.status == UserStatus.ACTIVE,
            )
        )
        return [(link, dependent) for link, dependent in rows.all()]

    async def links_of(self, profile_ids: Collection[UUID]) -> list[tuple[TrainerPlayerLink, str]]:
        rows = await self._s.execute(
            select(TrainerPlayerLink, TrainerProfile.business_name)
            .join(TrainerProfile, TrainerProfile.user_id == TrainerPlayerLink.trainer_id)
            .where(TrainerPlayerLink.player_profile_id.in_(profile_ids))
            .order_by(TrainerPlayerLink.id)
            .execution_options(populate_existing=True)  # an upsert may have changed a row
        )
        return [(link, name) for link, name in rows.all()]

    async def link_of(self, trainer_id: UUID, profile_id: UUID) -> TrainerPlayerLink | None:
        return await self._s.scalar(
            select(TrainerPlayerLink).where(
                TrainerPlayerLink.trainer_id == trainer_id,
                TrainerPlayerLink.player_profile_id == profile_id,
            )
        )

    async def context_rows(
        self, user_id: UUID, *, is_child: bool, after: UUID | None, limit: int
    ) -> list[tuple[UUID, str]]:
        """One row per trainer: id and business name."""
        query = (
            select(TrainerProfile.user_id, TrainerProfile.business_name)
            .join(User, User.id == TrainerProfile.user_id)
            .join(TrainerPlayerLink, TrainerPlayerLink.trainer_id == TrainerProfile.user_id)
            .join(PlayerProfile, PlayerProfile.id == TrainerPlayerLink.player_profile_id)
            .where(*self._context_filter(user_id, is_child=is_child))
            .distinct()
        )
        if after is not None:
            query = query.where(TrainerProfile.user_id > after)
        rows = await self._s.execute(query.order_by(TrainerProfile.user_id).limit(limit + 1))
        return [(trainer_id, name) for trainer_id, name in rows.all()]

    async def context_profiles(
        self, user_id: UUID, trainer_ids: Collection[UUID], *, is_child: bool
    ) -> list[tuple[UUID, UUID, str]]:
        """Trainer id, profile id, and display name of each linked profile."""
        rows = await self._s.execute(
            select(TrainerPlayerLink.trainer_id, PlayerProfile.id, PlayerProfile.display_name)
            .join(PlayerProfile, PlayerProfile.id == TrainerPlayerLink.player_profile_id)
            .join(User, User.id == TrainerPlayerLink.trainer_id)
            .where(
                *self._context_filter(user_id, is_child=is_child),
                TrainerPlayerLink.trainer_id.in_(trainer_ids),
            )
            .order_by(PlayerProfile.id)
        )
        return [(t, p, name) for t, p, name in rows.all()]

    def _context_filter(self, user_id: UUID, *, is_child: bool) -> list[ColumnElement[bool]]:
        mine = PlayerProfile.login_user_id if is_child else PlayerProfile.owner_user_id
        return [
            mine == user_id,
            PlayerProfile.deleted_at.is_(None),
            TrainerPlayerLink.status == LinkStatus.ACTIVE,
            User.status == UserStatus.ACTIVE,
        ]
