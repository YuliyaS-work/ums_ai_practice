"""Joining a trainer through a ShareLink: a new account, or a signed-in one."""

from contextlib import suppress
from dataclasses import dataclass, field, fields
from datetime import date
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.age import ADULT_AGE, age_on
from app.core.clock import Clock
from app.core.enums import (
    Gender,
    LinkSource,
    OneTimeTokenKind,
    Role,
    ShareLinkEventKind,
    ShareLinkKind,
    UserStatus,
)
from app.core.errors import (
    ConflictError,
    NotAuthenticatedError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.ids import new_id
from app.core.security import Passwords, TokenCodec
from app.db.errors import violated_constraint
from app.db.outbox import QueueName, add_job
from app.db.unit_of_work import Database
from app.models.admin import AuditAction
from app.models.identity import (
    CoachProfile,
    PlayerProfile,
    Profile,
    ShareLink,
    ShareLinkEvent,
    User,
)
from app.repositories.identity_repo import IdentityRepository
from app.repositories.player_repo import PlayerRepository
from app.repositories.share_link_repo import ShareLinkRepository
from app.services.account_mail import queue_mail
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService, ClientInfo, LoginResult
from app.services.share_link_service import invalid_link, usable_link

NEW_COACH = {"email", "password", "first_name", "last_name", "personal_data_consent"}
NEW_PLAYER = NEW_COACH | {"birth_date", "gender"}


@dataclass(frozen=True)
class Registration:
    email: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)
    first_name: str | None = field(default=None, repr=False)
    last_name: str | None = field(default=None, repr=False)
    birth_date: date | None = field(default=None, repr=False)
    gender: Gender | None = field(default=None, repr=False)
    player_profile_ids: list[UUID] | None = None
    personal_data_consent: bool | None = None

    def given(self) -> set[str]:
        return {f.name for f in fields(self) if getattr(self, f.name) is not None}


@dataclass(frozen=True)
class Redemption:
    trainer_id: UUID
    player_profile_ids: list[UUID]


def require_fields(data: Registration, expected: set[str]) -> None:
    """Which fields belong depends on the link, so this runs after the link is found."""
    wrong = sorted(data.given() ^ expected)
    if wrong:
        message = "Missing or not allowed for this invitation"
        raise UnprocessableError(
            details={"fields": [{"field": name, "message": message} for name in wrong]}
        )


def require_consent(data: Registration) -> None:
    if data.personal_data_consent is not True:
        message = "Consent to personal data processing is required"
        raise UnprocessableError(
            details={"fields": [{"field": "personal_data_consent", "message": message}]}
        )


def _account_exists() -> ConflictError:
    return ConflictError(
        "ACCOUNT_EXISTS",
        "Sign in, then open the invitation",
        details={"action": "login_then_redeem"},
    )


async def check_invited(repo: IdentityRepository, link: ShareLink, email: str) -> None:
    if await repo.fold_identifier(email) != await repo.fold_identifier(link.target_email or ""):
        raise PermissionDeniedError("LINK_EMAIL_MISMATCH", "This invitation is for another email")


def _other_role() -> ConflictError:
    return ConflictError("EMAIL_HAS_OTHER_ROLE", "Use another email for a coach account")


