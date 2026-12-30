"""A parent's dependent player profiles, and which trainers a family trains with."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any
from uuid import UUID

from app.core.age import ADULT_AGE, age_on
from app.core.clock import Clock
from app.core.enums import Gender, LinkSource, LinkStatus, UserStatus
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.core.ids import new_id
from app.core.pagination import CursorPage, decode_cursor, paginate
from app.db.unit_of_work import Database
from app.models.identity import PlayerProfile, TrainerPlayerLink
from app.repositories.identity_repo import IdentityRepository
from app.repositories.player_repo import PlayerRepository
from app.services.avatar_service import AvatarUrls
from app.services.child_login_service import LoginView
from app.services.ports.commitments import CommitmentChecker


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
    display_name: str = field(repr=False)
    birth_date: date = field(repr=False)
    gender: Gender = field(repr=False)
    school: str | None = field(repr=False)
    jersey_number: str | None = field(repr=False)
    emergency_contact_name: str | None = field(repr=False)
    emergency_contact_phone: str | None = field(repr=False)
    token_spend_requires_approval: bool
    trainers: list[TrainerLinkView]
    login: LoginView | None = None
    avatar_url: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ProfileRef:
    id: UUID
    display_name: str = field(repr=False)


@dataclass(frozen=True)
class TrainerContext:
    trainer_id: UUID
    business_name: str
    player_profiles: list[ProfileRef]
    logo_url: str | None = None  # trainer branding is not built


def link_view(link: TrainerPlayerLink, business_name: str) -> TrainerLinkView:
    return TrainerLinkView(link.trainer_id, business_name, link.source, link.status, link.linked_at)


async def views(
    repo: PlayerRepository, profiles: list[PlayerProfile]
) -> list[tuple[DependentView, str | None]]:
    """Each view with its avatar key, to be signed by `signed` after the transaction."""
    links: dict[UUID, list[TrainerLinkView]] = defaultdict(list)
    for link, name in await repo.links_of([p.id for p in profiles]):
        links[link.player_profile_id].append(link_view(link, name))
    logins = {
        profile_id: LoginView(user.username or "", user.status is UserStatus.ACTIVE)
        for profile_id, user in (await repo.logins_of([p.id for p in profiles])).items()
    }
    return [
        (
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
                logins.get(p.id),
            ),
            p.avatar_key,
        )
        for p in profiles
    ]


async def signed(
    rows: list[tuple[DependentView, str | None]], avatar_urls: AvatarUrls
) -> list[DependentView]:
    return [replace(view, avatar_url=await avatar_urls.of(key)) for view, key in rows]


class DependentService:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        avatar_urls: AvatarUrls,
        commitment_checkers: Sequence[CommitmentChecker] = (),
    ) -> None:
        self._db, self._clock = db, clock
        self._avatar_urls = avatar_urls
        self._checkers = commitment_checkers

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
            rows = await views(repo, [profile])
        return (await signed(rows, self._avatar_urls))[0]

    async def list_dependents(
        self, user_id: UUID, *, cursor: str | None, limit: int
    ) -> CursorPage[DependentView]:
        after = decode_cursor(cursor) if cursor else None
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            page = paginate(
                await repo.dependents_page(user_id, after, limit), limit, lambda p: p.id
            )
            rows = await views(repo, page.items)
        return CursorPage(await signed(rows, self._avatar_urls), page.next_cursor, page.has_more)

    async def get(self, user_id: UUID, profile_id: UUID) -> DependentView:
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            profile = await self._owned(repo, user_id, profile_id)
            rows = await views(repo, [profile])
        return (await signed(rows, self._avatar_urls))[0]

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
            rows = await views(repo, [profile])
        return (await signed(rows, self._avatar_urls))[0]

    async def add_trainer(
        self, user_id: UUID, profile_id: UUID, trainer_id: UUID
    ) -> tuple[TrainerLinkView, bool]:
        """The flag says whether a link was created or reactivated."""
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            await IdentityRepository(session).lock_user(user_id)
            await self._owned(repo, user_id, profile_id)
            created = await self._link_trainer(repo, user_id, profile_id, trainer_id)
            view = next(
                link_view(link, name)
                for link, name in await repo.links_of([profile_id])
                if link.trainer_id == trainer_id
            )
            return view, created

    async def remove_trainer(self, user_id: UUID, profile_id: UUID, trainer_id: UUID) -> None:
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            await IdentityRepository(session).lock_user(user_id)
            await self._owned(repo, user_id, profile_id)
            link = await repo.link_of(trainer_id, profile_id)
            if link is None:
                raise NotFoundError()
            if link.status is LinkStatus.ACTIVE:
                await self._check_commitments([link])
                link.status = LinkStatus.INACTIVE

    async def remove(self, user_id: UUID, profile_id: UUID) -> None:
        """Hides the profile and ends its links and login. Not GDPR erasure."""
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            identity = IdentityRepository(session)
            await identity.lock_user(user_id)
            profile = await self._owned(repo, user_id, profile_id)
            active = [
                link
                for link, _ in await repo.links_of([profile_id])
                if link.status is LinkStatus.ACTIVE
            ]
            await self._check_commitments(active)
            for link in active:
                link.status = LinkStatus.INACTIVE
            profile.deleted_at = self._clock.now()
            if profile.login_user_id is not None:
                login = await identity.lock_user(profile.login_user_id)
                if login is not None:
                    login.status = UserStatus.INACTIVE
                    await identity.flush()
                    await identity.revoke_user_sessions(login.id, self._clock.now())

    async def contexts(
        self, user_id: UUID, *, is_child: bool, cursor: str | None, limit: int
    ) -> CursorPage[TrainerContext]:
        after = decode_cursor(cursor) if cursor else None
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            rows = await repo.context_rows(user_id, is_child=is_child, after=after, limit=limit)
            page = paginate(rows, limit, lambda row: row[0])
            members: dict[UUID, list[ProfileRef]] = defaultdict(list)
            for trainer_id, profile_id, name in await repo.context_profiles(
                user_id, [t for t, _ in page.items], is_child=is_child
            ):
                members[trainer_id].append(ProfileRef(profile_id, name))
        items = [TrainerContext(t, name, members[t]) for t, name in page.items]
        return CursorPage(items, page.next_cursor, page.has_more)

    async def _check_commitments(self, links: list[TrainerPlayerLink]) -> None:
        blocking = [
            str(rsvp_id)
            for link in links
            for checker in self._checkers
            for rsvp_id in await checker.blocking_rsvp_ids(link.trainer_id, link.player_profile_id)
        ]
        if blocking:
            raise ConflictError(
                "ACTIVE_COMMITMENTS",
                "Cancel upcoming bookings first",
                details={"rsvp_ids": blocking},
            )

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
