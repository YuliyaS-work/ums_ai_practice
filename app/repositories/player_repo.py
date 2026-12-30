from uuid import UUID

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LinkSource, LinkStatus
from app.core.ids import new_id
from app.models.identity import TrainerPlayerLink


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
