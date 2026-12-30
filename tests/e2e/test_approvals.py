import asyncio
import secrets
from uuid import UUID

import httpx
import pytest
from sqlalchemy import func, select, update

from app.bootstrap import Container
from app.core.enums import ApprovalStatus, ApprovalSubject, LinkStatus, Role
from app.core.errors import ConflictError, NotFoundError
from app.core.ids import new_id
from app.models.identity import PlayerProfile, PurchaseApproval, TrainerPlayerLink, User
from app.services.approval_service import ApprovalView
from app.services.ports.approvals import Purchase
from tests.factories import (
    Family,
    create_coach,
    create_player_profile,
    create_trainer,
    create_user,
    family,
    link,
    sign_in,
)
from tests.fakes import FakeExecutor
from tests.support import FakeClock

APPROVALS = "/api/v1/me/approvals"


async def ask(
    container: Container, f: Family, subject_id: UUID | None = None, **amount: int
) -> UUID:
    approval = await container.approvals.request(
        f.child.id,
        f.trainer.id,
        ApprovalSubject.EVENT_RSVP,
        subject_id or new_id(),
        **(amount or {"amount_cents": 500}),
    )
    assert approval is not None
    return approval


def key() -> dict[str, str]:
    return {"Idempotency-Key": secrets.token_urlsafe(16)}


def fake_executor(container: Container) -> FakeExecutor:
    fake = FakeExecutor()
    container.approvals.executors[ApprovalSubject.EVENT_RSVP] = fake
    return fake


def decision(approval: UUID, action: str, trainer_id: UUID) -> str:
    return f"{APPROVALS}/{approval}/{action}?trainer_id={trainer_id}"


async def listed(
    client: httpx.AsyncClient, auth: dict[str, str], trainer_id: UUID
) -> httpx.Response:
    return await client.get(f"{APPROVALS}?trainer_id={trainer_id}", headers=auth)


