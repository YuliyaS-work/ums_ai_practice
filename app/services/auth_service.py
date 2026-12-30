from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID

from app.core.clock import Clock
from app.core.enums import UserStatus
from app.core.errors import NotAuthenticatedError, UnprocessableError
from app.core.ids import new_id
from app.core.security import AccessClaims, Passwords, TokenCodec
from app.db.unit_of_work import Database
from app.models.admin import AuditAction
from app.models.identity import RefreshToken
from app.repositories.identity_repo import IdentityRepository, Principal
from app.services.audit_service import AuditService
from app.services.credentials import password_inputs, replace_password


@dataclass(frozen=True)
class ClientInfo:
    ip: str | None = field(default=None, repr=False)
    user_agent: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_in: int


@dataclass(frozen=True)
class LoginResult:
    user_id: UUID
    tokens: IssuedTokens


def _invalid_credentials() -> NotAuthenticatedError:
    return NotAuthenticatedError("INVALID_CREDENTIALS", "Invalid credentials")


def _wrong_current_password() -> UnprocessableError:
    return UnprocessableError("INVALID_CURRENT_PASSWORD", "Current password is wrong")


def _invalid_refresh() -> NotAuthenticatedError:
    return NotAuthenticatedError("INVALID_REFRESH_TOKEN", "Invalid refresh token")


