from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LinkSource, LinkStatus
from app.core.ids import new_id
from app.models.identity import CoachProfile, PlayerProfile, TrainerPlayerLink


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
