from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.core.enums import OneTimeTokenKind, Role, UserStatus
from app.core.errors import ConflictError, NotFoundError
from app.core.ids import new_id
from app.core.security import Passwords
from app.db.unit_of_work import Database
from app.models.admin import AuditAction
from app.models.identity import Profile, TrainerProfile, User
from app.repositories.identity_repo import IdentityRepository
from app.services.account_mail import queue_mail
from app.services.audit_service import AuditService


@dataclass(frozen=True)
class ProfileView:
    first_name: str
    last_name: str
    phone: str | None
    school: str | None
    timezone: str
    avatar_url: str | None


@dataclass(frozen=True)
class MeView:
    id: UUID
    role: Role
    status: UserStatus
    email: str | None
    username: str | None
    is_email_verified: bool
    must_change_password: bool
    is_child: bool
    trainer_id: UUID | None
    player_profile_id: UUID | None
    impersonated_by: UUID | None
    profile: ProfileView


@dataclass(frozen=True)
class TrainerView:
    id: UUID
    email: str
    business_name: str
    slug: str
    status: UserStatus


def _violated_constraint(err: IntegrityError) -> str | None:
    return getattr(getattr(err.orig, "__cause__", None), "constraint_name", None)


class UserService:
    def __init__(self, db: Database, passwords: Passwords, audit: AuditService) -> None:
        self._db, self._passwords, self._audit = db, passwords, audit

    async def get_me(self, user_id: UUID) -> MeView:
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            principal = await repo.get_principal(user_id)
            user = await repo.get_user(user_id)
            profile = await repo.get_profile(user_id)
        if principal is None or user is None or profile is None:
            raise NotFoundError()
        return MeView(
            id=user.id,
            role=user.role,
            status=user.status,
            email=user.email,
            username=user.username,
            is_email_verified=user.is_email_verified,
            must_change_password=user.must_change_password,
            is_child=principal.is_child,
            trainer_id=principal.trainer_id,
            player_profile_id=principal.player_profile_id,
            impersonated_by=None,  # set by the impersonation slice
            profile=ProfileView(
                first_name=profile.first_name,
                last_name=profile.last_name,
                phone=profile.phone,
                school=profile.school,
                timezone=profile.timezone,
                avatar_url=None,  # object storage arrives with the uploads slice
            ),
        )

    async def provision_trainer(
        self,
        admin_id: UUID,
        *,
        email: str,
        first_name: str,
        last_name: str,
        phone: str | None,
        business_name: str,
        slug: str,
    ) -> TrainerView:
        """The account, both profiles, the audit row, and the invite commit together."""
        # Outside the transaction: hashing must not hold a database connection.
        password_hash = await self._passwords.unusable_hash()
        user_id = new_id()
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            repo.add(
                User(
                    id=user_id,
                    email=email,
                    password_hash=password_hash,
                    role=Role.TRAINER,
                    status=UserStatus.PENDING,
                    must_change_password=True,
                )
            )
            # The unique constraints decide, so two parallel requests cannot both succeed.
            try:
                await repo.flush()
                repo.add(
                    Profile(
                        user_id=user_id, first_name=first_name, last_name=last_name, phone=phone
                    )
                )
                repo.add(TrainerProfile(user_id=user_id, business_name=business_name, slug=slug))
                await repo.flush()
            except IntegrityError as err:
                constraint = _violated_constraint(err)
                if constraint == "uq_users_email":
                    raise ConflictError("EMAIL_TAKEN", "Email is already registered") from err
                if constraint == "uq_trainer_profiles_slug":
                    raise ConflictError("SLUG_TAKEN", "Slug is already in use") from err
                raise
            await self._audit.record(
                action=AuditAction.TRAINER_CREATED,
                actor_user_id=admin_id,
                subject_type="user",
                subject_id=user_id,
                trainer_id=user_id,
                details={"role": Role.TRAINER.value},
            )
            await queue_mail(session, OneTimeTokenKind.TRAINER_SETUP, user_id)
        return TrainerView(user_id, email, business_name, slug, UserStatus.PENDING)

    async def create_super_admin(
        self, *, email: str, password: str, first_name: str, last_name: str
    ) -> UUID:
        """Reachable from the command line only, never from an endpoint."""
        await self._passwords.validate_new(password, [email, first_name, last_name])
        password_hash = await self._passwords.hash(password)
        user_id = new_id()
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            repo.add(
                User(
                    id=user_id,
                    email=email,
                    password_hash=password_hash,
                    role=Role.SUPER_ADMIN,
                    status=UserStatus.ACTIVE,
                    is_email_verified=True,
                )
            )
            try:
                await repo.flush()
            except IntegrityError as err:
                raise ConflictError("EMAIL_TAKEN", "Email is already registered") from err
            repo.add(Profile(user_id=user_id, first_name=first_name, last_name=last_name))
            await self._audit.record(
                action=AuditAction.USER_CREATED,
                actor_user_id=user_id,
                subject_type="user",
                subject_id=user_id,
                details={"role": Role.SUPER_ADMIN.value},
                request_id="cli",
            )
        return user_id
