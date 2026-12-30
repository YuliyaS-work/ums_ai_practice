from uuid import UUID

from app.bootstrap import Container
from app.core.enums import ApprovalStatus, ApprovalSubject
from app.core.ids import new_id
from app.models.identity import PurchaseApproval
from tests.factories import Family, family
from tests.fakes import FakeEmailSender, FakeExecutor
from tests.jobs import queued_jobs, run_email_jobs
from tests.support import FakeClock


async def ask(container: Container, f: Family) -> UUID:
    approval = await container.approvals.request(
        f.child.id, f.trainer.id, ApprovalSubject.EVENT_RSVP, new_id(), amount_cents=1250
    )
    assert approval is not None
    return approval


async def approval_row(container: Container, approval_id: UUID) -> PurchaseApproval:
    async with container.db.transaction() as session:
        row = await session.get(PurchaseApproval, approval_id)
    assert row
    return row


async def test_the_parent_is_emailed_about_a_request(
    bare_container: Container, mailbox: FakeEmailSender
) -> None:
    f = await family(bare_container)
    await ask(bare_container, f)

    await run_email_jobs(bare_container)

    [email] = mailbox.sent
    assert email.to == f.parent.email
    assert email.subject == "Your child asks you to approve a purchase"
    assert "Player" in email.body and "$12.50" in email.body


async def test_a_decision_queues_no_job_and_sends_no_email(
    bare_container: Container, mailbox: FakeEmailSender
) -> None:
    f = await family(bare_container)
    bare_container.approvals.executors[ApprovalSubject.EVENT_RSVP] = FakeExecutor()
    denied, approved = await ask(bare_container, f), await ask(bare_container, f)
    await run_email_jobs(bare_container)
    mailbox.sent.clear()

    await bare_container.approvals.deny(f.parent.id, f.trainer.id, denied, "Not now")
    await bare_container.approvals.approve(f.parent.id, f.trainer.id, approved)

    assert await queued_jobs(bare_container) == []
    assert mailbox.sent == []


async def test_a_request_resolved_before_the_job_runs_sends_nothing(
    bare_container: Container, mailbox: FakeEmailSender
) -> None:
    f = await family(bare_container)
    approval = await ask(bare_container, f)
    await bare_container.approvals.deny(f.parent.id, f.trainer.id, approval, None)

    await run_email_jobs(bare_container)

    assert mailbox.sent == []


async def test_expiry_touches_only_overdue_pending_requests(
    bare_container: Container, clock: FakeClock
) -> None:
    f = await family(bare_container)
    bare_container.approvals.executors[ApprovalSubject.EVENT_RSVP] = FakeExecutor()
    waiting, approved = await ask(bare_container, f), await ask(bare_container, f)
    await bare_container.approvals.approve(f.parent.id, f.trainer.id, approved)

    clock.advance(hours=48, seconds=-1)
    await bare_container.approvals.expire()
    early = (await approval_row(bare_container, waiting)).status
    clock.advance(seconds=1)
    await bare_container.approvals.expire()
    late = await approval_row(bare_container, waiting)

    assert early is ApprovalStatus.PENDING
    assert (late.status, late.responded_at) == (ApprovalStatus.EXPIRED, None)
    assert (await approval_row(bare_container, approved)).status is ApprovalStatus.APPROVED
