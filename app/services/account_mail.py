"""One-time links sent by email: trainer setup, password reset, and email verification.

Only a token's hash is stored, so the job that sends the email is also the one that creates the
token. The queued payload carries a user id and, for a reset, the time it was requested.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.core.enums import OneTimeTokenKind, Role, UserStatus
from app.core.security import TokenCodec
from app.db.outbox import QueueName, add_job
from app.db.unit_of_work import Database
from app.models.identity import OneTimeToken, User
from app.repositories.identity_repo import IdentityRepository
from app.services.ports.email_sender import Email, EmailSender


@dataclass(frozen=True)
class _Template:
    job: str
    lifetime: timedelta
    path: str
    subject: str
    action: str


TEMPLATES = {
    OneTimeTokenKind.TRAINER_SETUP: _Template(
        "send_trainer_invite",
        timedelta(hours=24),
        "set-password",
        "Set up your trainer account",
        "set your password and activate your account",
    ),
    OneTimeTokenKind.PASSWORD_RESET: _Template(
        "send_password_reset",
        timedelta(hours=1),
        "reset-password",
        "Reset your password",
        "choose a new password",
    ),
    OneTimeTokenKind.EMAIL_VERIFICATION: _Template(
        "send_verification_email",
        timedelta(hours=24),
        "verify-email",
        "Confirm your email address",
        "confirm your email address",
    ),
}
JOB_FOR_KIND = {kind: template.job for kind, template in TEMPLATES.items()}


def can_set_password(user: User) -> bool:
    """A provisioned trainer is pending until the first password is set."""
    return user.status is UserStatus.ACTIVE or is_awaiting_setup(user)


def is_awaiting_setup(user: User) -> bool:
    return user.status is UserStatus.PENDING and user.role is Role.TRAINER


def _still_wanted(user: User, kind: OneTimeTokenKind) -> bool:
    """The account may have changed since the job was queued."""
    if kind is OneTimeTokenKind.TRAINER_SETUP:
        return is_awaiting_setup(user)
    if kind is OneTimeTokenKind.PASSWORD_RESET:
        return can_set_password(user)
    return user.status is UserStatus.ACTIVE and not user.is_email_verified


def _overtaken(user: User, kind: OneTimeTokenKind, requested_at: datetime | None) -> bool:
    """A password change cancels resets asked for before it, including ones still queued."""
    if kind is not OneTimeTokenKind.PASSWORD_RESET or user.password_changed_at is None:
        return False
    return requested_at is None or requested_at <= user.password_changed_at


async def queue_mail(
    session: AsyncSession,
    kind: OneTimeTokenKind,
    user_id: UUID,
    *,
    requested_at: datetime | None = None,
) -> None:
    """Call inside the transaction of the change that calls for the email."""
    payload = {"user_id": str(user_id)}
    if requested_at is not None:
        payload["requested_at"] = requested_at.isoformat()
    await add_job(session, QueueName.DEFAULT, JOB_FOR_KIND[kind], payload)


class AccountMail:
    def __init__(
        self, db: Database, tokens: TokenCodec, sender: EmailSender, clock: Clock, base_url: str
    ) -> None:
        self._db, self._tokens, self._sender, self._clock = db, tokens, sender, clock
        self._base_url = base_url.rstrip("/")

    async def send(
        self, kind: OneTimeTokenKind, user_id: UUID, *, requested_at: datetime | None = None
    ) -> None:
        """A retry issues a fresh token. Earlier ones stay valid until one of them is used."""
        template = TEMPLATES[kind]
        token = self._tokens.new_opaque_token()
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            # Locked, so that a password change cannot commit between this check and the insert.
            user = await repo.lock_user(user_id)
            if user is None or user.email is None or not _still_wanted(user, kind):
                return
            if _overtaken(user, kind, requested_at):
                return
            repo.add(
                OneTimeToken(
                    user_id=user.id,
                    kind=kind.value,
                    token_hash=self._tokens.hash_token(token),
                    expires_at=self._clock.now() + template.lifetime,
                )
            )
        # After the commit: no network call inside a transaction, and the link must work on arrival.
        # The token travels in the fragment, which browsers never send to a server.
        link = f"{self._base_url}/{template.path}#token={token}"
        hours = int(template.lifetime.total_seconds() // 3600)
        await self._sender.send(
            Email(
                to=user.email,
                subject=template.subject,
                body=(
                    f"Open this link to {template.action}:\n\n{link}\n\n"
                    f"It works once and expires in {hours} h. "
                    "If you did not expect this email, ignore it.\n"
                ),
            )
        )
