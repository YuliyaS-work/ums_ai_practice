"""Each operation has read the account before a competing change commits, and must read it
again under the row lock."""

import asyncio
import contextvars
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

import pytest
from sqlalchemy import func, select

from app.bootstrap import Container
from app.core.enums import OneTimeTokenKind, Role, UserStatus
from app.core.errors import AppError
from app.models.identity import RefreshToken, User
from app.services.auth_service import ClientInfo
from tests.factories import Account, create_user
from tests.fakes import FakeEmailSender, token_in
from tests.support import PASSWORD, new_password

CLIENT = ClientInfo()


async def reset_token(container: Container, mailbox: FakeEmailSender, account: Account) -> str:
    await container.mail.send(OneTimeTokenKind.PASSWORD_RESET, account.id)
    return token_in(mailbox.sent[-1])


async def refused_after(
    container: Container,
    change: Callable[[], Awaitable[None]],
    racing: Coroutine[Any, Any, object],
) -> str:
    """Run `racing` while `change` is made but not committed. Returns the error code."""
    async with container.db.transaction():
        await change()
        # An empty context, so the racing call gets a transaction of its own.
        task = asyncio.create_task(racing, context=contextvars.Context())
        await asyncio.sleep(1.5)
        assert not task.done()
    with pytest.raises(AppError) as err:
        await task
    return err.value.code


def deactivation(container: Container, account: Account) -> Callable[[], Awaitable[None]]:
    async def deactivate() -> None:
        async with container.db.transaction() as session:
            (await session.get_one(User, account.id)).status = UserStatus.INACTIVE
            await session.flush()

    return deactivate


async def session_count(container: Container) -> int:
    async with container.db.transaction() as session:
        return await session.scalar(select(func.count()).select_from(RefreshToken)) or 0


async def stored_hash(container: Container, account: Account) -> str:
    async with container.db.transaction() as session:
        return (await session.get_one(User, account.id)).password_hash


@pytest.mark.parametrize(
    ("operation", "expected"),
    [("password_change", "INVALID_CURRENT_PASSWORD"), ("login", "INVALID_CREDENTIALS")],
)
async def test_the_old_password_is_useless_once_a_reset_commits(
    bare_container: Container, mailbox: FakeEmailSender, operation: str, expected: str
) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    token = await reset_token(bare_container, mailbox, account)
    auth = bare_container.auth
    racing = (
        auth.change_password(account.id, PASSWORD, new_password(), CLIENT)
        if operation == "password_change"
        else auth.login(account.email or "", PASSWORD, CLIENT)
    )

    async def reset() -> None:
        await bare_container.recovery.confirm_password_reset(token, new_password(), CLIENT)

    assert await refused_after(bare_container, reset, racing) == expected
    assert await session_count(bare_container) == 0


async def test_a_password_change_does_not_outlive_a_deactivation(
    bare_container: Container,
) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    old = await stored_hash(bare_container, account)
    racing = bare_container.auth.change_password(account.id, PASSWORD, new_password(), CLIENT)

    code = await refused_after(bare_container, deactivation(bare_container, account), racing)

    assert code == "NOT_AUTHENTICATED"
    assert await stored_hash(bare_container, account) == old
    assert await session_count(bare_container) == 0


async def test_a_reset_does_not_outlive_a_deactivation(
    bare_container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    old = await stored_hash(bare_container, account)
    token = await reset_token(bare_container, mailbox, account)
    racing = bare_container.recovery.confirm_password_reset(token, new_password(), CLIENT)

    code = await refused_after(bare_container, deactivation(bare_container, account), racing)

    assert code == "INVALID_TOKEN"
    assert await stored_hash(bare_container, account) == old
