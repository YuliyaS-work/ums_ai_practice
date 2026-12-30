import secrets

import pytest
from sqlalchemy.exc import IntegrityError

from app.bootstrap import Container
from app.core.enums import ShareLinkKind
from app.models.identity import ShareLink
from tests.factories import create_trainer


@pytest.mark.parametrize(
    ("kind", "max_uses"),
    [(ShareLinkKind.PLAYER_STATIC, 1), (ShareLinkKind.COACH_UNIQUE, None)],
)
async def test_database_rejects_a_link_with_the_wrong_limits(
    bare_container: Container, kind: ShareLinkKind, max_uses: int | None
) -> None:
    trainer = await create_trainer(bare_container)
    with pytest.raises(IntegrityError):
        async with bare_container.db.transaction() as session:
            session.add(
                ShareLink(
                    code=secrets.token_urlsafe(16),
                    trainer_id=trainer.id,
                    created_by_user_id=trainer.id,
                    kind=kind,
                    max_uses=max_uses,
                )
            )
