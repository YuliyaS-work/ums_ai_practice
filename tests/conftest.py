"""Defaults match compose.yaml. Unit tests need no services; the other tiers do."""

import os
import secrets

os.environ.setdefault("UMS_JWT_SECRET", secrets.token_urlsafe(48))
os.environ.setdefault("UMS_DATABASE_URL", "postgresql+asyncpg://app:app@localhost:5433/ums_test")
os.environ.setdefault(
    "UMS_MIGRATION_DATABASE_URL",
    "postgresql+asyncpg://migrator:migrator@localhost:5433/ums_test",
)
os.environ.setdefault("UMS_REDIS_URL", "redis://localhost:6380/1")
os.environ.setdefault("UMS_S3_BUCKET", "ums-test")

pytest_plugins = ["tests.fixtures_db", "tests.fixtures_app"]
