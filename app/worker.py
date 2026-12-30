"""`uv run arq app.worker.CriticalWorker` and `uv run arq app.worker.DefaultWorker`."""

import logging
from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings

from app.bootstrap import build_container
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.outbox import QueueName
from app.integrations.arq_queue import queue_key
from app.jobs import emails, maintenance
from app.jobs.retry import JOB_TIMEOUT_SECONDS, MAX_TRIES


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging()
    logging.getLogger("arq").propagate = False  # ARQ has its own handler
    ctx["container"] = build_container(get_settings())


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["container"].aclose()


# ARQ reads only a settings class's own attributes, so a shared base class would be ignored.
REDIS_SETTINGS = RedisSettings.from_dsn(get_settings().redis_url)


class CriticalWorker:
    queue_name = queue_key(QueueName.CRITICAL)
    redis_settings = REDIS_SETTINGS
    on_startup = startup
    on_shutdown = shutdown
    max_tries = MAX_TRIES
    job_timeout = JOB_TIMEOUT_SECONDS
    functions: ClassVar[list[Any]] = []
    cron_jobs: ClassVar[list[Any]] = [
        cron(maintenance.relay_outbox, second=set(range(0, 60, 2))),
    ]


class DefaultWorker:
    queue_name = queue_key(QueueName.DEFAULT)
    redis_settings = REDIS_SETTINGS
    on_startup = startup
    on_shutdown = shutdown
    max_tries = MAX_TRIES
    job_timeout = JOB_TIMEOUT_SECONDS
    functions: ClassVar[list[Any]] = [
        emails.send_trainer_invite,
        emails.send_password_reset,
        emails.send_verification_email,
        emails.send_welcome_email,
        emails.notify_parent_share_link_blocked,
        emails.notify_parent_approval_request,
        maintenance.delete_stored_object,
    ]
    cron_jobs: ClassVar[list[Any]] = [
        # Daily and at start-up rather than monthly: idempotent, and a missed run cannot hurt.
        cron(maintenance.create_audit_partitions, hour=1, minute=0, run_at_startup=True),
        cron(maintenance.purge_idempotency_keys, minute=15),
        cron(maintenance.purge_expired_tokens, hour=2, minute=30),
        cron(maintenance.expire_purchase_approvals, minute=set(range(0, 60, 5))),
    ]
