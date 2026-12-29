from collections.abc import Mapping
from typing import Protocol


class JobQueue(Protocol):
    async def enqueue(
        self, queue: str, job_name: str, payload: Mapping[str, str], job_id: str
    ) -> None: ...
