"""Composition root shared by the API, the workers, and the CLI."""

from dataclasses import dataclass

from arq.connections import ArqRedis
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import Clock, SystemClock
from app.core.config import Settings
from app.core.rate_limit import RateLimiter
from app.db.engine import create_engine
from app.db.unit_of_work import Database
from app.integrations.arq_queue import ArqJobQueue
from app.services.idempotency import IdempotencyGuard
from app.services.outbox_relay import OutboxRelay


@dataclass
class Container:
    settings: Settings
    clock: Clock
    engine: AsyncEngine
    db: Database
    redis: ArqRedis
    limiter: RateLimiter
    idempotency: IdempotencyGuard
    relay: OutboxRelay

    async def aclose(self) -> None:
        await self.redis.aclose()
        await self.engine.dispose()


def build_container(settings: Settings, clock: Clock | None = None) -> Container:
    clock = clock or SystemClock()
    engine = create_engine(settings)
    db = Database(engine)
    redis: ArqRedis = ArqRedis.from_url(settings.redis_url)
    return Container(
        settings=settings,
        clock=clock,
        engine=engine,
        db=db,
        redis=redis,
        limiter=RateLimiter(settings.redis_url),
        idempotency=IdempotencyGuard(db, clock),
        relay=OutboxRelay(db, ArqJobQueue(redis), clock),
    )
