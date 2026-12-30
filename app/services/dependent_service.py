"""A parent's dependent player profiles and the trainers they train with."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from app.core.age import ADULT_AGE, age_on
from app.core.clock import Clock
from app.core.enums import Gender, LinkSource, LinkStatus
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.core.ids import new_id
from app.core.pagination import CursorPage, decode_cursor, paginate
from app.db.unit_of_work import Database
from app.models.identity import PlayerProfile, TrainerPlayerLink
from app.repositories.identity_repo import IdentityRepository
from app.repositories.player_repo import PlayerRepository


@dataclass(frozen=True)
class TrainerLinkView:
    trainer_id: UUID
    business_name: str
    source: LinkSource
    status: LinkStatus
    linked_at: datetime


@dataclass(frozen=True)
class DependentView:
    id: UUID
    display_name: str
    birth_date: date
    gender: Gender
    school: str | None
    jersey_number: str | None
    emergency_contact_name: str | None
    emergency_contact_phone: str | None
    token_spend_requires_approval: bool
    trainers: list[TrainerLinkView]
    login: None = None  # slice 7 creates child logins


def link_view(link: TrainerPlayerLink, business_name: str) -> TrainerLinkView:
    return TrainerLinkView(link.trainer_id, business_name, link.source, link.status, link.linked_at)


async def views(repo: PlayerRepository, profiles: list[PlayerProfile]) -> list[DependentView]:
    links: dict[UUID, list[TrainerLinkView]] = defaultdict(list)
    for link, name in await repo.links_of([p.id for p in profiles]):
        links[link.player_profile_id].append(link_view(link, name))
    return [
        DependentView(
            p.id,
            p.display_name,
            p.birth_date,
            p.gender,
            p.school,
            p.jersey_number,
            p.emergency_contact_name,
            p.emergency_contact_phone,
            p.token_spend_requires_approval,
            links[p.id],
        )
        for p in profiles
    ]


class DependentService:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db, self._clock = db, clock

    async def create(
        self,
        user_id: UUID,
        data: dict[str, Any],
        trainer_ids: list[UUID],
        *,
        allow_duplicate: bool,
    ) -> DependentView:
        self._check_age(data["birth_date"])
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            await IdentityRepository(session).lock_user(user_id)  # one change per parent
            if not allow_duplicate and await repo.exists_like(
                user_id, data["display_name"], data["birth_date"]
            ):
                raise ConflictError("DUPLICATE_PLAYER", "This player already exists")
            profile = PlayerProfile(id=new_id(), owner_user_id=user_id, is_dependent=True, **data)
            session.add(profile)
            await session.flush()
            for trainer_id in dict.fromkeys(trainer_ids):
                await self._link_trainer(repo, user_id, profile.id, trainer_id)
            return (await views(repo, [profile]))[0]

    async def list_dependents(
        self, user_id: UUID, *, cursor: str | None, limit: int
    ) -> CursorPage[DependentView]:
        after = decode_cursor(cursor) if cursor else None
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            page = paginate(
                await repo.dependents_page(user_id, after, limit), limit, lambda p: p.id
            )
            return CursorPage(await views(repo, page.items), page.next_cursor, page.has_more)

    async def get(self, user_id: UUID, profile_id: UUID) -> DependentView:
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            return (await views(repo, [await self._owned(repo, user_id, profile_id)]))[0]

    async def update(
        self, user_id: UUID, profile_id: UUID, changes: dict[str, Any]
    ) -> DependentView:
        if "birth_date" in changes:  # only then: a child past 18 can still be edited (R10)
            self._check_age(changes["birth_date"])
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            await IdentityRepository(session).lock_user(user_id)
            profile = await self._owned(repo, user_id, profile_id)
            for name, value in changes.items():
                setattr(profile, name, value)
            await session.flush()
            return (await views(repo, [profile]))[0]

    def _check_age(self, birth_date: date) -> None:
        if not 1 <= age_on(birth_date, self._clock.now().date()) <= ADULT_AGE:
            raise UnprocessableError("INVALID_AGE", "A dependent must be 1 to 18 years old")

    async def _owned(
        self, repo: PlayerRepository, user_id: UUID, profile_id: UUID
    ) -> PlayerProfile:
        profile = await repo.dependent(user_id, profile_id)
        if profile is None:
            raise NotFoundError()
        return profile

    async def _link_trainer(
        self, repo: PlayerRepository, user_id: UUID, profile_id: UUID, trainer_id: UUID
    ) -> bool:
        """Only a trainer the family already has. True when a link was created or reactivated."""
        known = await repo.parent_links(user_id, trainer_id)
        if not known:
            raise NotFoundError()
        # Inherited from the parent's own link where there is one, otherwise `admin`.
        own = next((link for link, dependent in known if not dependent), None)
        return await repo.upsert_link(
            trainer_id,
            profile_id,
            source=own.source if own else LinkSource.ADMIN,
            share_link_id=own.share_link_id if own else None,
        )
