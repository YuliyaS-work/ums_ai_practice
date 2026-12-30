"""A coach's profile with their trainer, and a trainer's list of coaches."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.pagination import CursorPage, decode_cursor, paginate
from app.db.unit_of_work import Database
from app.models.identity import CoachProfile
from app.repositories.coach_repo import CoachRepository
from app.repositories.player_repo import PlayerRepository


@dataclass(frozen=True)
class CoachProfileView:
    id: UUID
    trainer_id: UUID
    bio: str | None = field(repr=False)
    credentials: str | None = field(repr=False)
    certifications: list[str] = field(repr=False)
    is_public: bool
    is_active: bool
    joined_at: datetime


@dataclass(frozen=True, kw_only=True)
class CoachSummaryView(CoachProfileView):
    user_id: UUID
    first_name: str = field(repr=False)
    last_name: str = field(repr=False)
    email: str = field(repr=False)
    phone: str | None = field(repr=False)


def _view(profile: CoachProfile) -> CoachProfileView:
    return CoachProfileView(
        profile.id,
        profile.trainer_id,
        profile.bio,
        profile.credentials,
        profile.certifications,
        profile.is_public,
        profile.is_active,
        profile.joined_at,
    )


class CoachService:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def own_profile(self, trainer_id: UUID, user_id: UUID) -> CoachProfileView:
        async with self._db.transaction() as session:
            return _view(await self._active(session, trainer_id, user_id))

    async def update_own(
        self, trainer_id: UUID, user_id: UUID, changes: Mapping[str, object]
    ) -> CoachProfileView:
        async with self._db.transaction() as session:
            profile = await self._active(session, trainer_id, user_id)
            for name, value in changes.items():
                setattr(profile, name, value)
            await session.flush()
            return _view(profile)

    async def list_coaches(
        self, trainer_id: UUID, *, is_active: bool, cursor: str | None, limit: int
    ) -> CursorPage[CoachSummaryView]:
        after = decode_cursor(cursor) if cursor else None
        async with self._db.transaction() as session:
            rows = await CoachRepository(session).page(
                trainer_id, is_active=is_active, after=after, limit=limit
            )
        page = paginate(rows, limit, lambda row: row[0].id)
        items = [
            CoachSummaryView(
                **asdict(_view(coach)),
                user_id=coach.user_id,
                first_name=profile.first_name,
                last_name=profile.last_name,
                email=email,
                phone=profile.phone,
            )
            for coach, profile, email in page.items
        ]
        return CursorPage(items, page.next_cursor, page.has_more)

    async def _active(self, session: AsyncSession, trainer_id: UUID, user_id: UUID) -> CoachProfile:
        profile = await PlayerRepository(session).active_coach_profile(user_id)
        if profile is None or profile.trainer_id != trainer_id:
            raise NotFoundError()
        return profile