class RegistrationService:
    def __init__(
        self,
        db: Database,
        passwords: Passwords,
        tokens: TokenCodec,
        audit: AuditService,
        auth: AuthService,
        clock: Clock,
    ) -> None:
        self._db, self._passwords, self._tokens = db, passwords, tokens
        self._audit, self._auth, self._clock = audit, auth, clock

    async def register(self, code: str, data: Registration, client: ClientInfo) -> LoginResult:
        # The lock makes the link and account checks see one state: a loser of a race
        # gets 404, never ACCOUNT_EXISTS. It is released before hashing.
        async with self._db.transaction() as session:
            link = await usable_link(
                ShareLinkRepository(session), code, self._clock.now(), lock=True
            )
            coach = link.kind is ShareLinkKind.COACH_UNIQUE
            require_fields(data, NEW_COACH if coach else NEW_PLAYER)
            assert data.email and data.password and data.first_name and data.last_name  # noqa: S101
            require_consent(data)
            await self._check_new(IdentityRepository(session), link, data.email)
        if data.birth_date and age_on(data.birth_date, self._clock.now().date()) < ADULT_AGE:
            raise UnprocessableError("INVALID_AGE", "You must be 18 or older to register")
        await self._passwords.validate_new(
            data.password, [data.email, data.first_name, data.last_name]
        )
        password_hash = await self._passwords.hash(data.password)

        user_id = new_id()
        try:
            async with self._db.transaction() as session:
                links = ShareLinkRepository(session)
                repo = IdentityRepository(session)
                link = await usable_link(links, code, self._clock.now(), lock=True)
                await self._check_new(repo, link, data.email)
                role = Role.COACH if coach else Role.PLAYER
                repo.add(
                    User(
                        id=user_id,
                        email=data.email,
                        password_hash=password_hash,
                        role=role,
                        status=UserStatus.ACTIVE,
                        personal_data_consent_at=self._clock.now(),
                    )
                )
                await repo.flush()
                repo.add(
                    Profile(user_id=user_id, first_name=data.first_name, last_name=data.last_name)
                )
                if coach:
                    repo.add(CoachProfile(user_id=user_id, trainer_id=link.trainer_id))
                    await repo.flush()
                else:
                    assert data.birth_date and data.gender  # noqa: S101
                    profile_id = new_id()
                    repo.add(
                        PlayerProfile(
                            id=profile_id,
                            owner_user_id=user_id,
                            display_name=f"{data.first_name} {data.last_name}",
                            birth_date=data.birth_date,
                            gender=data.gender,
                        )
                    )
                    await repo.flush()
                    await PlayerRepository(session).upsert_link(
                        link.trainer_id,
                        profile_id,
                        source=LinkSource.SHARE_LINK,
                        share_link_id=link.id,
                    )
                await queue_mail(session, OneTimeTokenKind.EMAIL_VERIFICATION, user_id)
                await add_job(
                    session,
                    QueueName.DEFAULT,
                    "send_welcome_email",
                    {"user_id": str(user_id)},
                    dedup_key=f"{user_id}:welcome",
                )
                await self._audit.record(
                    action=AuditAction.USER_CREATED,
                    actor_user_id=user_id,
                    subject_type="user",
                    subject_id=user_id,
                    trainer_id=link.trainer_id,
                    details={"role": role.value, "share_link_id": str(link.id)},
                    ip_hash=self._tokens.pseudonymise(client.ip),
                )
                tokens = await self._auth.start_session(user_id, client)
                await self._use(links, link, client)  # last: the static row is hot
        except IntegrityError as err:
            if violated_constraint(err) == "uq_users_email":
                raise _account_exists() from err
            raise
        return LoginResult(user_id, tokens)

    async def redeem(
        self, code: str, user_id: UUID, data: Registration, client: ClientInfo
    ) -> Redemption:
        await self._block_child(code, user_id)
        async with self._db.transaction() as session:
            links = ShareLinkRepository(session)
            repo = IdentityRepository(session)
            # Lock order: coach link, then user, then profiles and links.
            link = await usable_link(links, code, self._clock.now(), lock=True)
            user = await repo.lock_user(user_id)
            # Again, under the lock: the account may have changed since authentication.
            if user is None or user.email is None or user.status is not UserStatus.ACTIVE:
                raise NotAuthenticatedError()
            coach = link.kind is ShareLinkKind.COACH_UNIQUE
            if coach:
                await check_invited(repo, link, user.email)
                if user.role is not Role.COACH:
                    raise _other_role()
            elif user.role is not Role.PLAYER:
                raise ConflictError("WRONG_LINK_KIND", "This invitation is for players")
            if not user.is_email_verified:
                raise PermissionDeniedError("EMAIL_NOT_VERIFIED", "Verify your email first")
            if coach:
                ids: list[UUID] = []
                created = await self._join_coach(session, links, link, user_id, data)
            else:
                ids, created = await self._link_players(session, link, user_id, data)
            if created:
                await self._use(links, link, client)
            return Redemption(link.trainer_id, ids)

    async def _block_child(self, code: str, user_id: UUID) -> None:
        async with self._db.transaction() as session:
            child = await PlayerRepository(session).parent_of_login(user_id)
            if child is None:
                return
            with suppress(NotFoundError):  # an invalid code tells a child nothing either
                link = await usable_link(ShareLinkRepository(session), code, self._clock.now())
                await add_job(
                    session,
                    QueueName.DEFAULT,
                    "notify_parent_share_link_blocked",
                    {"player_profile_id": str(child.id), "share_link_id": str(link.id)},
                    dedup_key=f"blocked:{child.id}:{link.id}",
                )
        # Raised after the commit, or the notification would roll back.
        raise PermissionDeniedError("CHILD_CANNOT_REDEEM", "Ask your parent to use this link")

    async def _join_coach(
        self,
        session: AsyncSession,
        links: ShareLinkRepository,
        link: ShareLink,
        user_id: UUID,
        data: Registration,
    ) -> bool:
        require_fields(data, set())
        current = await PlayerRepository(session).active_coach_profile(user_id)
        if current is not None:
            if current.trainer_id == link.trainer_id:
                return False
            name = await links.business_name(current.trainer_id)
            raise ConflictError(
                "COACH_ALREADY_ASSIGNED",
                "You already coach for a trainer",
                details={"trainer_business_name": name},
            )
        former = await PlayerRepository(session).coach_profile(user_id, link.trainer_id)
        if former is None:
            session.add(CoachProfile(user_id=user_id, trainer_id=link.trainer_id))
        else:
            former.is_active = True
        await session.flush()
        await self._audit.record(
            action=AuditAction.USER_UPDATED,
            actor_user_id=user_id,
            subject_type="user",
            subject_id=user_id,
            trainer_id=link.trainer_id,
            details={"changed": ["coach_association"]},
        )
        return True

    async def _link_players(
        self, session: AsyncSession, link: ShareLink, user_id: UUID, data: Registration
    ) -> tuple[list[UUID], bool]:
        players = PlayerRepository(session)
        owned = await players.owned(user_id)
        parent = any(p.is_dependent for p in owned)
        require_fields(data, {"player_profile_ids"} if parent else set())
        if parent:
            ids = list(dict.fromkeys(data.player_profile_ids or []))
            if not ids:
                raise UnprocessableError(message="Choose at least one player")
            if set(ids) - {p.id for p in owned}:
                raise NotFoundError()
        else:
            ids = [p.id for p in owned]
        created = [
            await players.upsert_link(
                link.trainer_id,
                profile_id,
                source=LinkSource.SHARE_LINK,
                share_link_id=link.id,
            )
            for profile_id in ids
        ]
        return ids, any(created)

    async def _check_new(self, repo: IdentityRepository, link: ShareLink, email: str) -> None:
        existing = await repo.get_user_by_identifier(email)
        if link.kind is ShareLinkKind.COACH_UNIQUE:
            await check_invited(repo, link, email)
            if existing is not None and existing.role is not Role.COACH:
                raise _other_role()
        if existing is not None:
            raise _account_exists()

    async def _use(self, links: ShareLinkRepository, link: ShareLink, client: ClientInfo) -> None:
        links.add(
            ShareLinkEvent(
                share_link_id=link.id,
                kind=ShareLinkEventKind.REGISTERED,
                ip_hash=self._tokens.pseudonymise(client.ip),
                user_agent_hash=self._tokens.pseudonymise(client.user_agent),
            )
        )
        if not await links.count_use(link.id):
            raise invalid_link()
