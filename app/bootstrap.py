"""Composition root shared by the API, the workers, and the CLI."""

from dataclasses import dataclass

from arq.connections import ArqRedis
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import Clock, SystemClock
from app.core.config import LOCAL_S3_KEY, Settings
from app.core.rate_limit import RateLimiter
from app.core.redis_pool import create_redis_pool
from app.core.security import Passwords, TokenCodec
from app.db.engine import create_engine
from app.db.unit_of_work import Database
from app.integrations.arq_queue import ArqJobQueue
from app.integrations.object_storage import S3Storage
from app.integrations.smtp_email import SmtpEmailSender
from app.services.account_mail import AccountMail
from app.services.approval_service import ApprovalService
from app.services.audit_partitions import AuditPartitions
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService
from app.services.availability_service import AvailabilityService
from app.services.avatar_service import AvatarService, AvatarUrls
from app.services.child_login_service import ChildLoginService
from app.services.coach_service import CoachService
from app.services.dependent_service import DependentService
from app.services.feature_flag_service import FeatureFlagService
from app.services.idempotency import IdempotencyGuard
from app.services.notification_mail import NotificationMail
from app.services.outbox_relay import OutboxRelay
from app.services.ports.email_sender import EmailSender
from app.services.ports.object_storage import ObjectStorage
from app.services.recovery_service import RecoveryService
from app.services.registration_service import RegistrationService
from app.services.share_link_service import ShareLinkService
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
    mail: AccountMail
    recovery: RecoveryService
    share_links: ShareLinkService
    registration: RegistrationService
    notifications: NotificationMail
    dependents: DependentService
    child_logins: ChildLoginService
    approvals: ApprovalService
    availability: AvailabilityService
    storage: ObjectStorage
    avatars: AvatarService
    coaches: CoachService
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


def _smtp_sender(settings: Settings) -> EmailSender:
    password = settings.smtp_password
    return SmtpEmailSender(
        settings.smtp_host,
        settings.smtp_port,
        settings.email_from,
        starttls=settings.smtp_starttls,
        username=settings.smtp_username,
        password=password.get_secret_value() if password else None,
    )


def build_storage(settings: Settings) -> ObjectStorage:
    # Empty means unset: deployment tools often pass unset variables as empty strings.
    access = settings.s3_access_key or None
    secret = settings.s3_secret_key.get_secret_value() if settings.s3_secret_key else None
    if not access and settings.local_storage:
        access = secret = LOCAL_S3_KEY
    return S3Storage(
        settings.s3_bucket,
        region=settings.s3_region,
        endpoint_url=settings.s3_endpoint_url or None,
        access_key=access,
        secret_key=secret,
    )


def build_container(
    settings: Settings,
    clock: Clock | None = None,
    email_sender: EmailSender | None = None,
    storage: ObjectStorage | None = None,
) -> Container:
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
    auth = AuthService(db, passwords, tokens, audit, clock, settings.refresh_token_ttl_days)
    sender = email_sender or _smtp_sender(settings)
    storage = storage or build_storage(settings)
    avatar_urls = AvatarUrls(storage, settings.download_url_ttl_seconds)
    return Container(
        settings=settings,
        clock=clock,
        engine=engine,
        db=db,
        redis=redis,
        limiter=RateLimiter(settings.redis_url, timeout_seconds=settings.redis_timeout_seconds),
        passwords=passwords,
        audit=audit,
        auth=auth,
        users=UserService(db, passwords, audit, avatar_urls),
        mail=AccountMail(db, tokens, sender, clock, settings.app_base_url),
        recovery=RecoveryService(db, passwords, tokens, audit, clock),
        share_links=ShareLinkService(db, tokens, clock),
        registration=RegistrationService(db, passwords, tokens, audit, auth, clock),
        notifications=NotificationMail(db, sender, clock),
        dependents=DependentService(db, clock, avatar_urls),
        child_logins=ChildLoginService(db, passwords, audit, clock),
        approvals=ApprovalService(db, clock),
        availability=AvailabilityService(db),
        coaches=CoachService(db),
        storage=storage,
        avatars=AvatarService(db, storage, tokens, clock, settings.upload_url_ttl_seconds),
        feature_flags=FeatureFlagService(db, redis),
        idempotency=IdempotencyGuard(db, clock),
        relay=OutboxRelay(db, ArqJobQueue(redis), clock),
        audit_partitions=AuditPartitions(db, clock),
    )
