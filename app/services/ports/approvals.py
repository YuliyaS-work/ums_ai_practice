"""What a purchasing domain provides so that an approved request takes effect."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.core.enums import ApprovalSubject


@dataclass(frozen=True)
class Purchase:
    approval_id: UUID
    trainer_id: UUID
    player_profile_id: UUID
    parent_user_id: UUID
    subject_type: ApprovalSubject
    subject_id: UUID
    amount_cents: int | None
    token_amount: int | None


class ApprovalExecutor(Protocol):
    """Events, content and tokens implement this. None is registered yet."""

    async def execute(self, purchase: Purchase) -> None:
        """Runs inside the approval transaction: database work only. Raise an AppError to
        refuse; the approval then stays pending. It must refuse a purchase that already
        exists: the child may have completed it without this approval."""
        ...
