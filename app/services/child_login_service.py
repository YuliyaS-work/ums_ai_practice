"""A parent gives a child a username and password, and takes them away."""

from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.enums import Role, UserStatus
from app.core.errors import ConflictError, NotFoundError
from app.core.ids import new_id
from app.core.security import Passwords
from app.db.errors import violated_constraint
from app.db.unit_of_work import Database
from app.models.admin import AuditAction
from app.models.identity import PlayerProfile, Profile, User
from app.repositories.identity_repo import IdentityRepository
from app.repositories.player_repo import PlayerRepository
from app.services.audit_service import AuditService
from app.services.credentials import replace_password


@dataclass(frozen=True)
class LoginView:
    username: str = field(repr=False)
    is_active: bool


class ChildLoginService:
    def __init__(
        self, db: Database, passwords: Passwords, audit: AuditService, clock: Clock
    ) -> None:
        self._db, self._passwords, self._audit, self._clock = db, passwords, audit, clock

    async def set_login(
        self, parent_id: UUID, profile_id: UUID, username: str, password: str
    ) -> LoginView:
        """Creates, renames, resets, or reactivates."""
        async with self._db.transaction() as session:
            child = await self._owned(session, parent_id, profile_id)
            parent = await IdentityRepository(session).get_profile(parent_id)
        assert parent  # noqa: S101
        # Outside the transaction: hashing must not hold a database connection.
        await self._passwords.validate_new(
            password, [username, child.display_name, parent.first_name, parent.last_name]
        )
        password_hash = await self._passwords.hash(password)
        try:
            async with self._db.transaction() as session:
                repo = IdentityRepository(session)
                await repo.lock_user(parent_id)  # same order as DependentService.remove
                child = await self._owned(session, parent_id, profile_id)
                if child.login_user_id is None:
                    user = await self._create(repo, child, parent, username, password_hash)
                    action = AuditAction.USER_CREATED
                else:
                    user = await self._replace(repo, child.login_user_id, username, password_hash)
                    action = AuditAction.USER_UPDATED
                await self._record(action, parent_id, user.id)
        except IntegrityError as err:
            if violated_constraint(err) == "uq_users_username":
                raise ConflictError("USERNAME_TAKEN", "Username is already in use") from err
            raise
        return LoginView(username, True)

    async def disable(self, parent_id: UUID, profile_id: UUID) -> None:
        """Keeps the account, so the same one can be reactivated. Repeating it does nothing."""
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            await repo.lock_user(parent_id)
            child = await self._owned(session, parent_id, profile_id)
            if child.login_user_id is None:
                return
            user = await repo.lock_user(child.login_user_id)
            if user is None or user.status is not UserStatus.ACTIVE:
                return
            user.status = UserStatus.INACTIVE
            await repo.flush()
            await repo.revoke_user_sessions(user.id, self._clock.now())
            await self._record(AuditAction.USER_DEACTIVATED, parent_id, user.id)

    async def _create(
        self,
        repo: IdentityRepository,
        child: PlayerProfile,
        parent: Profile,
        username: str,
        password_hash: str,
    ) -> User:
        user = User(
            id=new_id(),
            username=username,
            password_hash=password_hash,
            role=Role.PLAYER,
            status=UserStatus.ACTIVE,
        )
        repo.add(user)
        await repo.flush()
        first, _, last = child.display_name.partition(" ")
        repo.add(
            Profile(
                user_id=user.id,
                first_name=first,
                last_name=last or parent.last_name,
                timezone=parent.timezone,
            )
        )
        # Same commit as the user: it is never an unrestricted player.
        child.login_user_id = user.id
        return user

    async def _replace(
        self, repo: IdentityRepository, user_id: UUID, username: str, password_hash: str
    ) -> User:
        user = await repo.lock_user(user_id)
        assert user  # noqa: S101
        if user.status is UserStatus.DELETED:
            raise ConflictError("LOGIN_DELETED", "This login was deleted and cannot be restored")
        user.username, user.status = username, UserStatus.ACTIVE
        await repo.flush()
        await replace_password(repo, user, password_hash, self._clock.now())
        return user

    async def _record(self, action: AuditAction, parent_id: UUID, user_id: UUID) -> None:
        await self._audit.record(
            action=action,
            actor_user_id=parent_id,
            subject_type="user",
            subject_id=user_id,
            details={"via": "parent"},
        )

    async def _owned(
        self, session: AsyncSession, parent_id: UUID, profile_id: UUID
    ) -> PlayerProfile:
        profile = await PlayerRepository(session).dependent(parent_id, profile_id)
        if profile is None:
            raise NotFoundError()
        return profile
