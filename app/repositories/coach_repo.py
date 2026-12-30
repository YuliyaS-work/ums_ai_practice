from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.identity import CoachProfile, Profile, User


class CoachRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def page(
        self, trainer_id: UUID, *, is_active: bool, after: UUID | None, limit: int
    ) -> list[tuple[CoachProfile, Profile, str]]:
        """Each association with the coach's name and email."""
        query = (
            select(CoachProfile, Profile, User.email)
            .join(User, User.id == CoachProfile.user_id)
            .join(Profile, Profile.user_id == CoachProfile.user_id)
            .where(CoachProfile.trainer_id == trainer_id, CoachProfile.is_active == is_active)
        )
        if after is not None:
            query = query.where(CoachProfile.id > after)
        rows = await self._s.execute(query.order_by(CoachProfile.id).limit(limit + 1))
        # A coach signs in by email, so the column is never null here.
        return [(coach, profile, email or "") for coach, profile, email in rows.all()]
