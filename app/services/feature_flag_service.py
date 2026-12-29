import json
from uuid import UUID

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select

from app.db.unit_of_work import Database
from app.models.admin import Feature, FeatureFlag

CACHE_TTL_SECONDS = 60
log = structlog.get_logger()


class FeatureFlagService:
    def __init__(self, db: Database, redis: "Redis") -> None:
        self._db, self._redis = db, redis

    async def is_enabled(self, feature: Feature, trainer_id: UUID) -> bool:
        return (await self.enabled_map(trainer_id))[feature]

    async def enabled_map(self, trainer_id: UUID) -> dict[Feature, bool]:
        key = f"flags:{trainer_id}"
        try:
            cached = await self._redis.get(key)
        except RedisError:
            log.warning("feature_flag_cache_unavailable")
            return await self._load(trainer_id)
        if cached is not None:
            stored = json.loads(cached)
            return {feature: stored.get(feature.value, True) for feature in Feature}
        flags = await self._load(trainer_id)
        try:
            await self._redis.set(key, json.dumps(flags), ex=CACHE_TTL_SECONDS)
        except RedisError:
            log.warning("feature_flag_cache_unavailable")
        return flags

    async def _load(self, trainer_id: UUID) -> dict[Feature, bool]:
        async with self._db.transaction() as session:
            rows = await session.scalars(
                select(FeatureFlag).where(FeatureFlag.trainer_id == trainer_id)
            )
            stored = {row.feature: row.is_enabled for row in rows}
        return {feature: stored.get(feature, True) for feature in Feature}
