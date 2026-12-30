"""Password reset, trainer setup, and email verification. Only verification needs a session."""

from uuid import UUID

from app.core.clock import Clock
from app.core.enums import OneTimeTokenKind, UserStatus
from app.core.errors import UnprocessableError
from app.core.security import Passwords, TokenCodec
from app.db.unit_of_work import Database
from app.models.admin import AuditAction
from app.models.identity import OneTimeToken
from app.repositories.identity_repo import IdentityRepository
from app.services.account_mail import can_set_password, is_awaiting_setup, queue_mail
from app.services.audit_service import AuditService
from app.services.auth_service import ClientInfo
from app.services.credentials import PASSWORD_TOKEN_KINDS, password_inputs, replace_password


def _invalid_token() -> UnprocessableError:
    return UnprocessableError("INVALID_TOKEN", "This link is invalid or has expired")


class RecoveryService:
    def __init__(
        self,
        db: Database,
        passwords: Passwords,
        tokens: TokenCodec,
        audit: AuditService,
        clock: Clock,
    ) -> None:
        self._db = db
        self._passwords = passwords
        self._tokens = tokens
        self._audit = audit
        self._clock = clock

    async def request_password_reset(self, identifier: str) -> None:
        """Silent whether or not anything is sent. Usernames have no address to send to."""
        if "@" not in identifier:
            return
        requested_at = self._clock.now()
        async with self._db.transaction() as session:
            user = await IdentityRepository(session).get_user_by_identifier(identifier)
            if user is not None and can_set_password(user):
                await queue_mail(
                    session,
                    OneTimeTokenKind.PASSWORD_RESET,
                    user.id,
                    requested_at=requested_at,
                )

    async def confirm_password_reset(
        self, token: str, new_password: str, client: ClientInfo
    ) -> None:
        """Also completes trainer setup."""
        token_hash = self._tokens.hash_token(token)
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            row = await repo.get_one_time_token(token_hash)
            if row is None or not self._is_live(row, PASSWORD_TOKEN_KINDS):
                raise _invalid_token()
            user = await repo.get_user(row.user_id)
            profile = await repo.get_profile(row.user_id)
        if user is None or profile is None or not can_set_password(user):
            raise _invalid_token()
        # After the token check, so that guesses cost no hashing; outside the transaction.
        await self._passwords.validate_new(new_password, password_inputs(user, profile))
        password_hash = await self._passwords.hash(new_password)

        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            user = await repo.lock_user(user.id)
            row = await repo.lock_one_time_token(token_hash)
            if (
                user is None
                or row is None
                or not self._is_live(row, PASSWORD_TOKEN_KINDS)
                or not can_set_password(user)
            ):
                raise _invalid_token()
            if is_awaiting_setup(user):
                user.status = UserStatus.ACTIVE
            user.is_email_verified = True  # the link reached this address
            await replace_password(repo, user, password_hash, self._clock.now())
            await self._record_change(user.id, ["password"], row.kind, client)

    async def request_email_verification(self, user_id: UUID) -> None:
        """Nothing is queued for a verified address or an account without one."""
        async with self._db.transaction() as session:
            user = await IdentityRepository(session).get_user(user_id)
            if user is not None and user.email is not None and not user.is_email_verified:
                await queue_mail(session, OneTimeTokenKind.EMAIL_VERIFICATION, user.id)

    async def verify_email(self, token: str, user_id: UUID, client: ClientInfo) -> None:
        """`user_id` is the signed-in account. The emailed link alone proves only the address,
        not that its owner created the account."""
        kinds = (OneTimeTokenKind.EMAIL_VERIFICATION,)
        token_hash = self._tokens.hash_token(token)
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            found = await repo.get_one_time_token(token_hash)
            if found is None or found.user_id != user_id:
                raise _invalid_token()
            user = await repo.lock_user(found.user_id)
            row = await repo.lock_one_time_token(token_hash)
            if (
                user is None
                or row is None
                or not self._is_live(row, kinds)
                or user.status is not UserStatus.ACTIVE
            ):
                raise _invalid_token()
            user.is_email_verified = True
            await repo.consume_one_time_tokens(user.id, kinds, self._clock.now())
            await self._record_change(user.id, ["is_email_verified"], row.kind, client)

    def _is_live(self, row: OneTimeToken, kinds: tuple[OneTimeTokenKind, ...]) -> bool:
        return row.kind in kinds and row.consumed_at is None and row.expires_at > self._clock.now()

    async def _record_change(
        self, user_id: UUID, changed: list[str], via: str, client: ClientInfo
    ) -> None:
        await self._audit.record(
            action=AuditAction.USER_UPDATED,
            actor_user_id=user_id,
            subject_type="user",
            subject_id=user_id,
            details={"changed": changed, "via": via},
            ip_hash=self._tokens.pseudonymise(client.ip),
        )
