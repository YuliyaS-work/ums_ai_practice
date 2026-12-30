from collections.abc import Collection
from datetime import date
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LinkSource, LinkStatus, UserStatus
from app.core.ids import new_id
from app.models.identity import (
    CoachProfile,
    PlayerProfile,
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

    async def active_coach_profile(self, user_id: UUID) -> CoachProfile | None:
        return await self._s.scalar(
            select(CoachProfile).where(CoachProfile.user_id == user_id, CoachProfile.is_active)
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
