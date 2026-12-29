from collections.abc import Mapping
from typing import Protocol


class QueueUnavailableError(Exception):
    """The queue cannot be reached, so the next enqueue would fail the same way."""


class JobQueue(Protocol):
    async def enqueue(
        self, queue: str, job_name: str, payload: Mapping[str, str], job_id: str
    ) -> None:
        """Raise `QueueUnavailableError` on a connection failure or timeout."""
        ...
