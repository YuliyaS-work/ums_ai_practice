"""Audit trail and partitions."""

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.bootstrap import Container
from app.core.enums import Role
from app.models.admin import AuditAction, AuditLog
from tests.factories import Account, create_user
from tests.support import FakeClock


async def record(container: Container, actor: Account) -> None:
    await container.audit.record(
        action=AuditAction.USER_UPDATED,
        actor_user_id=actor.id,
        subject_type="user",
        subject_id=actor.id,
        details={"fields": ["timezone"]},
    )


async def rows(container: Container) -> int:
    async with container.db.transaction() as session:
        return await session.scalar(select(func.count()).select_from(AuditLog)) or 0


async def test_audit_row_rolls_back_with_the_change(bare_container: Container) -> None:
    actor = await create_user(bare_container, Role.SUPER_ADMIN)
    with pytest.raises(RuntimeError):
        async with bare_container.db.transaction():
            await record(bare_container, actor)
            raise RuntimeError("change failed")
    assert await rows(bare_container) == 0
    await record(bare_container, actor)
    assert await rows(bare_container) == 1


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_log SET request_id = 'x'", "DELETE FROM audit_log", "TRUNCATE audit_log"],
)
async def test_application_role_cannot_change_audit_rows(
    bare_container: Container, statement: str
) -> None:
    await record(bare_container, await create_user(bare_container, Role.SUPER_ADMIN))
    with pytest.raises(DBAPIError, match="permission denied"):
        async with bare_container.db.transaction() as session:
            await session.execute(text(statement))


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_log SET request_id = 'x'", "DELETE FROM audit_log", "TRUNCATE audit_log"],
)
async def test_trigger_stops_even_the_table_owner(
    bare_container: Container, owner_engine: AsyncEngine, statement: str
) -> None:
    await record(bare_container, await create_user(bare_container, Role.SUPER_ADMIN))
    with pytest.raises(DBAPIError, match="append-only"):
        async with owner_engine.begin() as connection:
            await connection.execute(text(statement))


async def test_application_role_can_add_future_partitions(
    bare_container: Container, clock: FakeClock
) -> None:
    clock.advance(days=200)
    created = await bare_container.audit_partitions.ensure_upcoming()
    assert len(created) == 3
    assert await bare_container.audit_partitions.ensure_upcoming() == created  # repeatable
    async with bare_container.db.transaction() as session:
        for name in created:
            assert await session.scalar(select(func.to_regclass(name))) is not None
    with pytest.raises(DBAPIError, match="permission denied"):
        async with bare_container.db.transaction() as session:
            await session.execute(text(f"DELETE FROM {created[0]}"))
