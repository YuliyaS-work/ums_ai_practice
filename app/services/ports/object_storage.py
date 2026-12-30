from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class StoredObject:
    size: int
    content_type: str
    head: bytes  # the first 12 bytes, enough to recognise an image


class ObjectStorage(Protocol):
    """Every method raises `ExternalServiceError` when the storage or its credentials fail."""

    async def presign_put(
        self, key: str, *, content_type: str, size_bytes: int, ttl_seconds: int
    ) -> str: ...

    async def presign_get(self, key: str, *, ttl_seconds: int) -> str: ...

    async def inspect(self, key: str) -> StoredObject | None: ...

    async def copy(self, source: str, target: str) -> bool:
        """False when the source does not exist."""
        ...

    async def delete(self, key: str) -> None:
        """Deleting a missing object succeeds."""
        ...
