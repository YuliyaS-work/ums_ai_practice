from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the process environment only. No env file is loaded."""

    model_config = SettingsConfigDict(env_prefix="UMS_", frozen=True)

    database_url: str = "postgresql+asyncpg://app:app@localhost:5433/ums"
    migration_database_url: str = "postgresql+asyncpg://migrator:migrator@localhost:5433/ums"
    redis_url: str = "redis://localhost:6380/0"
    redis_timeout_seconds: float = Field(default=1.0, gt=0)
    jwt_secret: SecretStr = Field(min_length=32)

    access_token_ttl_seconds: int = 900
    refresh_token_ttl_days: int = 30
    password_hash_workers: int = Field(default=4, ge=1)
    password_time_cost: int = Field(default=3, ge=3)
    db_pool_size: int = 10
    db_max_overflow: int = 10

    login_limit_per_ip: str = "10/minute"
    login_limit_per_identifier: str = "5/minute"
    default_limit: str = "300/minute"


@lru_cache
def get_settings() -> Settings:
    return Settings()
