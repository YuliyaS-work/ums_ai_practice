"""Trainer invitations. Whoever holds the code may use it, so codes are never logged."""

import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from app.core.clock import Clock
from app.core.enums import ShareLinkEventKind, ShareLinkKind
from app.core.errors import NotFoundError
from app.core.pagination import CursorPage, decode_cursor, paginate
from app.core.security import TokenCodec
from app.db.unit_of_work import Database
from app.models.identity import ShareLink, ShareLinkEvent
from app.repositories.share_link_repo import ShareLinkRepository
from app.services.auth_service import ClientInfo

CODE = re.compile(r"[A-Za-z0-9_-]{22}")  # token_urlsafe(16)
COACH_LINK_LIFETIME = timedelta(days=7)


def invalid_link() -> NotFoundError:
    """One answer for unknown, inactive, expired, and used up: no oracle."""
    return NotFoundError("SHARE_LINK_INVALID", "This invitation is not valid")


async def usable_link(
    repo: ShareLinkRepository, code: str, now: datetime, *, lock: bool = False
) -> ShareLink:
    """`lock` holds a coach link until commit, so that its single use is decided once."""
    link = await repo.find_by_code(code) if CODE.fullmatch(code) else None
    if link is not None and lock and link.kind is ShareLinkKind.COACH_UNIQUE:
        link = await repo.lock(link.id)
    if (
        link is None
        or not link.is_active
        or (link.expires_at is not None and link.expires_at <= now)
        or (link.max_uses is not None and link.use_count >= link.max_uses)
    ):
        raise invalid_link()
    return link


@dataclass(frozen=True)
class Preview:
    business_name: str
    kind: ShareLinkKind


class ShareLinkService:
    def __init__(self, db: Database, tokens: TokenCodec, clock: Clock) -> None:
        self._db, self._tokens, self._clock = db, tokens, clock

    async def issue(
        self, trainer_id: UUID, *, kind: ShareLinkKind, target_email: str | None
    ) -> ShareLink:
        coach = kind is ShareLinkKind.COACH_UNIQUE
        link = ShareLink(
            code=secrets.token_urlsafe(16),
            trainer_id=trainer_id,
            created_by_user_id=trainer_id,
            kind=kind,
            target_email=target_email,
            expires_at=self._clock.now() + COACH_LINK_LIFETIME if coach else None,
            max_uses=1 if coach else None,
        )
        async with self._db.transaction() as session:
            ShareLinkRepository(session).add(link)
            await session.flush()
            await session.refresh(link)  # created_at is set by the database
        return link

    async def list_links(
        self,
        trainer_id: UUID,
        *,
        kind: ShareLinkKind | None,
        is_active: bool | None,
        cursor: str | None,
        limit: int,
    ) -> CursorPage[ShareLink]:
        after = decode_cursor(cursor) if cursor else None
        async with self._db.transaction() as session:
            rows = await ShareLinkRepository(session).page(
                trainer_id, kind=kind, is_active=is_active, after=after, limit=limit
            )
        return paginate(rows, limit, lambda link: link.id)

    async def deactivate(self, trainer_id: UUID, link_id: UUID) -> None:
        async with self._db.transaction() as session:
            if not await ShareLinkRepository(session).deactivate(trainer_id, link_id):
                raise NotFoundError()

    async def preview(self, code: str, client: ClientInfo) -> Preview:
        async with self._db.transaction() as session:
            repo = ShareLinkRepository(session)
            link = await usable_link(repo, code, self._clock.now())
            repo.add(
                ShareLinkEvent(
                    share_link_id=link.id,
                    kind=ShareLinkEventKind.OPENED,
                    ip_hash=self._tokens.pseudonymise(client.ip),
                    user_agent_hash=self._tokens.pseudonymise(client.user_agent),
                )
            )
            return Preview(await repo.business_name(link.trainer_id), link.kind)
