"""Sessions at the service level; the HTTP behaviour is covered in tests/e2e."""

import asyncio
import contextvars

import pytest
from sqlalchemy import func, select

from app.bootstrap import Container
from app.core.enums import Role, UserStatus
from app.core.errors import NotAuthenticatedError
from app.core.security import Passwords
from app.jobs import maintenance
from app.models.admin import AuditLog
from app.models.identity import RefreshToken, User
from app.services.auth_service import ClientInfo, IssuedTokens
from tests.factories import Account, create_user
from tests.support import PASSWORD, FakeClock

CLIENT = ClientInfo(ip="203.0.113.7", user_agent="pytest")


async def login(container: Container, account: Account, password: str = PASSWORD) -> str:
    result = await container.auth.login(account.email or "", password, CLIENT)
    return result.tokens.refresh_token


async def test_login_issues_tokens_that_authenticate(bare_container: Container) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    result = await bare_container.auth.login(account.email or "", PASSWORD, CLIENT)
    principal = await bare_container.auth.authenticate(result.tokens.access_token)
    assert principal.user_id == account.id


async def test_refresh_tokens_and_client_details_are_stored_hashed(
    bare_container: Container,
) -> None:
    token = await login(bare_container, await create_user(bare_container, Role.PLAYER))
    async with bare_container.db.transaction() as session:
        row = (await session.scalars(select(RefreshToken))).one()
    assert token not in row.token_hash
    assert row.ip_hash is not None and "203.0.113.7" not in row.ip_hash


@pytest.mark.parametrize("status", [UserStatus.PENDING, UserStatus.INACTIVE])
async def test_login_is_refused_unless_active(
    bare_container: Container, status: UserStatus
) -> None:
    account = await create_user(bare_container, Role.PLAYER, status=status)
    with pytest.raises(NotAuthenticatedError) as err:
        await login(bare_container, account)
    assert err.value.code == "INVALID_CREDENTIALS"


async def test_reuse_revocation_survives_the_raised_error(bare_container: Container) -> None:
    first = await login(bare_container, await create_user(bare_container, Role.PLAYER))
    second = (await bare_container.auth.refresh(first, CLIENT)).refresh_token
    with pytest.raises(NotAuthenticatedError) as err:
        await bare_container.auth.refresh(first, CLIENT)
    assert err.value.code == "REFRESH_REUSE_DETECTED"
    with pytest.raises(NotAuthenticatedError):
        await bare_container.auth.refresh(second, CLIENT)


async def test_a_replay_racing_a_rotation_leaves_no_live_token(bare_container: Container) -> None:
    """The rotation's new token is not committed yet when the replay starts revoking."""
    auth = bare_container.auth
    first = await login(bare_container, await create_user(bare_container, Role.PLAYER))
    second = (await auth.refresh(first, CLIENT)).refresh_token
    async with bare_container.db.transaction():
        third = (await auth.refresh(second, CLIENT)).refresh_token
        # An empty context, so the replay gets a transaction of its own.
        replay = asyncio.create_task(auth.refresh(first, CLIENT), context=contextvars.Context())
        await asyncio.sleep(0.5)
        assert not replay.done()
    with pytest.raises(NotAuthenticatedError):
        await replay
    with pytest.raises(NotAuthenticatedError):
        await auth.refresh(third, CLIENT)


async def test_logout_ignores_a_token_that_does_not_exist(bare_container: Container) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    token = await login(bare_container, account)
    await bare_container.auth.logout(account.id, token[::-1])
    await bare_container.auth.refresh(token, CLIENT)
    with pytest.raises(NotAuthenticatedError) as err:
        await bare_container.auth.refresh(token[::-1], CLIENT)
    assert err.value.code == "INVALID_REFRESH_TOKEN"


def test_client_details_and_tokens_stay_out_of_reprs() -> None:
    assert "203.0.113.7" not in repr(CLIENT)
    tokens = IssuedTokens(access_token="aaa.bbb", refresh_token="ccc-ddd", expires_in=900)
    assert "aaa.bbb" not in repr(tokens) and "ccc-ddd" not in repr(tokens)


async def test_purge_removes_tokens_a_week_after_expiry(
    bare_container: Container, clock: FakeClock
) -> None:
    await login(bare_container, await create_user(bare_container, Role.PLAYER))
    clock.advance(days=38)
    await maintenance.purge_expired_tokens({"container": bare_container})
    async with bare_container.db.transaction() as session:
        assert await session.scalar(select(func.count()).select_from(RefreshToken)) == 0


async def store_hash_with_cost(container: Container, account: Account, time_cost: int) -> str:
    passwords = Passwords(workers=1, time_cost=time_cost)
    password_hash = await passwords.hash(PASSWORD)
    passwords.close()
    async with container.db.transaction() as session:
        (await session.get_one(User, account.id)).password_hash = password_hash
    return password_hash


async def stored_hash(container: Container, account: Account) -> str:
    async with container.db.transaction() as session:
        return (await session.get_one(User, account.id)).password_hash


async def test_login_rehashes_a_password_stored_with_another_cost(
    bare_container: Container,
) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    await store_hash_with_cost(bare_container, account, 4)
    await login(bare_container, account)
    assert ",t=3," in await stored_hash(bare_container, account)
    await login(bare_container, account)


async def test_a_failed_login_leaves_the_stored_hash_alone(bare_container: Container) -> None:
    account = await create_user(bare_container, Role.PLAYER, status=UserStatus.INACTIVE)
    old = await store_hash_with_cost(bare_container, account, 4)
    with pytest.raises(NotAuthenticatedError):
        await login(bare_container, account)
    assert await stored_hash(bare_container, account) == old


async def test_parallel_logins_survive_each_others_rehash(bare_container: Container) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    await store_hash_with_cost(bare_container, account, 4)
    await asyncio.gather(*(login(bare_container, account) for _ in range(3)))


async def test_replaying_a_revoked_family_is_audited_only_once(
    bare_container: Container,
) -> None:
    first = await login(bare_container, await create_user(bare_container, Role.PLAYER))
    await bare_container.auth.refresh(first, CLIENT)
    for _ in range(3):
        with pytest.raises(NotAuthenticatedError) as err:
            await bare_container.auth.refresh(first, CLIENT)
        assert err.value.code == "REFRESH_REUSE_DETECTED"
    async with bare_container.db.transaction() as session:
        assert await session.scalar(select(func.count()).select_from(AuditLog)) == 1


async def test_a_login_does_not_outlive_a_password_change(bare_container: Container) -> None:
    """The change is not committed yet when the login has already verified the old password."""
    account = await create_user(bare_container, Role.PLAYER)
    new_hash = await bare_container.passwords.hash(PASSWORD[::-1])
    async with bare_container.db.transaction() as session:
        (await session.get_one(User, account.id)).password_hash = new_hash
        await session.flush()
        racing = asyncio.create_task(login(bare_container, account), context=contextvars.Context())
        await asyncio.sleep(0.5)
        assert not racing.done()
    with pytest.raises(NotAuthenticatedError) as err:
        await racing
    assert err.value.code == "INVALID_CREDENTIALS"
    async with bare_container.db.transaction() as session:
        assert await session.scalar(select(func.count()).select_from(RefreshToken)) == 0
