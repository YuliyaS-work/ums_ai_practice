from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# The built-in key of the compose storage server, used only for a local endpoint.
LOCAL_S3_KEY = "ums-local"


class Settings(BaseSettings):
    """Read from the process environment only. No env file is loaded."""

    model_config = SettingsConfigDict(env_prefix="UMS_", frozen=True)

    database_url: str = "postgresql+asyncpg://app:app@localhost:5433/ums"
    migration_database_url: str = "postgresql+asyncpg://migrator:migrator@localhost:5433/ums"
    redis_url: str = "redis://localhost:6380/0"
    redis_timeout_seconds: float = Field(default=1.0, gt=0)
    jwt_secret: SecretStr = Field(min_length=32)

    access_token_ttl_seconds: int = Field(default=900, gt=0)
    refresh_token_ttl_days: int = Field(default=30, gt=0)
    password_hash_workers: int = Field(default=4, ge=1)
    password_time_cost: int = Field(default=3, ge=3)
    db_pool_size: int = 10
    db_max_overflow: int = 10

    login_limit_per_ip: str = "10/minute"
    login_limit_per_identifier: str = "5/minute"
    reset_limit_per_ip: str = "10/minute"
    reset_limit_per_identifier: str = "5/hour"
    token_use_limit_per_ip: str = "10/minute"  # noqa: S105
    password_change_limit: str = "5/minute"  # noqa: S105
    verification_resend_limit: str = "5/hour"
    child_login_limit: str = "5/minute"  # per parent; bounds probing for taken usernames
    register_limit_per_ip: str = "60/hour"  # registration and redemption
    default_limit: str = "300/minute"

    # Where emailed links point. The client application serves those pages.
    app_base_url: str = "http://localhost:3000"
    email_from: str = "no-reply@ums.localhost"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_starttls: bool = False
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None

    s3_endpoint_url: str | None = "http://localhost:7070"  # empty for AWS itself
    s3_bucket: str = "ums"
    s3_region: str = "us-east-1"
    s3_access_key: str | None = None  # unset for AWS: the instance role is used
    s3_secret_key: SecretStr | None = None
    # A signed URL grants access while it lives. S3 refuses signatures older than 7 days.
    upload_url_ttl_seconds: int = Field(default=300, gt=0, le=604_800)
    download_url_ttl_seconds: int = Field(default=900, gt=0, le=604_800)
    upload_limit: str = "20/hour"  # per user

    @property
    def local_storage(self) -> bool:
        return urlsplit(self.s3_endpoint_url or "").hostname in LOCAL_HOSTS

    @model_validator(mode="after")
    def safe_storage(self) -> "Settings":
        """Signed URLs grant access, so they must not cross a network in clear text."""
        url = self.s3_endpoint_url
        if url and not self.local_storage and urlsplit(url).scheme != "https":
            raise ValueError("UMS_S3_ENDPOINT_URL must be https unless its host is local")
        if bool(self.s3_access_key) != bool(self.s3_secret_key):
            raise ValueError("Set UMS_S3_ACCESS_KEY and UMS_S3_SECRET_KEY together, or neither")
        return self

    @model_validator(mode="after")
    def safe_email_links(self) -> "Settings":
        """Emails carry one-time links, which must work and must not cross a network in clear
        text, neither in the message nor when the page is opened."""
        remote_smtp = self.smtp_host not in LOCAL_HOSTS
        if remote_smtp and not self.smtp_starttls:
            raise ValueError("UMS_SMTP_STARTTLS must be true for a remote SMTP server")
        base = urlsplit(self.app_base_url)
        local_base = base.hostname in LOCAL_HOSTS
        schemes = ("http", "https") if local_base else ("https",)
        if not base.hostname or base.scheme not in schemes:
            raise ValueError("UMS_APP_BASE_URL must be an https URL unless its host is local")
        if remote_smtp and local_base:
            raise ValueError("UMS_APP_BASE_URL must not be local with a remote SMTP server")
        if bool(self.smtp_username) != bool(self.smtp_password):
            raise ValueError("Set UMS_SMTP_USERNAME and UMS_SMTP_PASSWORD together, or neither")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
