"""Emails that carry no one-time link."""

from uuid import UUID

from app.core.enums import UserStatus
from app.db.unit_of_work import Database
from app.repositories.identity_repo import IdentityRepository
from app.services.ports.email_sender import Email, EmailSender


class NotificationMail:
    def __init__(self, db: Database, sender: EmailSender) -> None:
        self._db, self._sender = db, sender

    async def welcome(self, user_id: UUID) -> None:
        async with self._db.transaction() as session:
            user = await IdentityRepository(session).get_user(user_id)
        if user is None or user.email is None or user.status is not UserStatus.ACTIVE:
            return
        await self._sender.send(
            Email(to=user.email, subject="Welcome", body="Your account is ready.\n")
        )
