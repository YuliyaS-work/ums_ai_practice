from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ApprovalStatus, ApprovalSubject, LinkStatus
from app.models.identity import PlayerProfile, PurchaseApproval, TrainerPlayerLink


class ApprovalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def page(
        self,
        parent_id: UUID,
        trainer_id: UUID,
        now: datetime,
        after: UUID | None,
        limit: int,
    ) -> list[PurchaseApproval]:
        """Open requests only; `limit + 1` rows."""
        query = self._visible(parent_id, trainer_id).where(
            PurchaseApproval.status == ApprovalStatus.PENDING,
            PurchaseApproval.expires_at > now,
        )
        if after is not None:
            query = query.where(PurchaseApproval.id > after)
        return list(await self._s.scalars(query.order_by(PurchaseApproval.id).limit(limit + 1)))

    async def open_request(
        self, parent_id: UUID, trainer_id: UUID, approval_id: UUID, now: datetime
    ) -> PurchaseApproval | None:
        """The request, if the parent can still see and decide it."""
        return await self._s.scalar(
            self._visible(parent_id, trainer_id).where(
                PurchaseApproval.id == approval_id,
                PurchaseApproval.status == ApprovalStatus.PENDING,
                PurchaseApproval.expires_at > now,
            )
        )

    async def lock(
        self, parent_id: UUID, trainer_id: UUID, approval_id: UUID
    ) -> PurchaseApproval | None:
        return await self._s.scalar(
            self._visible(parent_id, trainer_id)
            .where(PurchaseApproval.id == approval_id)
            .with_for_update(of=PurchaseApproval)
            .execution_options(populate_existing=True)
        )

    async def pending_for(
        self, profile_id: UUID, subject_type: ApprovalSubject, subject_id: UUID
    ) -> PurchaseApproval | None:
        """Past its expiry or not."""
        return await self._s.scalar(
            select(PurchaseApproval)
            .where(
                PurchaseApproval.player_profile_id == profile_id,
                PurchaseApproval.subject_type == subject_type,
                PurchaseApproval.subject_id == subject_id,
                PurchaseApproval.status == ApprovalStatus.PENDING,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def expire(self, now: datetime) -> None:
        # A row being approved right now is rechecked once its lock is released.
        await self._s.execute(
            update(PurchaseApproval)
            .where(
                PurchaseApproval.status == ApprovalStatus.PENDING,
                PurchaseApproval.expires_at <= now,
            )
            .values(status=ApprovalStatus.EXPIRED)
        )

    def add(self, approval: PurchaseApproval) -> None:
        self._s.add(approval)

    def _visible(self, parent_id: UUID, trainer_id: UUID) -> Select[PurchaseApproval]:
        """Every parent read goes through this filter."""
        return (
            select(PurchaseApproval)
            .join(PlayerProfile, PlayerProfile.id == PurchaseApproval.player_profile_id)
            .join(
                TrainerPlayerLink,
                (TrainerPlayerLink.player_profile_id == PlayerProfile.id)
                & (TrainerPlayerLink.trainer_id == PurchaseApproval.trainer_id),
            )
            .where(
                PurchaseApproval.parent_user_id == parent_id,
                PurchaseApproval.trainer_id == trainer_id,
                PlayerProfile.deleted_at.is_(None),
                TrainerPlayerLink.status == LinkStatus.ACTIVE,
            )
        )
