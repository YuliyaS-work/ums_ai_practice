"""Emails that carry no one-time link."""

from uuid import UUID

from app.core.enums import UserStatus
from app.db.unit_of_work import Database
from app.models.identity import PlayerProfile, ShareLink
from app.repositories.identity_repo import IdentityRepository
from app.repositories.share_link_repo import ShareLinkRepository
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

    async def share_link_blocked(self, player_profile_id: UUID, share_link_id: UUID) -> None:
        async with self._db.transaction() as session:
            child = await session.get(PlayerProfile, player_profile_id)
            link = await session.get(ShareLink, share_link_id)
            if child is None or link is None:
                return
            parent = await IdentityRepository(session).get_user(child.owner_user_id)
            name = await ShareLinkRepository(session).business_name(link.trainer_id)
        if parent is None or parent.email is None or parent.status is not UserStatus.ACTIVE:
            return
        await self._sender.send(
            Email(
                to=parent.email,
                subject="Your child tried to use an invitation",
                body=f"{child.display_name} opened an invitation from {name}. "
                "Only you can accept it.\n",
            )
        )
