"""A child asks for a purchase; the parent approves or denies it within 48 hours."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from app.core.clock import Clock
from app.core.enums import ApprovalStatus, ApprovalSubject, LinkStatus
from app.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
)
from app.core.ids import new_id
from app.core.pagination import CursorPage, decode_cursor, paginate
from app.db.outbox import QueueName, add_job
from app.db.unit_of_work import Database
from app.models.identity import PurchaseApproval
from app.repositories.approval_repo import ApprovalRepository
from app.repositories.identity_repo import IdentityRepository
from app.repositories.player_repo import PlayerRepository
from app.services.ports.approvals import ApprovalExecutor, Purchase

LIFETIME = timedelta(hours=48)


@dataclass(frozen=True)
class ApprovalView:
    id: UUID
    player_profile_id: UUID
    subject_type: ApprovalSubject
    subject_id: UUID
    amount_cents: int | None
    currency: Literal["usd"] | None
    token_amount: int | None
    status: ApprovalStatus
    requested_at: datetime
    responded_at: datetime | None
    expires_at: datetime
    parent_note: str | None = field(repr=False)


def view_of(row: PurchaseApproval) -> ApprovalView:
    return ApprovalView(
        row.id,
        row.player_profile_id,
        row.subject_type,
        row.subject_id,
        row.amount_cents,
        "usd" if row.amount_cents is not None else None,
        row.token_amount,
        row.status,
        row.requested_at,
        row.responded_at,
        row.expires_at,
        row.parent_note,
    )


def purchase_of(row: PurchaseApproval) -> Purchase:
    return Purchase(
        row.id,
        row.trainer_id,
        row.player_profile_id,
        row.parent_user_id,
        row.subject_type,
        row.subject_id,
        row.amount_cents,
        row.token_amount,
    )


class ApprovalService:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db, self._clock = db, clock
        # Purchasing domains register here at start-up.
        self.executors: dict[ApprovalSubject, ApprovalExecutor] = {}

    async def request(
        self,
        child_user_id: UUID,
        trainer_id: UUID,
        subject_type: ApprovalSubject,
        subject_id: UUID,
        *,
        amount_cents: int | None = None,
        token_amount: int | None = None,
    ) -> UUID | None:
        """Called by the purchasing domain for a child. None: no approval needed, go ahead.

        An open request for the same subject is returned only if it still asks for the same
        amount. Otherwise it is closed here, so it can never be approved later."""
        async with self._db.transaction() as session:
            players, repo = PlayerRepository(session), ApprovalRepository(session)
            child = await players.parent_of_login(child_user_id)
            if child is None or child.deleted_at is not None:
                raise NotFoundError()
            await IdentityRepository(session).lock_user(child.owner_user_id)
            link = await players.link_of(trainer_id, child.id)
            if link is None or link.status is not LinkStatus.ACTIVE:
                raise NotFoundError()
            needed = token_amount is None or child.token_spend_requires_approval
            now = self._clock.now()
            open_one = await repo.pending_for(child.id, subject_type, subject_id)
            if open_one is not None:
                asked = (open_one.amount_cents, open_one.token_amount)
                if needed and asked == (amount_cents, token_amount) and open_one.expires_at > now:
                    return open_one.id
                # Overdue, replaced, or no longer needed.
                open_one.status = ApprovalStatus.EXPIRED
                await session.flush()
            if not needed:
                return None
            row = PurchaseApproval(
                id=new_id(),
                player_profile_id=child.id,
                parent_user_id=child.owner_user_id,
                trainer_id=trainer_id,
                subject_type=subject_type,
                subject_id=subject_id,
                amount_cents=amount_cents,
                token_amount=token_amount,
                requested_at=now,
                expires_at=now + LIFETIME,
            )
            repo.add(row)
            await add_job(
                session,
                QueueName.DEFAULT,
                "notify_parent_approval_request",
                {"approval_id": str(row.id)},
                dedup_key=f"{row.id}:requested",
            )
            return row.id

    async def list_pending(
        self, parent_id: UUID, trainer_id: UUID, *, cursor: str | None, limit: int
    ) -> CursorPage[ApprovalView]:
        after = decode_cursor(cursor) if cursor else None
        async with self._db.transaction() as session:
            rows = await ApprovalRepository(session).page(
                parent_id, trainer_id, self._clock.now(), after, limit
            )
        page = paginate(rows, limit, lambda row: row.id)
        return CursorPage([view_of(r) for r in page.items], page.next_cursor, page.has_more)

    async def approve(self, parent_id: UUID, trainer_id: UUID, approval_id: UUID) -> ApprovalView:
        """The effect and the new status commit together."""
        async with self._db.transaction() as session:
            parent = await IdentityRepository(session).lock_user(parent_id)  # identity rows first
            row = await ApprovalRepository(session).lock(parent_id, trainer_id, approval_id)
            if row is None:
                raise NotFoundError()
            if parent is None or not parent.is_email_verified:
                raise PermissionDeniedError("EMAIL_NOT_VERIFIED", "Verify your email first")
            self._require_open(row)
            executor = self.executors.get(row.subject_type)
            if executor is None:  # unreachable until a purchasing domain exists
                raise ServiceUnavailableError()
            await executor.execute(purchase_of(row))
            return self._resolve(row, ApprovalStatus.APPROVED)

    async def deny(
        self, parent_id: UUID, trainer_id: UUID, approval_id: UUID, note: str | None
    ) -> ApprovalView:
        async with self._db.transaction() as session:
            await IdentityRepository(session).lock_user(parent_id)
            row = await ApprovalRepository(session).lock(parent_id, trainer_id, approval_id)
            if row is None:
                raise NotFoundError()
            self._require_open(row)
            row.parent_note = note
            return self._resolve(row, ApprovalStatus.DENIED)

    async def expire(self) -> None:
        async with self._db.transaction() as session:
            await ApprovalRepository(session).expire(self._clock.now())

    def _require_open(self, row: PurchaseApproval) -> None:
        if row.status is not ApprovalStatus.PENDING or row.expires_at <= self._clock.now():
            raise ConflictError("APPROVAL_NOT_PENDING", "This request is no longer pending")

    def _resolve(self, row: PurchaseApproval, status: ApprovalStatus) -> ApprovalView:
        # Nobody is told: a child has no address, and the parent made the decision.
        row.status, row.responded_at = status, self._clock.now()
        return view_of(row)
