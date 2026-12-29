from datetime import timedelta

import pytest
from arq import Retry, Worker
from sqlalchemy import select

from app.bootstrap import Container
from app.core.enums import OneTimeTokenKind, Role, UserStatus
from app.db.outbox import QueueName
from app.integrations.arq_queue import queue_key
from app.jobs import emails
from app.models.identity import OneTimeToken
from app.services.account_mail import JOB_FOR_KIND, queue_mail
from app.services.ports.email_sender import EmailDeliveryError
from app.worker import REDIS_SETTINGS, DefaultWorker
from tests.factories import Account, create_trainer, create_user
from tests.fakes import FakeEmailSender, token_in
from tests.jobs import queued_jobs, run_email_jobs
from tests.support import FakeClock


async def stored_tokens(container: Container) -> list[OneTimeToken]:
    async with container.db.transaction() as session:
        return list(await session.scalars(select(OneTimeToken)))


async def queue(container: Container, kind: OneTimeTokenKind, account: Account) -> None:
    async with container.db.transaction() as session:
        await queue_mail(session, kind, account.id)


@pytest.mark.parametrize(
    ("kind", "path", "lifetime"),
    [
        (OneTimeTokenKind.PASSWORD_RESET, "/reset-password", timedelta(hours=1)),
        (OneTimeTokenKind.EMAIL_VERIFICATION, "/verify-email", timedelta(hours=24)),
    ],
)
async def test_the_job_emails_a_link_and_stores_only_the_hash(
    bare_container: Container,
    mailbox: FakeEmailSender,
    clock: FakeClock,
    kind: OneTimeTokenKind,
    path: str,
    lifetime: timedelta,
) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    await queue(bare_container, kind, account)
    assert await queued_jobs(bare_container) == [(JOB_FOR_KIND[kind], {"user_id": str(account.id)})]

    await run_email_jobs(bare_container)

    [email] = mailbox.sent
    [row] = await stored_tokens(bare_container)
    token = token_in(email)
    assert email.to == account.email
    assert f"{bare_container.settings.app_base_url}{path}#token={token}" in email.body
    assert row.token_hash != token
    assert (row.kind, row.consumed_at) == (kind.value, None)
    assert row.expires_at == clock.now() + lifetime


async def test_a_setup_link_goes_only_to_a_pending_trainer(
    bare_container: Container, mailbox: FakeEmailSender
) -> None:
    pending = await create_trainer(bare_container, status=UserStatus.PENDING)
    for account in (pending, await create_trainer(bare_container)):
        await queue(bare_container, OneTimeTokenKind.TRAINER_SETUP, account)
    await run_email_jobs(bare_container)
    assert [email.to for email in mailbox.sent] == [pending.email]
    assert "/set-password#token=" in mailbox.sent[0].body


@pytest.mark.parametrize("status", [UserStatus.INACTIVE, UserStatus.DELETED, UserStatus.PENDING])
async def test_nothing_is_sent_to_an_account_that_cannot_use_it(
    bare_container: Container, mailbox: FakeEmailSender, status: UserStatus
) -> None:
    account = await create_user(bare_container, Role.PLAYER, status=status)
    for kind in (OneTimeTokenKind.PASSWORD_RESET, OneTimeTokenKind.EMAIL_VERIFICATION):
        await queue(bare_container, kind, account)
    await run_email_jobs(bare_container)
    assert mailbox.sent == []
    assert await stored_tokens(bare_container) == []


async def test_a_failed_delivery_is_retried(
    bare_container: Container, mailbox: FakeEmailSender
) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    payload = {"user_id": str(account.id)}
    ctx = {"container": bare_container, "job_try": 1}
    mailbox.failing = True
    with pytest.raises(Retry) as retry:
        await emails.send_password_reset(ctx, payload)
    assert isinstance(retry.value.__cause__, EmailDeliveryError)
    mailbox.failing = False
    await emails.send_password_reset(ctx, payload)
    assert len(mailbox.sent) == 1


async def test_a_queued_email_travels_through_the_relay_and_the_worker(
    bare_container: Container, mailbox: FakeEmailSender, clock: FakeClock
) -> None:
    account = await create_user(bare_container, Role.PLAYER)
    await queue(bare_container, OneTimeTokenKind.PASSWORD_RESET, account)
    clock.advance(seconds=5)  # the outbox row is stamped by the database clock
    assert await bare_container.relay.relay() == 1
    worker = Worker(
        functions=DefaultWorker.functions,
        queue_name=queue_key(QueueName.DEFAULT),
        redis_settings=REDIS_SETTINGS,
        burst=True,
        handle_signals=False,
        poll_delay=0.05,
        ctx={"container": bare_container},
    )
    try:
        await worker.main()
    finally:
        # Not `worker.close()`: with signal handling off it sends SIGUSR1, which Windows lacks.
        await worker.pool.aclose(close_connection_pool=True)
    assert [email.to for email in mailbox.sent] == [account.email]
