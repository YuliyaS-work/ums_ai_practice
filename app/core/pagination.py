"""Keyset pagination. The cursor is the last id of a page; UUIDv7 ids sort by creation time."""

import base64
import binascii
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from app.core.errors import UnprocessableError


@dataclass(frozen=True)
class CursorPage[T]:
    items: list[T]
    next_cursor: str | None
    has_more: bool


def encode_cursor(last_id: UUID) -> str:
    return base64.urlsafe_b64encode(last_id.bytes).decode().rstrip("=")


def decode_cursor(cursor: str) -> UUID:
    try:
        return UUID(bytes=base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (ValueError, binascii.Error) as err:
        raise UnprocessableError(message="Invalid cursor") from err


def paginate[T](rows: Sequence[T], limit: int, key: Callable[[T], UUID]) -> CursorPage[T]:
    """`rows` must have been selected with `limit + 1`."""
    has_more = len(rows) > limit
    items = list(rows[:limit])
    next_cursor = encode_cursor(key(items[-1])) if has_more else None
    return CursorPage(items=items, next_cursor=next_cursor, has_more=has_more)
