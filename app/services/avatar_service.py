"""Two-phase avatar upload. No storage call happens inside a transaction."""

import secrets
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

import structlog

from app.core.clock import Clock
from app.core.errors import ExternalServiceError, NotFoundError, UnprocessableError
from app.core.security import TokenCodec
from app.db.outbox import QueueName, add_job
from app.db.unit_of_work import Database
from app.repositories.player_repo import PlayerRepository
from app.services.ports.object_storage import ObjectStorage, StoredObject

MAX_AVATAR_BYTES = 5 * 1024 * 1024
log = structlog.get_logger()


def _is_image(stored: StoredObject) -> bool:
    """The declared type must match the file's first bytes."""
    head = stored.head
    signatures = {
        "image/jpeg": head.startswith(b"\xff\xd8\xff"),
        "image/png": head.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": head.startswith(b"RIFF") and head[8:12] == b"WEBP",
    }
    return 0 < stored.size <= MAX_AVATAR_BYTES and signatures.get(stored.content_type, False)


@dataclass(frozen=True)
class UploadTicketView:
    upload_url: str = field(repr=False)
    headers: dict[str, str]
    key: str
    expires_at: datetime
    method: Literal["PUT"] = "PUT"


class AvatarUrls:
    """Short-lived links to stored avatars.

    Signing can renew credentials over the network, so call this outside a transaction.
    """

    def __init__(self, storage: ObjectStorage, ttl_seconds: int) -> None:
        self._storage, self._ttl = storage, ttl_seconds

    async def of(self, key: str | None) -> str | None:
        """None when signing fails: a picture must not block sign-in or a profile."""
        if not key:
            return None
        try:
            return await self._storage.presign_get(key, ttl_seconds=self._ttl)
        except ExternalServiceError:  # logged by the storage adapter
            return None


class AvatarService:
    def __init__(
        self,
        db: Database,
        storage: ObjectStorage,
        tokens: TokenCodec,
        clock: Clock,
        upload_ttl_seconds: int,
    ) -> None:
        self._db, self._storage, self._tokens = db, storage, tokens
        self._clock, self._ttl = clock, upload_ttl_seconds

    async def ticket(
        self, user_id: UUID, *, content_type: str, size_bytes: int
    ) -> UploadTicketView:
        key = self._tokens.new_upload_key(user_id)
        url = await self._storage.presign_put(
            key, content_type=content_type, size_bytes=size_bytes, ttl_seconds=self._ttl
        )
        expires_at = self._clock.now() + timedelta(seconds=self._ttl)
        return UploadTicketView(url, {"Content-Type": content_type}, key, expires_at)

    async def confirm(self, user_id: UUID, key: str, *, dependent_id: UUID | None = None) -> None:
        """Sets the caller's avatar, or that of the caller's dependent."""
        if not self._tokens.owns_upload_key(user_id, key):
            raise NotFoundError()
        if dependent_id is not None:  # before the copy, so a refusal leaves no file behind
            async with self._db.transaction() as session:
                if await PlayerRepository(session).dependent(user_id, dependent_id) is None:
                    raise NotFoundError()
        # Copy first, then check the copy: the signed URL can still overwrite `key`.
        final = f"avatars/{secrets.token_hex(16)}"
        try:
            copied = await self._storage.copy(key, final)
            saved = copied and await self._check_and_save(user_id, dependent_id, final)
        except BaseException:  # nothing else remembers `final`, so it must not be left behind
            await self._discard(user_id, dependent_id, final)
            raise
        if not copied:
            raise NotFoundError()
        if not saved:
            await self._storage.delete(key)
            raise UnprocessableError("INVALID_UPLOAD", "Not a JPEG, PNG, or WebP image up to 5 MB")
        with suppress(ExternalServiceError):  # saved already; the bucket rule cleans uploads/
            await self._storage.delete(key)

    async def _check_and_save(self, user_id: UUID, dependent_id: UUID | None, final: str) -> bool:
        """False when the file is not an accepted image; it is deleted then."""
        stored = await self._storage.inspect(final)
        if stored is None or not _is_image(stored):
            await self._storage.delete(final)
            return False
        async with self._db.transaction() as session:
            holder = await PlayerRepository(session).lock_avatar_holder(
                user_id, dependent_id=dependent_id
            )
            if holder is None:
                raise NotFoundError()
            old, holder.avatar_key = holder.avatar_key, final
            if old:
                await add_job(session, QueueName.DEFAULT, "delete_stored_object", {"key": old})
        return True

    async def _discard(self, user_id: UUID, dependent_id: UUID | None, key: str) -> None:
        """Queues the deletion of a copy that no row refers to. Never raises."""
        try:
            async with self._db.transaction() as session:
                holder = await PlayerRepository(session).lock_avatar_holder(
                    user_id, dependent_id=dependent_id
                )
                # A commit can succeed and still report an error.
                if holder is None or holder.avatar_key != key:
                    await add_job(session, QueueName.DEFAULT, "delete_stored_object", {"key": key})
        except Exception as err:  # the caller's error matters more
            log.error("avatar_discard_failed", key=key, error=type(err).__name__)
