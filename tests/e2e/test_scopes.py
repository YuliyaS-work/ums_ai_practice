"""Scope dependencies, exercised through routes mounted only for this test."""

from collections.abc import AsyncIterator
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI

from app.api.deps import (
    Caller,
    CoachScopeDep,
    PlayerScope,
    SuperAdminScopeDep,
    TrainerScopeDep,
    player_scope,
    require,
)
from app.bootstrap import Container
from app.core.config import Settings
from app.core.enums import LinkStatus, Role, UserStatus
from app.main import create_app
from app.repositories.identity_repo import Principal
from tests.factories import (
    Account,
    create_coach,
    create_player_profile,
    create_trainer,
    create_user,
    link,
    sign_in,
)


def add_probe_routes(app: FastAPI) -> None:
    @app.get("/probe/admin")
    async def admin(scope: SuperAdminScopeDep) -> str:
        return str(scope.admin_id)

    @app.get("/probe/trainer")
    async def trainer(scope: TrainerScopeDep) -> str:
        return str(scope.trainer_id)

    @app.get("/probe/coach")
    async def coach(scope: CoachScopeDep) -> str:
        return str(scope.trainer_id)

    @app.get("/probe/player")
    async def player(
        scope: Annotated[PlayerScope, Depends(player_scope(Caller.PLAYER, Caller.CHILD))],
    ) -> list[str]:
        return [str(p) for p in scope.player_profile_ids]

    @app.get("/probe/adults")
    async def adults(principal: Annotated[Principal, Depends(require(Caller.PLAYER))]) -> None:
        return None


@pytest.fixture
async def probe(
    settings: Settings, clean: None
) -> AsyncIterator[tuple[httpx.AsyncClient, Container]]:
    app = create_app(settings)
    add_probe_routes(app)
    container: Container = app.state.container
    await container.redis.flushdb()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, container
    await container.aclose()


Probe = tuple[httpx.AsyncClient, Container]


async def get(probe: Probe, path: str, account: Account) -> httpx.Response:
    client, _ = probe
    return await client.get(path, headers=await sign_in(client, account))


async def test_each_role_is_refused_on_other_roles_routes(probe: Probe) -> None:
    _, container = probe
    trainer = await create_trainer(container)
    accounts = {
        "admin": await create_user(container, Role.SUPER_ADMIN),
        "trainer": trainer,
        "coach": await create_coach(container, trainer.id),
    }
    for path in ("admin", "trainer", "coach"):
        for name, account in accounts.items():
            response = await get(probe, f"/probe/{path}", account)
            assert response.status_code == (200 if name == path else 403), (path, name)


async def test_deactivated_coach_loses_the_coach_scope(probe: Probe) -> None:
    _, container = probe
    trainer = await create_trainer(container)
    coach = await create_coach(container, trainer.id, active=False)
    assert (await get(probe, "/probe/coach", coach)).status_code == 404


async def test_unverified_coach_is_refused_the_coach_scope(probe: Probe) -> None:
    _, container = probe
    trainer = await create_trainer(container)
    coach = await create_coach(container, trainer.id, verified=False)
    response = await get(probe, "/probe/coach", coach)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"


@pytest.mark.parametrize("status", [UserStatus.PENDING, UserStatus.INACTIVE, UserStatus.DELETED])
async def test_coach_loses_the_coach_scope_when_the_trainer_is_not_active(
    probe: Probe, status: UserStatus
) -> None:
    _, container = probe
    trainer = await create_trainer(container, status=status)
    coach = await create_coach(container, trainer.id)
    assert (await get(probe, "/probe/coach", coach)).status_code == 404


async def test_password_change_required_blocks_other_routes(probe: Probe) -> None:
    _, container = probe
    trainer = await create_trainer(container, must_change_password=True)
    response = await get(probe, "/probe/trainer", trainer)
    assert response.json()["error"]["code"] == "PASSWORD_CHANGE_REQUIRED"


async def test_player_scope_needs_an_active_link_to_an_active_trainer(probe: Probe) -> None:
    _, container = probe
    player = await create_user(container, Role.PLAYER)
    profile = await create_player_profile(container, player.id)
    mine = await create_trainer(container)
    other = await create_trainer(container)
    dropped = await create_trainer(container)
    closed = await create_trainer(container, status=UserStatus.INACTIVE)
    await link(container, mine.id, profile)
    await link(container, dropped.id, profile, LinkStatus.INACTIVE)
    await link(container, closed.id, profile)

    assert (await get(probe, f"/probe/player?trainer_id={mine.id}", player)).json() == [
        str(profile)
    ]
    for trainer in (other, dropped, closed):
        response = await get(probe, f"/probe/player?trainer_id={trainer.id}", player)
        assert response.status_code == 404
    assert (await get(probe, "/probe/player", player)).status_code == 422


async def test_child_selector_covers_only_the_childs_profile(probe: Probe) -> None:
    _, container = probe
    parent = await create_user(container, Role.PLAYER)
    child = await create_user(container, Role.PLAYER, username="kid_2")
    own = await create_player_profile(container, parent.id)
    childs = await create_player_profile(container, parent.id, login_id=child.id, dependent=True)
    parents_trainer = await create_trainer(container)
    shared = await create_trainer(container)
    await link(container, parents_trainer.id, own)
    await link(container, shared.id, own)
    await link(container, shared.id, childs)

    path = f"/probe/player?trainer_id={shared.id}"
    assert (await get(probe, path, child)).json() == [str(childs)]
    assert sorted((await get(probe, path, parent)).json()) == sorted([str(own), str(childs)])
    path = f"/probe/player?trainer_id={parents_trainer.id}"
    assert (await get(probe, path, child)).status_code == 404
    assert (await get(probe, "/probe/adults", child)).status_code == 403
