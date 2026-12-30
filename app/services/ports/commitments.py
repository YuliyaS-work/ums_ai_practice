from typing import Protocol
from uuid import UUID


class CommitmentChecker(Protocol):
    """Implemented by domains that book players (Epic-02). None is registered yet."""

    async def blocking_rsvp_ids(self, trainer_id: UUID, player_profile_id: UUID) -> list[UUID]:
        """Future paid RSVPs. Runs inside the removal transaction."""
        ...
