from collections.abc import Mapping

from arq.connections import ArqRedis
from sqlalchemy import func, select

from app.db.outbox import QueueName, add_job
from app.db.unit_of_work import Database
from app.integrations.arq_queue import ArqJobQueue
from app.models.system import OutboxJob
from app.services.outbox_relay import OutboxRelay
from app.services.ports.job_queue import QueueUnavailableError
from tests.support import FakeClock


class FakeQueue:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[tuple[str, str, str]] = []

    async def enqueue(
        self, queue: str, job_name: str, payload: Mapping[str, str], job_id: str
    ) -> None:
        if self.fail:
            raise QueueUnavailableError
        self.sent.append((queue, job_name, job_id))


async def add(db: Database, queue: QueueName = QueueName.DEFAULT, **kwargs: str) -> None:
    async with db.transaction() as session:
        await add_job(session, queue, "noop", {"user_id": "1"}, **kwargs)  # type: ignore[arg-type]


async def test_add_job_ignores_a_repeated_dedup_key(db: Database) -> None:
    await add(db, dedup_key="once")
    await add(db, dedup_key="once")
    async with db.transaction() as session:
        assert await session.scalar(select(func.count()).select_from(OutboxJob)) == 1


async def test_relay_dispatches_each_row_once(db: Database, clock: FakeClock) -> None:
    queue = FakeQueue()
    relay = OutboxRelay(db, queue, clock)
    await add(db, QueueName.CRITICAL)
    clock.advance(seconds=1)
    assert await relay.relay() == 1
    assert await relay.relay() == 0
    assert queue.sent[0][:2] == ("critical", "noop")


async def test_relay_backs_off_when_the_queue_is_down(db: Database, clock: FakeClock) -> None:
    queue = FakeQueue(fail=True)
    relay = OutboxRelay(db, queue, clock)
    await add(db)
    clock.advance(seconds=1)
    assert await relay.relay() == 0
    queue.fail = False
    assert await relay.relay() == 0  # not due yet
    clock.advance(seconds=2)
    assert await relay.relay() == 1


class RejectsOneJob(FakeQueue):
    """Refuses the second job it is offered, for a reason other than the connection."""

    def __init__(self) -> None:
        super().__init__()
        self.offered = 0

    async def enqueue(
        self, queue: str, job_name: str, payload: Mapping[str, str], job_id: str
    ) -> None:
        self.offered += 1
        if self.offered == 2:
            raise ValueError("payload cannot be serialised")
        await super().enqueue(queue, job_name, payload, job_id)


async def test_relay_carries_on_past_a_job_the_queue_rejects(
    db: Database, clock: FakeClock
) -> None:
    queue = RejectsOneJob()
    for _ in range(3):
        await add(db)
    clock.advance(seconds=1)

    assert await OutboxRelay(db, queue, clock).relay() == 2

    async with db.transaction() as session:
        attempts = sorted(await session.scalars(select(OutboxJob.attempts)))
    assert attempts == [0, 0, 1]


async def test_real_queue_accepts_a_relayed_job(
    db: Database, redis: ArqRedis, clock: FakeClock
) -> None:
    await add(db)
    clock.advance(seconds=1)
    assert await OutboxRelay(db, ArqJobQueue(redis), clock).relay() == 1
    assert await redis.zcard("arq:queue:default") == 1
