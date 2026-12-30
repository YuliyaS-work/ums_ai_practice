"""Weekly availability of players and coaches, and whether an event fits it."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from uuid import UUID

from app.core.enums import AvailabilitySubject, LinkStatus
from app.core.errors import NotFoundError, UnprocessableError
from app.db.unit_of_work import Database
from app.models.identity import CoachProfile, PlayerProfile
from app.repositories.availability_repo import AvailabilityRepository, Window
from app.repositories.identity_repo import IdentityRepository
from app.repositories.player_repo import PlayerRepository

__all__ = ["AvailabilityService", "AvailabilityView", "Subject", "Window", "check_conflict"]


def check_conflict(windows: Sequence[Window], start: datetime, end: datetime) -> bool:
    """For Epic-02. `start` is aware and in the event's timezone."""
    end = end.astimezone(start.tzinfo)
    if end.date() != start.date() or end <= start:
        return True
    day = [w for w in windows if w.weekday == start.weekday()]
    first, last = start.time(), end.time()
    if any(not w.is_available and w.start_time < last and first < w.end_time for w in day):
        return True
    covered = first
    for w in sorted((w for w in day if w.is_available), key=lambda w: w.start_time):
        if w.start_time <= covered < w.end_time:
            covered = w.end_time
    return covered < last


def _require_disjoint(windows: Sequence[Window]) -> None:
    ordered = sorted(windows, key=lambda w: (w.weekday, w.start_time))
    for a, b in pairwise(ordered):
        if a.weekday == b.weekday and b.start_time < a.end_time:
            raise UnprocessableError("OVERLAPPING_WINDOWS", "Windows overlap")


@dataclass(frozen=True)
class Subject:
    """Whose windows. Only the resolvers below make one, after their access check."""

    kind: AvailabilitySubject
    id: UUID
    timezone_user_id: UUID  # whose profile timezone applies


@dataclass(frozen=True)
class AvailabilityView:
    timezone: str
    windows: list[Window]


def _player(profile: PlayerProfile) -> Subject:
    return Subject(AvailabilitySubject.PLAYER, profile.id, profile.owner_user_id)


def _coach(profile: CoachProfile) -> Subject:
    return Subject(AvailabilitySubject.COACH, profile.id, profile.user_id)


class AvailabilityService:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def player_subject(self, profile_id: UUID) -> Subject:
        async with self._db.transaction() as session:
            profile = await session.get(PlayerProfile, profile_id)
        if profile is None or profile.deleted_at is not None:
            raise NotFoundError()
        return _player(profile)

    async def dependent_subject(self, parent_id: UUID, profile_id: UUID) -> Subject:
        async with self._db.transaction() as session:
            profile = await PlayerRepository(session).dependent(parent_id, profile_id)
        if profile is None:
            raise NotFoundError()
        return _player(profile)

    async def coach_subject(self, trainer_id: UUID, user_id: UUID) -> Subject:
        async with self._db.transaction() as session:
            profile = await PlayerRepository(session).active_coach_profile(user_id)
        if profile is None or profile.trainer_id != trainer_id:
            raise NotFoundError()
        return _coach(profile)

    async def trainer_player(self, trainer_id: UUID, profile_id: UUID) -> Subject:
        async with self._db.transaction() as session:
            link = await PlayerRepository(session).link_of(trainer_id, profile_id)
            if link is None or link.status is not LinkStatus.ACTIVE:
                raise NotFoundError()
            return await self.player_subject(profile_id)

    async def trainer_coach(self, trainer_id: UUID, coach_id: UUID) -> Subject:
        async with self._db.transaction() as session:
            profile = await session.get(CoachProfile, coach_id)
        if profile is None or profile.trainer_id != trainer_id or not profile.is_active:
            raise NotFoundError()
        return _coach(profile)

    async def get(self, subject: Subject) -> AvailabilityView:
        async with self._db.transaction() as session:
            profile = await IdentityRepository(session).get_profile(subject.timezone_user_id)
            windows = await AvailabilityRepository(session).windows(subject.kind, subject.id)
        assert profile  # noqa: S101
        return AvailabilityView(profile.timezone, windows)

    async def replace(self, subject: Subject, windows: Sequence[Window]) -> AvailabilityView:
        """The whole week; an empty list clears it."""
        _require_disjoint(windows)
        async with self._db.transaction() as session:
            await AvailabilityRepository(session).replace(subject.kind, subject.id, windows)
            return await self.get(subject)
