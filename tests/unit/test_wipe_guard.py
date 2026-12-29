import pytest

from app.core.config import Settings
from tests.support import require_disposable_targets

APP_URL = "postgresql+asyncpg://app:app@localhost:5433/ums_test"
OWNER_URL = "postgresql+asyncpg://migrator:migrator@localhost:5433/ums_test"
REDIS_URL = "redis://localhost:6380/1"


def build(
    database_url: str = APP_URL,
    migration_database_url: str = OWNER_URL,
    redis_url: str = REDIS_URL,
) -> Settings:
    return Settings(
        jwt_secret="x" * 32,
        database_url=database_url,
        migration_database_url=migration_database_url,
        redis_url=redis_url,
    )


def test_accepts_test_targets() -> None:
    require_disposable_targets(build())
    require_disposable_targets(build(database_url=f"{APP_URL}?ssl=disable"))


@pytest.mark.parametrize(
    ("name", "url"),
    [
        ("database_url", "postgresql+asyncpg://app:app@localhost:5433/ums"),
        ("database_url", f"{APP_URL}?database=ums"),
        ("migration_database_url", "postgresql+asyncpg://m:m@localhost:5433/ums"),
        ("migration_database_url", "postgresql+asyncpg://m:m@localhost/ums?application_name=_test"),
        ("redis_url", "redis://localhost:6380/0"),
        ("redis_url", "redis://localhost:6380"),
        ("redis_url", "redis://localhost:6380/1?db=0"),
    ],
)
def test_refuses_to_wipe_a_non_test_target(name: str, url: str) -> None:
    with pytest.raises(RuntimeError, match=f"UMS_{name.upper()}"):
        require_disposable_targets(build(**{name: url}))
