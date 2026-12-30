import secrets
from datetime import datetime, timedelta

import httpx
import pytest

from app.bootstrap import Container
from app.core.enums import ShareLinkKind, UserStatus
from app.models.identity import ShareLink
from tests.factories import Account, create_trainer, new_email, sign_in
from tests.support import FakeClock

LINKS = "/api/v1/trainer/share-links"


async def test_trainer_issues_lists_and_deactivates_links(
    client: httpx.AsyncClient, container: Container
) -> None:
    mine, other = await create_trainer(container), await create_trainer(container)
    auth = await sign_in(client, mine)

    static = (await client.post(LINKS, json={"kind": "player_static"}, headers=auth)).json()
    coach = await client.post(
        LINKS, json={"kind": "coach_unique", "target_email": new_email()}, headers=auth
    )

    assert static["expires_at"] is None and static["max_uses"] is None
    assert coach.status_code == 201 and coach.json()["max_uses"] == 1
    expires = datetime.fromisoformat(coach.json()["expires_at"])
    assert expires == container.clock.now() + timedelta(days=7)
    listed = (await client.get(f"{LINKS}?kind=player_static", headers=auth)).json()
    assert [item["id"] for item in listed["items"]] == [static["id"]]

    theirs = await sign_in(client, other)
    assert (await client.delete(f"{LINKS}/{static['id']}", headers=theirs)).status_code == 404
    for _ in range(2):
        assert (await client.delete(f"{LINKS}/{static['id']}", headers=auth)).status_code == 204


@pytest.mark.parametrize(
    "body", [{"kind": "coach_unique"}, {"kind": "player_static", "target_email": new_email()}]
)
async def test_target_email_belongs_to_coach_links_only(
    client: httpx.AsyncClient, container: Container, body: dict[str, str]
) -> None:
    auth = await sign_in(client, await create_trainer(container))
    assert (await client.post(LINKS, json=body, headers=auth)).status_code == 422


async def test_preview_gives_one_404_for_every_invalid_code(
    client: httpx.AsyncClient, container: Container, clock: FakeClock
) -> None:
    trainer = await create_trainer(container)
    closed = await create_trainer(container, status=UserStatus.INACTIVE)
    service = container.share_links

    async def issue(owner: Account, kind: ShareLinkKind = ShareLinkKind.PLAYER_STATIC) -> ShareLink:
        email = new_email() if kind is ShareLinkKind.COACH_UNIQUE else None
        return await service.issue(owner.id, kind=kind, target_email=email)

    live, off, hidden = await issue(trainer), await issue(trainer), await issue(closed)
    used = await issue(trainer, ShareLinkKind.COACH_UNIQUE)
    old = await issue(trainer, ShareLinkKind.COACH_UNIQUE)
    await service.deactivate(trainer.id, off.id)
    async with container.db.transaction() as session:
        (await session.get_one(ShareLink, used.id)).use_count = 1

    url = "/api/v1/public/share-links/"
    assert (await client.get(url + live.code)).json() == {
        "business_name": "Hoops",
        "kind": "player_static",
    }
    clock.advance(days=8)
    bad = [
        off.code,
        hidden.code,
        used.code,
        old.code,
        secrets.token_urlsafe(16),
        secrets.token_urlsafe(4),
        "%00",
        "a/b",
    ]
    answers = [await client.get(url + code) for code in bad]
    assert {a.status_code for a in answers} == {404}
    assert len({a.text for a in answers}) == 1
    assert answers[0].json()["error"]["code"] == "SHARE_LINK_INVALID"
