"""Emails that carry no one-time link."""

from uuid import UUID

from app.core.clock import Clock
from app.core.enums import UserStatus
from app.db.unit_of_work import Database
from app.models.identity import PlayerProfile, PurchaseApproval, ShareLink
from app.repositories.approval_repo import ApprovalRepository
from app.repositories.identity_repo import IdentityRepository
from app.repositories.share_link_repo import ShareLinkRepository
from app.services.ports.email_sender import Email, EmailSender


class NotificationMail:
    def __init__(self, db: Database, sender: EmailSender, clock: Clock) -> None:
        self._db, self._sender, self._clock = db, sender, clock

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
        # An unverified address may be a stranger's, so it is not told the child's name.
        who = child.display_name if parent.is_email_verified else "Your child"
        await self._sender.send(
            Email(
                to=parent.email,
                subject="Your child tried to use an invitation",
                body=f"{who} opened an invitation from {name}. Only you can accept it.\n",
            )
        )

    async def approval_requested(self, approval_id: UUID) -> None:
        async with self._db.transaction() as session:
            approval = await session.get(PurchaseApproval, approval_id)
            if approval is None or not await ApprovalRepository(session).open_request(
                approval.parent_user_id, approval.trainer_id, approval_id, self._clock.now()
            ):
                return
            child = await session.get(PlayerProfile, approval.player_profile_id)
            parent = await IdentityRepository(session).get_user(approval.parent_user_id)
        if child is None or parent is None:
            return
        if parent.email is None or parent.status is not UserStatus.ACTIVE:
            return
        who = child.display_name if parent.is_email_verified else "Your child"
        await self._sender.send(
            Email(
                to=parent.email,
                subject="Your child asks you to approve a purchase",
                body=f"{who} asks to spend {_amount(approval)}. "
                "Sign in to approve or deny it within 48 hours.\n",
            )
        )


def _amount(approval: PurchaseApproval) -> str:
    if approval.amount_cents is None:
        return f"{approval.token_amount} tokens"
    dollars, cents = divmod(approval.amount_cents, 100)
    return f"${dollars}.{cents:02d}"
