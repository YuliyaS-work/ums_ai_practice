from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ShareLinkKind, UserStatus
from app.models.identity import ShareLink, ShareLinkEvent, TrainerProfile, User


class ShareLinkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    def add(self, entity: ShareLink | ShareLinkEvent) -> None:
        self._s.add(entity)

    async def find_by_code(self, code: str) -> ShareLink | None:
        """Public lookup. Links of a trainer who is not active do not exist."""
        return await self._s.scalar(
            select(ShareLink)
            .join(User, User.id == ShareLink.trainer_id)
            .where(ShareLink.code == code, User.status == UserStatus.ACTIVE)
        )

    async def lock(self, link_id: UUID) -> ShareLink | None:
        return await self._s.scalar(
            select(ShareLink)
            .where(ShareLink.id == link_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )

    async def count_use(self, link_id: UUID) -> bool:
        """Atomic. False if the link was deactivated meanwhile."""
        counted = await self._s.scalar(
            update(ShareLink)
            .where(ShareLink.id == link_id, ShareLink.is_active)
            .values(use_count=ShareLink.use_count + 1)
            .returning(ShareLink.id)
        )
        return counted is not None

    async def deactivate(self, trainer_id: UUID, link_id: UUID) -> bool:
        found = await self._s.scalar(
            update(ShareLink)
            .where(ShareLink.id == link_id, ShareLink.trainer_id == trainer_id)
            .values(is_active=False)
            .returning(ShareLink.id)
        )
        return found is not None

    async def page(
        self,
        trainer_id: UUID,
        *,
        kind: ShareLinkKind | None,
        is_active: bool | None,
        after: UUID | None,
        limit: int,
    ) -> list[ShareLink]:
        query = select(ShareLink).where(ShareLink.trainer_id == trainer_id)
        if kind is not None:
            query = query.where(ShareLink.kind == kind)
        if is_active is not None:
            query = query.where(ShareLink.is_active == is_active)
        if after is not None:
            query = query.where(ShareLink.id > after)
        return list(await self._s.scalars(query.order_by(ShareLink.id).limit(limit + 1)))

    async def business_name(self, trainer_id: UUID) -> str:
        return (await self._s.get_one(TrainerProfile, trainer_id)).business_name