class AuthService:
    def __init__(
        self,
        db: Database,
        passwords: Passwords,
        tokens: TokenCodec,
        audit: AuditService,
        clock: Clock,
        refresh_ttl_days: int,
    ) -> None:
        self._db = db
        self._passwords = passwords
        self._tokens = tokens
        self._audit = audit
        self._clock = clock
        self._refresh_ttl = timedelta(days=refresh_ttl_days)

    async def login(self, identifier: str, password: str, client: ClientInfo) -> LoginResult:
        # A second attempt: a parallel login may have rehashed the same password meanwhile.
        for _ in range(2):
            result = await self._try_login(identifier, password, client)
            if result is not None:
                return result
        raise _invalid_credentials()

    async def _try_login(
        self, identifier: str, password: str, client: ClientInfo
    ) -> LoginResult | None:
        """None when the stored hash changed after it was verified."""
        async with self._db.transaction() as session:
            user = await IdentityRepository(session).get_user_by_identifier(identifier)
        # Outside the transaction: hashing must not hold a database connection.
        matched = await self._passwords.verify(user.password_hash if user else None, password)
        if user is None or not matched:
            raise _invalid_credentials()
        new_hash = None
        if self._passwords.needs_rehash(user.password_hash):
            new_hash = await self._passwords.hash(password)

        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            current = await repo.lock_user(user.id)
            principal = await repo.get_principal(user.id)
            if principal is None or current is None or principal.status is not UserStatus.ACTIVE:
                raise _invalid_credentials()
            if current.password_hash != user.password_hash:
                return None
            if new_hash is not None:
                current.password_hash = new_hash
            current.last_login_at = self._clock.now()
            tokens = self._issue(repo, principal, new_id(), client)
        return LoginResult(user.id, tokens)

    async def start_session(self, user_id: UUID, client: ClientInfo) -> IssuedTokens:
        """For an account created in the caller's transaction."""
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            principal = await repo.get_principal(user_id)
            if principal is None:
                raise NotAuthenticatedError()
            return self._issue(repo, principal, new_id(), client)

    async def identifier_key(self, identifier: str) -> str:
        """One key for every spelling that finds the same account, for rate limits."""
        async with self._db.transaction() as session:
            return await IdentityRepository(session).fold_identifier(identifier)

    async def refresh(self, refresh_token: str, client: ClientInfo) -> IssuedTokens:
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            token_hash = self._tokens.hash_token(refresh_token)
            found = await repo.get_refresh_token(token_hash)
            if found is None:
                raise _invalid_refresh()
            await repo.lock_family(found.family_id)
            row = await repo.lock_refresh_token(token_hash)
            if row is None:  # purged while waiting
                raise _invalid_refresh()
            now = self._clock.now()
            if row.consumed_at is None:
                principal = await repo.get_principal(row.user_id)
                if (
                    row.revoked_at is not None
                    or row.expires_at <= now
                    or principal is None
                    or principal.status is not UserStatus.ACTIVE
                ):
                    raise _invalid_refresh()
                row.consumed_at = now
                return self._issue(repo, principal, row.family_id, client)
            # Audited only when it revokes something: audit rows are permanent, and anyone
            # holding a used token can replay it.
            if await repo.revoke_family(row.family_id, now):
                await self._audit.record(
                    action=AuditAction.REFRESH_REUSE_DETECTED,
                    actor_user_id=row.user_id,
                    subject_type="user",
                    subject_id=row.user_id,
                    details={"family_id": str(row.family_id)},
                    ip_hash=self._tokens.pseudonymise(client.ip),
                )
        # Raised after the commit: raising inside would roll the revocation back.
        raise NotAuthenticatedError("REFRESH_REUSE_DETECTED", "Refresh token was already used")

    async def logout(self, user_id: UUID, refresh_token: str) -> None:
        """Unknown tokens and other users' tokens change nothing."""
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            row = await repo.get_refresh_token(self._tokens.hash_token(refresh_token))
            if row is not None and row.user_id == user_id:
                await repo.lock_family(row.family_id)
                await repo.revoke_family(row.family_id, self._clock.now())

    async def change_password(
        self, user_id: UUID, current_password: str, new_password: str, client: ClientInfo
    ) -> IssuedTokens:
        """Ends every session, then starts one for the caller."""
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            user = await repo.get_user(user_id)
            profile = await repo.get_profile(user_id)
        if user is None or profile is None:
            raise NotAuthenticatedError()
        # Outside the transaction: hashing must not hold a database connection.
        if not await self._passwords.verify(user.password_hash, current_password):
            raise _wrong_current_password()
        if new_password == current_password:
            raise UnprocessableError("PASSWORD_UNCHANGED", "Choose a different password")
        await self._passwords.validate_new(new_password, password_inputs(user, profile))
        new_hash = await self._passwords.hash(new_password)

        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            current = await repo.lock_user(user_id)
            principal = await repo.get_principal(user_id)
            if current is None or principal is None or principal.status is not UserStatus.ACTIVE:
                raise NotAuthenticatedError()
            if current.password_hash != user.password_hash:  # changed since it was verified
                raise _wrong_current_password()
            await replace_password(repo, current, new_hash, self._clock.now())
            await self._audit.record(
                action=AuditAction.USER_UPDATED,
                actor_user_id=user_id,
                subject_type="user",
                subject_id=user_id,
                details={"changed": ["password"], "via": "password_change"},
                ip_hash=self._tokens.pseudonymise(client.ip),
            )
            return self._issue(repo, principal, new_id(), client)

    async def authenticate(self, access_token: str) -> Principal:
        claims = self._tokens.decode_access(access_token)
        async with self._db.transaction() as session:
            principal = await IdentityRepository(session).get_principal(claims.user_id)
        if principal is None or principal.status is not UserStatus.ACTIVE:
            raise NotAuthenticatedError()
        return principal

    async def purge_expired_tokens(self) -> None:
        async with self._db.transaction() as session:
            await IdentityRepository(session).purge_tokens(self._clock.now() - timedelta(days=7))

    def _issue(
        self,
        repo: IdentityRepository,
        principal: Principal,
        family_id: UUID,
        client: ClientInfo,
    ) -> IssuedTokens:
        refresh_token = self._tokens.new_opaque_token()
        repo.add(
            RefreshToken(
                user_id=principal.user_id,
                family_id=family_id,
                token_hash=self._tokens.hash_token(refresh_token),
                expires_at=self._clock.now() + self._refresh_ttl,
                ip_hash=self._tokens.pseudonymise(client.ip),
                user_agent_hash=self._tokens.pseudonymise(client.user_agent),
            )
        )
        access = self._tokens.issue_access(
            AccessClaims(principal.user_id, principal.role, principal.trainer_id)
        )
        return IssuedTokens(access, refresh_token, self._tokens.access_ttl_seconds)
