"""Composition root shared by the API, the workers, and the CLI."""

from dataclasses import dataclass

from arq.connections import ArqRedis
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import Clock, SystemClock
from app.core.config import Settings
from app.core.rate_limit import RateLimiter
from app.core.redis_pool import create_redis_pool
from app.core.security import Passwords, TokenCodec
from app.db.engine import create_engine
from app.db.unit_of_work import Database
from app.integrations.arq_queue import ArqJobQueue
from app.services.audit_partitions import AuditPartitions
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService
from app.services.feature_flag_service import FeatureFlagService
from app.services.idempotency import IdempotencyGuard
from app.services.outbox_relay import OutboxRelay
from app.services.user_service import UserService


@dataclass
class Container:
    settings: Settings
    clock: Clock
    engine: AsyncEngine
    db: Database
    redis: ArqRedis
    limiter: RateLimiter
    passwords: Passwords
    audit: AuditService
    auth: AuthService
    users: UserService
    feature_flags: FeatureFlagService
    idempotency: IdempotencyGuard
    relay: OutboxRelay
    audit_partitions: AuditPartitions

    async def aclose(self) -> None:
        # Each step runs even if an earlier one fails.
        try:
            await self.redis.aclose(close_connection_pool=True)
        finally:
            try:
                await self.limiter.aclose()
            finally:
                try:
                    await self.engine.dispose()
                finally:
                    self.passwords.close()


def build_container(settings: Settings, clock: Clock | None = None) -> Container:
    clock = clock or SystemClock()
    engine = create_engine(settings)
    db = Database(engine)
    # Serves the health check and the relay.
    redis = ArqRedis(
        create_redis_pool(settings.redis_url, timeout_seconds=settings.redis_timeout_seconds)
    )
    passwords = Passwords(settings.password_hash_workers, settings.password_time_cost)
    tokens = TokenCodec(
        settings.jwt_secret.get_secret_value(), settings.access_token_ttl_seconds, clock
    )
    audit = AuditService(db)
    return Container(
        settings=settings,
        clock=clock,
        engine=engine,
        db=db,
        redis=redis,
        limiter=RateLimiter(settings.redis_url, timeout_seconds=settings.redis_timeout_seconds),
        passwords=passwords,
        audit=audit,
        auth=AuthService(db, passwords, tokens, audit, clock, settings.refresh_token_ttl_days),
        users=UserService(db, passwords, audit),
        feature_flags=FeatureFlagService(db, redis),
        idempotency=IdempotencyGuard(db, clock),
        relay=OutboxRelay(db, ArqJobQueue(redis), clock),
        audit_partitions=AuditPartitions(db, clock),
    )
