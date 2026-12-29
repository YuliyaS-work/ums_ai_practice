import pytest
from sqlalchemy import func, select

from app.core.ids import new_id
from app.db.unit_of_work import Database
from app.models.system import OutboxJob


def row(name: str) -> OutboxJob:
    return OutboxJob(id=new_id(), queue="default", job_name=name, payload={})


async def count(db: Database) -> int:
    async with db.transaction() as session:
        return await session.scalar(select(func.count()).select_from(OutboxJob)) or 0


async def test_nested_transaction_shares_the_session(db: Database) -> None:
    async with db.transaction() as outer, db.transaction() as inner:
        assert inner is outer
        assert db.in_transaction
    assert not db.in_transaction


async def test_nested_transaction_rolls_back_with_the_outer_one(db: Database) -> None:
    with pytest.raises(RuntimeError):
        async with db.transaction():
            async with db.transaction() as inner:
                inner.add(row("noop"))
            raise RuntimeError("boom")
    assert await count(db) == 0
