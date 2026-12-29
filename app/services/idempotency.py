"""Replay protection for endpoints that move money or consume capacity."""

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from app.core.clock import Clock
from app.core.errors import ConflictError
from app.db.unit_of_work import Database
from app.models.system import IdempotencyKey

STALE_CLAIM = timedelta(seconds=60)
RETENTION = timedelta(hours=48)


@dataclass(frozen=True)
class StoredResponse:
    status: int
    body: dict[str, object]


class IdempotencyGuard:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db, self._clock = db, clock

    async def run(
        self,
        *,
        key: str,
        principal_id: UUID,
        endpoint: str,
        request: Mapping[str, object],
        operation: Callable[[], Awaitable[StoredResponse]],
    ) -> StoredResponse:
        if self._db.in_transaction:
            raise RuntimeError("IdempotencyGuard must be the outermost call")
        request_hash = hashlib.sha256(
            json.dumps(request, sort_keys=True, default=str).encode()
        ).hexdigest()
        claim = await self._claim(key, principal_id, endpoint, request_hash)
        if isinstance(claim, StoredResponse):
            return claim

        # `claimed_at` marks this holder: once a stale claim is retaken, neither write matches.
        match = (
            IdempotencyKey.key == key,
            IdempotencyKey.principal_id == principal_id,
            IdempotencyKey.claimed_at == claim,
        )
        try:
            response = await operation()
        except Exception:
            async with self._db.transaction() as session:
                await session.execute(delete(IdempotencyKey).where(*match))
            raise
        async with self._db.transaction() as session:
            await session.execute(
                update(IdempotencyKey)
                .where(*match)
                .values(response_status=response.status, response_body=response.body)
            )
        return response

    async def purge_expired(self) -> None:
        async with self._db.transaction() as session:
            await session.execute(
                delete(IdempotencyKey).where(
                    IdempotencyKey.created_at < self._clock.now() - RETENTION
                )
            )

    async def _claim(
        self, key: str, principal_id: UUID, endpoint: str, request_hash: str
    ) -> StoredResponse | datetime:
        """Return the stored response for a replay, or the claim time once this caller holds it."""
        now = self._clock.now()
        async with self._db.transaction() as session:
            inserted = await session.scalar(
                insert(IdempotencyKey)
                .values(
                    key=key,
                    principal_id=principal_id,
                    endpoint=endpoint,
                    request_hash=request_hash,
                    claimed_at=now,
                )
                .on_conflict_do_nothing()
                .returning(IdempotencyKey.key)
            )
            if inserted is not None:
                return now
            row = await session.scalar(
                select(IdempotencyKey)
                .where(IdempotencyKey.key == key, IdempotencyKey.principal_id == principal_id)
                .with_for_update()
            )
            if row is None:  # the holder failed and released it between our two statements
                raise _in_progress()
            if (row.endpoint, row.request_hash) != (endpoint, request_hash):
                raise ConflictError("IDEMPOTENCY_KEY_REUSED", "Key used for a different request")
            if row.response_status is not None:
                return StoredResponse(row.response_status, row.response_body or {})
            if now - row.claimed_at < STALE_CLAIM:
                raise _in_progress()
            row.claimed_at = now
            return now


def _in_progress() -> ConflictError:
    return ConflictError(
        "REQUEST_IN_PROGRESS", "Request is still being processed", headers={"Retry-After": "5"}
    )