async def test_parent_lists_and_approves_a_request(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    fake = fake_executor(container)
    approval = await ask(container, f)
    auth = await sign_in(client, f.parent)

    before = (await listed(client, auth, f.trainer.id)).json()["items"]
    done = await client.post(decision(approval, "approve", f.trainer.id), headers=auth | key())

    assert [(i["id"], i["currency"], i["checkout_url"]) for i in before] == [
        (str(approval), "usd", None)
    ]
    assert done.status_code == 200
    assert done.json()["status"] == "approved" and done.json()["responded_at"]
    assert [p.approval_id for p in fake.done] == [approval]
    assert (await listed(client, auth, f.trainer.id)).json()["items"] == []


@pytest.mark.parametrize("same_key", [False, True])
async def test_ten_parallel_approvals_have_one_effect(
    client: httpx.AsyncClient, container: Container, same_key: bool
) -> None:
    f = await family(container)
    fake = fake_executor(container)
    approval = await ask(container, f)
    auth, shared = await sign_in(client, f.parent), key()
    url = decision(approval, "approve", f.trainer.id)

    got = await asyncio.gather(
        *(client.post(url, headers=auth | (shared if same_key else key())) for _ in range(10))
    )

    assert len(fake.done) == 1
    ok = [r for r in got if r.status_code == 200]
    codes = {r.json()["error"]["code"] for r in got if r.status_code != 200}
    if same_key:
        assert ok and codes <= {"REQUEST_IN_PROGRESS"}
        assert (await client.post(url, headers=auth | shared)).json() == ok[0].json()
        assert len(fake.done) == 1
    else:
        assert len(ok) == 1 and codes == {"APPROVAL_NOT_PENDING"}


@pytest.mark.parametrize(("seconds", "status"), [(-1, 200), (0, 409)])
async def test_approval_expires_after_48_hours(
    client: httpx.AsyncClient, container: Container, clock: FakeClock, seconds: int, status: int
) -> None:
    f = await family(container)
    fake_executor(container)
    approval = await ask(container, f)
    clock.advance(hours=48, seconds=seconds)
    auth = await sign_in(client, f.parent)  # the earlier token would be expired

    items = (await listed(client, auth, f.trainer.id)).json()["items"]
    url = decision(approval, "approve", f.trainer.id)

    assert len(items) == (status == 200)
    assert (await client.post(url, headers=auth | key())).status_code == status


async def test_only_the_parent_may_see_or_decide(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    fake = fake_executor(container)
    approval = await ask(container, f)
    coach = await create_coach(container, f.trainer.id)

    for account in (f.child, f.trainer, coach):
        auth = await sign_in(client, account)
        got = [
            await listed(client, auth, f.trainer.id),
            await client.post(decision(approval, "approve", f.trainer.id), headers=auth | key()),
            await client.post(decision(approval, "deny", f.trainer.id), json={}, headers=auth),
        ]
        assert [r.status_code for r in got] == [403, 403, 403]

    assert fake.done == []


async def test_another_family_and_another_trainer_find_nothing(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    fake = fake_executor(container)
    approval = await ask(container, f)
    other = await create_user(container, Role.PLAYER, verified=True)
    await link(container, f.trainer.id, await create_player_profile(container, other.id))
    second = await create_trainer(container)
    await link(container, second.id, f.child_profile_id)
    stranger = await create_trainer(container)
    theirs, auth = await sign_in(client, other), await sign_in(client, f.parent)

    refused = [
        await client.post(decision(approval, "approve", f.trainer.id), headers=theirs | key()),
        await client.post(decision(approval, "deny", f.trainer.id), json={}, headers=theirs),
        await client.post(decision(approval, "approve", second.id), headers=auth | key()),
        await client.post(decision(approval, "deny", second.id), json={}, headers=auth),
        await client.post(decision(approval, "approve", stranger.id), headers=auth | key()),
        await listed(client, auth, stranger.id),
    ]

    assert [r.status_code for r in refused] == [404] * len(refused)
    assert (await listed(client, theirs, f.trainer.id)).json()["items"] == []
    assert fake.done == []


@pytest.mark.parametrize("removed", ["child", "link"])
async def test_a_removed_child_or_link_hides_the_request(
    client: httpx.AsyncClient, container: Container, clock: FakeClock, removed: str
) -> None:
    f = await family(container)
    fake_executor(container)
    approval = await ask(container, f)
    async with container.db.transaction() as session:
        if removed == "child":
            await session.execute(
                update(PlayerProfile)
                .where(PlayerProfile.id == f.child_profile_id)
                .values(deleted_at=clock.now())
            )
        else:
            await session.execute(
                update(TrainerPlayerLink)
                .where(TrainerPlayerLink.player_profile_id == f.child_profile_id)
                .values(status=LinkStatus.INACTIVE)
            )
    auth = await sign_in(client, f.parent)

    assert (await listed(client, auth, f.trainer.id)).json()["items"] == []
    url = decision(approval, "approve", f.trainer.id)
    assert (await client.post(url, headers=auth | key())).status_code == 404


async def test_an_unverified_parent_may_deny_but_not_approve(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    fake_executor(container)
    approval = await ask(container, f)
    async with container.db.transaction() as session:
        await session.execute(
            update(User).where(User.id == f.parent.id).values(is_email_verified=False)
        )
    auth = await sign_in(client, f.parent)

    refused = await client.post(decision(approval, "approve", f.trainer.id), headers=auth | key())
    denied = await client.post(decision(approval, "deny", f.trainer.id), json={}, headers=auth)

    assert refused.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
    assert (refused.status_code, denied.status_code) == (403, 200)


async def test_idempotency_key_is_required_and_bound_to_one_approval(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    fake_executor(container)
    first, second = await ask(container, f), await ask(container, f)
    auth, shared = await sign_in(client, f.parent), key()

    missing = await client.post(decision(first, "approve", f.trainer.id), headers=auth)
    await client.post(decision(first, "approve", f.trainer.id), headers=auth | shared)
    reused = await client.post(decision(second, "approve", f.trainer.id), headers=auth | shared)

    assert missing.status_code == 422
    assert reused.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


async def test_a_refused_purchase_stays_pending_and_the_key_stays_usable(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    fake = fake_executor(container)
    fake.failure = ConflictError("SOLD_OUT", "Sold out")
    approval = await ask(container, f)
    auth, shared = await sign_in(client, f.parent), key()
    url = decision(approval, "approve", f.trainer.id)

    refused = await client.post(url, headers=auth | shared)
    still = (await listed(client, auth, f.trainer.id)).json()["items"]
    fake.failure = None
    done = await client.post(url, headers=auth | shared)

    assert refused.status_code == 409 and refused.json()["error"]["code"] == "SOLD_OUT"
    assert [i["status"] for i in still] == ["pending"]
    assert done.status_code == 200


async def test_approve_without_an_executor_is_unavailable(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    approval = await ask(container, f)
    auth = await sign_in(client, f.parent)

    got = await client.post(decision(approval, "approve", f.trainer.id), headers=auth | key())

    assert got.status_code == 503
    assert len((await listed(client, auth, f.trainer.id)).json()["items"]) == 1


async def test_a_denied_request_cannot_be_approved(
    client: httpx.AsyncClient, container: Container
) -> None:
    f = await family(container)
    fake = fake_executor(container)
    approval = await ask(container, f)
    auth = await sign_in(client, f.parent)
    note = "Ask me next week"

    denied = await client.post(
        decision(approval, "deny", f.trainer.id), json={"parent_note": note}, headers=auth
    )
    later = await client.post(decision(approval, "approve", f.trainer.id), headers=auth | key())

    assert (denied.json()["status"], denied.json()["parent_note"]) == ("denied", note)
    assert later.json()["error"]["code"] == "APPROVAL_NOT_PENDING"
    assert fake.done == []


async def test_asking_again_returns_the_open_request_until_it_expires(
    container: Container, clock: FakeClock
) -> None:
    f = await family(container)
    subject = new_id()

    first = await ask(container, f, subject)
    again = await ask(container, f, subject)
    clock.advance(hours=48)
    fresh = await ask(container, f, subject)

    assert again == first
    assert fresh != first


async def test_token_toggle_off_needs_no_approval_for_tokens_only(container: Container) -> None:
    f = await family(container)
    async with container.db.transaction() as session:
        await session.execute(
            update(PlayerProfile)
            .where(PlayerProfile.id == f.child_profile_id)
            .values(token_spend_requires_approval=False)
        )

    tokens = await container.approvals.request(
        f.child.id, f.trainer.id, ApprovalSubject.EVENT_RSVP, new_id(), token_amount=3
    )
    async with container.db.transaction() as session:
        rows = await session.scalar(select(func.count()).select_from(PurchaseApproval))
    money = await ask(container, f, amount_cents=500)

    assert tokens is None and rows == 0
    assert money


async def test_request_needs_an_active_link_to_the_trainer(container: Container) -> None:
    f = await family(container)
    stranger = await create_trainer(container)

    with pytest.raises(NotFoundError):
        await container.approvals.request(
            f.child.id, stranger.id, ApprovalSubject.EVENT_RSVP, new_id(), amount_cents=500
        )


async def test_the_list_pages_by_cursor(client: httpx.AsyncClient, container: Container) -> None:
    f = await family(container)
    made = [str(await ask(container, f)) for _ in range(2)]
    auth = await sign_in(client, f.parent)
    url = f"{APPROVALS}?trainer_id={f.trainer.id}&limit=1"

    first = (await client.get(url, headers=auth)).json()
    second = (await client.get(f"{url}&cursor={first['next_cursor']}", headers=auth)).json()

    assert [i["id"] for i in first["items"] + second["items"]] == made
    assert second["has_more"] is False


async def set_token_toggle(container: Container, profile_id: UUID, *, required: bool) -> None:
    async with container.db.transaction() as session:
        profile = await session.get_one(PlayerProfile, profile_id)
        profile.token_spend_requires_approval = required


async def status_of(container: Container, approval_id: UUID) -> ApprovalStatus:
    async with container.db.transaction() as session:
        return (await session.get_one(PurchaseApproval, approval_id)).status


async def test_turning_the_toggle_off_closes_the_open_request(container: Container) -> None:
    f = await family(container)
    fake = fake_executor(container)
    subject = new_id()
    pending = await ask(container, f, subject, token_amount=3)
    await set_token_toggle(container, f.child_profile_id, required=False)

    again = await container.approvals.request(
        f.child.id, f.trainer.id, ApprovalSubject.EVENT_RSVP, subject, token_amount=3
    )

    assert again is None
    assert await status_of(container, pending) is ApprovalStatus.EXPIRED
    with pytest.raises(ConflictError):
        await container.approvals.approve(f.parent.id, f.trainer.id, pending)
    assert fake.done == []


@pytest.mark.parametrize("new_amount", [{"amount_cents": 900}, {"token_amount": 3}])
async def test_asking_at_another_price_replaces_the_request(
    container: Container, new_amount: dict[str, int]
) -> None:
    f = await family(container)
    fake = fake_executor(container)
    subject = new_id()
    old = await ask(container, f, subject, amount_cents=500)

    new = await ask(container, f, subject, **new_amount)

    assert new != old
    assert await status_of(container, old) is ApprovalStatus.EXPIRED
    await container.approvals.approve(f.parent.id, f.trainer.id, new)
    [purchase] = fake.done
    assert (purchase.amount_cents, purchase.token_amount) == (
        new_amount.get("amount_cents"),
        new_amount.get("token_amount"),
    )


class GatedExecutor(FakeExecutor):
    """Waits inside the approval transaction until released."""

    def __init__(self) -> None:
        super().__init__()
        self.entered, self.release = asyncio.Event(), asyncio.Event()

    async def execute(self, purchase: Purchase) -> None:
        self.entered.set()
        await self.release.wait()
        await super().execute(purchase)


@pytest.mark.parametrize("rival", ["deny", "expire"])
async def test_an_approval_in_progress_beats_a_later_deny_or_expiry(
    container: Container, clock: FakeClock, rival: str
) -> None:
    f = await family(container)
    gate = GatedExecutor()
    container.approvals.executors[ApprovalSubject.EVENT_RSVP] = gate
    approval = await ask(container, f)
    approving = asyncio.create_task(
        container.approvals.approve(f.parent.id, f.trainer.id, approval)
    )
    await asyncio.wait_for(gate.entered.wait(), 5)

    other: asyncio.Task[object]
    if rival == "expire":
        clock.advance(hours=48)
        other = asyncio.create_task(container.approvals.expire())
    else:
        other = asyncio.create_task(
            container.approvals.deny(f.parent.id, f.trainer.id, approval, None)
        )
    await asyncio.sleep(0.2)
    blocked = not other.done()
    gate.release.set()
    approved, outcome = await asyncio.gather(approving, other, return_exceptions=True)

    assert blocked
    assert not isinstance(approved, BaseException)
    assert isinstance(outcome, ConflictError) if rival == "deny" else outcome is None
    assert await status_of(container, approval) is ApprovalStatus.APPROVED
    assert len(gate.done) == 1


@pytest.mark.parametrize("first", ["approve", "deny"])
async def test_approve_and_deny_at_once_have_one_outcome(container: Container, first: str) -> None:
    f = await family(container)
    fake = fake_executor(container)
    approval = await ask(container, f)
    calls = [
        container.approvals.approve(f.parent.id, f.trainer.id, approval),
        container.approvals.deny(f.parent.id, f.trainer.id, approval, None),
    ]
    if first == "deny":
        calls.reverse()

    got = await asyncio.gather(*calls, return_exceptions=True)

    [won] = [r for r in got if isinstance(r, ApprovalView)]
    [lost] = [r for r in got if not isinstance(r, ApprovalView)]
    assert isinstance(lost, ConflictError)
    assert await status_of(container, approval) is won.status
    assert len(fake.done) == (won.status is ApprovalStatus.APPROVED)
