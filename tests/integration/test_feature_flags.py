from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.bootstrap import Container
from app.core.redis_pool import create_redis_pool
from app.models.admin import Feature, FeatureFlag
from app.services.feature_flag_service import FeatureFlagService
from tests.factories import create_trainer
from tests.support import silent_redis


async def test_missing_flag_means_enabled_and_reads_are_cached(bare_container: Container) -> None:
    flags = bare_container.feature_flags
    trainer = await create_trainer(bare_container)
    assert await flags.enabled_map(trainer.id) == dict.fromkeys(Feature, True)
    async with bare_container.db.transaction() as session:
        session.add(
            FeatureFlag(
                trainer_id=trainer.id,
                feature=Feature.CAMPS,
                is_enabled=False,
                updated_by_user_id=trainer.id,
            )
        )
    assert await flags.is_enabled(Feature.CAMPS, trainer.id)  # cached for 60 s
    assert await bare_container.redis.ttl(f"flags:{trainer.id}") <= 60
    await bare_container.redis.delete(f"flags:{trainer.id}")
    assert not await flags.is_enabled(Feature.CAMPS, trainer.id)


async def test_a_hung_cache_falls_back_to_the_database(bare_container: Container) -> None:
    trainer = await create_trainer(bare_container)
    async with silent_redis() as url:
        redis = Redis(connection_pool=create_redis_pool(url, timeout_seconds=0.1))
        flags = FeatureFlagService(bare_container.db, redis)
        assert await flags.enabled_map(trainer.id) == dict.fromkeys(Feature, True)
        await redis.aclose(close_connection_pool=True)


async def test_a_failed_cache_write_still_answers(bare_container: Container) -> None:
    trainer = await create_trainer(bare_container)

    class ReadOnlyRedis(Redis):
        async def set(self, *args: object, **kwargs: object) -> None:
            raise RedisError("read only")

    redis = ReadOnlyRedis.from_url(bare_container.settings.redis_url)
    flags = FeatureFlagService(bare_container.db, redis)
    assert await flags.is_enabled(Feature.LPPP, trainer.id)
    await redis.aclose()
