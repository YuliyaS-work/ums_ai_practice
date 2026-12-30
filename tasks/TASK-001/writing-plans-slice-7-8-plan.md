# Slices 7 and 8: Child Login, Parent Approvals, Availability

**Task:** TASK-001

> **For Claude:** Implement with the `coder` skill in the existing worktree `.worktrees/task-001-phase0-identity`, branch `feature/task-001-child-login-availability`. One commit per task. Do not push.

**Goal:** A parent gives a child a login and decides the child's purchases; players and coaches keep weekly availability that their trainer can read (FR-105, FR-106, FR-109, FR-110).

**Architecture:** New `ChildLoginService`, `ApprovalService` and `AvailabilityService` on the existing layering and typed scopes. Purchases belong to later epics: they will call `ApprovalService.request` and register an `ApprovalExecutor`. The database refuses overlapping windows.

**Tech Stack:** Existing only. No new dependency. Migration `0006`.

**Sources:** [requirements](requirements-analyst-requirements.md), [API spec](../../specs/api-designer-spec.md) (schemas, errors), [architecture](../../specs/architect-architecture.md), [Epic-01](../../Task/Epics/Epic-01_User_Management_Authentication_SPEC.md) US-01.05, 01.06, 01.09, 01.10, [finding m1](code-reviewer-slice-5-6-findings.md).

---

## Open product decisions

Each has a default that the plan builds.

| # | Question | Default |
|:---:|:---|:---|
| P1 | What ends when a parent resets or disables a child login (A3)? | **Reset or rename:** all refresh tokens; an issued access token lives up to 15 minutes. **Disable:** also the access token, at the next request, because the user becomes `inactive`. Pending approvals and availability stay. No email |
| P2 | Which fields may a child edit (A6)? | Nothing new: `PATCH /me` is slice 9, where the default stays `school`, `timezone`, no avatar. Now a child edits only own availability and own password |
| P3 | May a child edit own availability? | Yes (US-01.06). The parent may too; the last write wins |
| P4 | May trainers set availability (G-09)? | No: `403`. They only read. No super admin endpoint either |
| P5 | How are approvals tested while nothing can be bought (G-16)? | `ApprovalExecutor` port, empty registry, a test fake. Tests create rows through `ApprovalService.request`. **Epic-02 and 05 must call it and register executors.** `checkout_url` stays `null`: the executor runs inside the transaction, so it cannot call Stripe |
| P6 | Child asks again while the same purchase is pending | The pending approval is returned, so one purchase cannot be approved twice |
| P7 | A pending approval of a removed child, or of a removed trainer link | Hidden and `404`; it expires on schedule |
| P8 | Who gets `notify_child_decision`? A child has no email | The parent (architecture: a child's email goes to the parent) |
| P9 | Whose timezone does a player's availability use? | The owner's (the parent's for a dependent). Coach: own. It is `UTC` until slice 9 |
| P10 | Does a coach's availability follow the coach to another trainer? | No: it belongs to `coach_profiles.id`. Returning to the same trainer restores it |
| P11 | What is a conflict? | An event not fully inside available windows of its day, or touching an unavailable one. No windows, or an event crossing midnight, is a conflict |
| P12 | How does a trainer learn a coach's `coach_profiles.id`? | Not in these slices: `GET /trainer/coaches` is not built yet. The read route is built now |

Already decided: a child signs in with a username set by the parent; the trainer is chosen per request (`?trainer_id=`, approvals only); coaches lose access while their trainer is inactive; no email on a password change.

## Before you start

- `docker compose up -d --wait`, `uv sync`. Only PostgreSQL **5433** and Redis **6380**, never 6379. `env | grep UMS_` must show nothing that overrides `tests/conftest.py`.
- `uv run pytest` passes before Task 1. Run every command in the foreground.
- **No password, token, or username literal in tests.** Use `new_password()`, `PASSWORD`, `new_username()`, `secrets.token_urlsafe()`. Add to `tests/support.py`:

```python
def new_username() -> str:
    return f"kid_{secrets.token_hex(6)}"
```

- **Checks** before every commit (`PYTHONUTF8=1` is needed for `lint-imports` on Windows), then `/verify` (not for docs or tests only):

```bash
uv run ruff format . && uv run ruff check . && uv run mypy app tests scripts && PYTHONUTF8=1 uv run lint-imports && uv run pytest
```

- Add `-m "Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>"` to each commit.
- `FakeClock` also ends access tokens: sign in **again** after `clock.advance` of 15 minutes or more.
- The code below has **not been run**. Add imports as ruff and mypy require; if a test disagrees with a snippet, fix the snippet, not the assertion.

Each task: write the tests, run them and see them fail, implement, see them pass, run the checks, commit.

---

## Task 1: Coach routes need a verified email (m1)

**Files:** Modify `app/repositories/identity_repo.py`, `app/api/deps.py`, `tests/factories.py`; test `tests/e2e/test_scopes.py`.

An unverified coach gets `403 EMAIL_NOT_VERIFIED` on coach routes. Sign-in, `GET /me`, resend, and verify keep working. The trainer can still read that coach's (empty) availability.

**Test** (give `create_coach` a `verified: bool = True` parameter and pass it to `create_user`):

```python
async def test_unverified_coach_is_refused_the_coach_scope(probe: Probe) -> None:
    _, container = probe
    trainer = await create_trainer(container)
    coach = await create_coach(container, trainer.id, verified=False)
    response = await get(probe, "/probe/coach", coach)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
```

**Implement:** add `is_email_verified: bool` to `Principal`, select `User.is_email_verified` in `get_principal`, then in `deps.py`:

```python
def coach_scope_of(principal: Principal) -> CoachScope:
    """For coach routes, and for routes that coaches share with others."""
    if not principal.is_email_verified:
        raise PermissionDeniedError("EMAIL_NOT_VERIFIED", "Verify your email first")
    # Read from the database, so a deactivated coach loses access before the token expires.
    if principal.trainer_id is None:
        raise NotFoundError()
    return CoachScope(principal.trainer_id, principal.user_id)


async def coach_scope(
    principal: Annotated[Principal, Depends(require(Caller.COACH))],
) -> CoachScope:
    return coach_scope_of(principal)
```

Run: `uv run pytest tests/e2e/test_scopes.py`.
Commit: `fix(identity): require a verified email for coach routes`

---

## Task 2: Schema

**Files:** Modify `app/core/enums.py`, `app/models/identity.py`; create `app/db/alembic/versions/0006_approvals_availability.py`; test `tests/integration/test_slice_7_8_schema.py`.

**Tests**

```python
async def add_window(container: Container, subject: UUID, start: int, end: int, day: int = 0) -> None:
    async with container.db.transaction() as session:
        session.add(AvailabilityWindow(
            subject_type=AvailabilitySubject.PLAYER, subject_id=subject,
            weekday=day, start_time=time(start), end_time=time(end),
        ))


async def test_database_refuses_overlapping_windows(bare_container: Container) -> None:
    subject = new_id()
    await add_window(bare_container, subject, 16, 18)
    await add_window(bare_container, subject, 18, 19)  # touching is not overlapping
    await add_window(bare_container, subject, 16, 18, day=1)
    await add_window(bare_container, new_id(), 16, 18)
    with pytest.raises(IntegrityError) as caught:
        await add_window(bare_container, subject, 17, 20)
    assert violated_constraint(caught.value) == "ex_availability_windows_no_overlap"


async def test_database_refuses_a_backwards_window(bare_container: Container) -> None:
    with pytest.raises(IntegrityError):
        await add_window(bare_container, new_id(), 18, 16)
```

`tests/integration/test_migrations.py` covers downgrade and model drift.

**Implement.** `app/core/enums.py`:

```python
class AvailabilitySubject(StrEnum):
    PLAYER = "player"  # subject_id is player_profiles.id
    COACH = "coach"    # subject_id is coach_profiles.id


class ApprovalSubject(StrEnum):
    EVENT_RSVP = "event_rsvp"
    CONTENT = "content"
    TOKEN_PURCHASE = "token_purchase"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
```

`app/models/identity.py`:

```python
class AvailabilityWindow(Base):
    """Migration 0006 adds the exclusion constraint that refuses overlaps."""

    __tablename__ = "availability_windows"
    __table_args__ = (
        CheckConstraint("start_time < end_time", name="ordered"),
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday"),
        Index("ix_availability_subject", "subject_type", "subject_id", "weekday"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    subject_type: Mapped[AvailabilitySubject] = mapped_column(
        pg_enum(AvailabilitySubject, "availability_subject")
    )
    subject_id: Mapped[UUID]
    weekday: Mapped[int] = mapped_column(SmallInteger)  # 0 = Monday
    start_time: Mapped[time] = mapped_column(Time)
    end_time: Mapped[time] = mapped_column(Time)
    is_available: Mapped[bool] = mapped_column(default=True, server_default=text("true"))


class PurchaseApproval(Base):
    __tablename__ = "purchase_approvals"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(amount_cents, token_amount) = 1 "
            "AND coalesce(amount_cents, token_amount) > 0",
            name="one_amount",
        ),
        Index("ix_purchase_approvals_pending", "status", "expires_at"),
        Index(
            "uq_purchase_approvals_open", "player_profile_id", "subject_type", "subject_id",
            unique=True, postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    player_profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("player_profiles.id", ondelete="RESTRICT")
    )
    parent_user_id: Mapped[UUID] = mapped_column(user_fk(), index=True)
    trainer_id: Mapped[UUID] = mapped_column(trainer_fk())
    subject_type: Mapped[ApprovalSubject] = mapped_column(
        pg_enum(ApprovalSubject, "approval_subject")
    )
    subject_id: Mapped[UUID]
    amount_cents: Mapped[int | None]
    token_amount: Mapped[int | None]
    status: Mapped[ApprovalStatus] = mapped_column(
        pg_enum(ApprovalStatus, "approval_status"),
        default=ApprovalStatus.PENDING, server_default="pending",
    )
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # from Clock
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    parent_note: Mapped[str | None]
```

Migration `0006` (`down_revision = "0005"`): follow `0005_share_links.py` for the enum, `fk`, and `op.f("ck_...")` helpers, with exactly the columns, constraints, and index names above. No `updated_at`. In addition:

```python
# in upgrade(), after create_table("availability_windows", ...)
op.execute("CREATE TYPE timerange AS RANGE (subtype = time)")
op.execute(
    "ALTER TABLE availability_windows ADD CONSTRAINT ex_availability_windows_no_overlap "
    "EXCLUDE USING gist (subject_type WITH =, subject_id WITH =, weekday WITH =, "
    "timerange(start_time, end_time) WITH &&)"
)
# in downgrade(), after dropping the table
op.execute("DROP TYPE timerange")
```

`btree_gist` exists since `0001`. Run: `uv run pytest tests/integration/test_slice_7_8_schema.py tests/integration/test_migrations.py`.
Commit: `feat(identity): approval and availability tables`

---

## Task 3: Child login

**Files:** Create `app/services/child_login_service.py`, `tests/e2e/test_child_login.py`; modify `app/services/dependent_service.py`, `app/repositories/player_repo.py`, `app/bootstrap.py`, `app/api/v1/identity/{schemas,parent_routes}.py`, `tests/unit/test_route_access.py`.

`PUT /me/players/{id}/login` creates, renames, resets, or reactivates. `DELETE` deactivates and keeps `login_user_id`; repeating it, or deleting a login never made, is `204`. Sign-in by username, `403 CHILD_CANNOT_REDEEM` with the parent email, and child contexts already work.

**Tests** (reuse `parent`, `kid`, `PLAYERS` from `test_dependents.py`)

```python
async def test_child_signs_in_and_reset_and_disable_end_sessions(
    client: httpx.AsyncClient, container: Container
) -> None:
    _, _, auth = await parent(client, container)
    url = f"{PLAYERS}/{(await client.post(PLAYERS, json=kid(), headers=auth)).json()['id']}"
    name, first, second = new_username(), new_password(), new_password()

    async def sign(password: str) -> httpx.Response:
        return await client.post(
            "/api/v1/auth/login", json={"identifier": name, "password": password}
        )

    made = await client.put(f"{url}/login", json={"username": name, "password": first}, headers=auth)
    assert made.json() == {"username": name, "is_active": True}
    old = (await sign(first)).json()
    assert old["user"]["is_child"] is True

    await client.put(f"{url}/login", json={"username": name, "password": second}, headers=auth)
    refreshed = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": old["tokens"]["refresh_token"]}
    )
    assert refreshed.status_code == 401 and (await sign(first)).status_code == 401

    child = {"Authorization": f"Bearer {(await sign(second)).json()['tokens']['access_token']}"}
    assert (await client.get(PLAYERS, headers=child)).status_code == 403
    for _ in range(2):
        assert (await client.delete(f"{url}/login", headers=auth)).status_code == 204
    assert (await client.get("/api/v1/me", headers=child)).status_code == 401
    assert (await sign(second)).status_code == 401
    assert (await client.get(url, headers=auth)).json()["login"]["is_active"] is False
```

Also: `PUT` after `DELETE` reactivates the same user; another parent's `PUT` and `DELETE` are `404` and the child still signs in; a username taken by another family, in another letter case, is `409 USERNAME_TAKEN` on create and on rename, and the old login still works; `secrets.token_hex(2)` as password is `422 WEAK_PASSWORD`; a username with `@` is `422`; audit rows hold neither username nor password.

In `test_route_access.py`:

```python
def test_parent_routes_are_closed_to_children() -> None:
    for route in routes():
        if str(route.path).startswith(("/api/v1/me/players", "/api/v1/me/approvals")):
            assert rules(route)[0].callers == {Caller.PLAYER}, route.path
```

**Implement**

```python
@dataclass(frozen=True)
class LoginView:
    username: str = field(repr=False)
    is_active: bool


class ChildLoginService:
    def __init__(self, db: Database, passwords: Passwords, audit: AuditService, clock: Clock) -> None:
        self._db, self._passwords, self._audit, self._clock = db, passwords, audit, clock

    async def set_login(
        self, parent_id: UUID, profile_id: UUID, username: str, password: str
    ) -> LoginView:
        async with self._db.transaction() as session:
            child = await self._owned(session, parent_id, profile_id)
            parent = await IdentityRepository(session).get_profile(parent_id)
        assert parent  # noqa: S101
        # Outside the transaction: hashing must not hold a database connection.
        await self._passwords.validate_new(
            password, [username, child.display_name, parent.first_name, parent.last_name]
        )
        password_hash = await self._passwords.hash(password)
        try:
            async with self._db.transaction() as session:
                repo = IdentityRepository(session)
                await repo.lock_user(parent_id)  # same order as DependentService.remove
                child = await self._owned(session, parent_id, profile_id)
                if child.login_user_id is None:
                    user = User(
                        id=new_id(), username=username, password_hash=password_hash,
                        role=Role.PLAYER, status=UserStatus.ACTIVE,
                    )
                    repo.add(user)
                    await repo.flush()
                    first, _, last = child.display_name.partition(" ")
                    repo.add(Profile(
                        user_id=user.id, first_name=first,
                        last_name=last or parent.last_name, timezone=parent.timezone,
                    ))
                    # Same commit as the user: it is never an unrestricted player.
                    child.login_user_id = user.id
                    action = AuditAction.USER_CREATED
                else:
                    user = await repo.lock_user(child.login_user_id)
                    assert user  # noqa: S101
                    user.username, user.status = username, UserStatus.ACTIVE
                    await repo.flush()
                    await replace_password(repo, user, password_hash, self._clock.now())
                    action = AuditAction.USER_UPDATED
                await self._audit.record(
                    action=action, actor_user_id=parent_id,
                    subject_type="user", subject_id=user.id, details={"via": "parent"},
                )
        except IntegrityError as err:
            if violated_constraint(err) == "uq_users_username":
                raise ConflictError("USERNAME_TAKEN", "Username is already in use") from err
            raise
        return LoginView(username, True)

    async def disable(self, parent_id: UUID, profile_id: UUID) -> None:
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            await repo.lock_user(parent_id)
            child = await self._owned(session, parent_id, profile_id)
            if child.login_user_id is None:
                return
            user = await repo.lock_user(child.login_user_id)
            if user is None or user.status is not UserStatus.ACTIVE:
                return
            user.status = UserStatus.INACTIVE
            await repo.flush()
            await repo.revoke_user_sessions(user.id, self._clock.now())
            await self._audit.record(
                action=AuditAction.USER_DEACTIVATED, actor_user_id=parent_id,
                subject_type="user", subject_id=user.id, details={"via": "parent"},
            )

    async def _owned(self, session: AsyncSession, parent_id: UUID, profile_id: UUID) -> PlayerProfile:
        profile = await PlayerRepository(session).dependent(parent_id, profile_id)
        if profile is None:
            raise NotFoundError()
        return profile
```

- `player_repo.py`: `logins_of(profile_ids) -> dict[UUID, User]`, joining `User.id == PlayerProfile.login_user_id`.
- `dependent_service.py`: `DependentView.login: LoginView | None`, filled by `views()` with `LoginView(user.username, user.status is UserStatus.ACTIVE)`.
- `schemas.py`: `Username = Annotated[str, Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")]`; `ChildLoginRequest(username: Username, password: SuppliedPassword)`. `ChildLoginOut` exists.
- `parent_routes.py`: `PUT /{profile_id}/login` (`200`, errors 401 403 404 409 422 429) and `DELETE /{profile_id}/login` (`204`), both `ParentScopeDep`, calling `container.child_logins` (add to `Container`).

Commit: `feat(identity): parent-managed child logins`

---

## Task 4: Approvals

**Files:** Create `app/services/ports/approvals.py`, `app/repositories/approval_repo.py`, `app/services/approval_service.py`, `app/api/v1/identity/approval_routes.py`, `tests/e2e/test_approvals.py`; modify `app/api/deps.py`, `app/bootstrap.py`, `app/main.py`, `schemas.py`, `tests/fakes.py`, `tests/factories.py`.

**Port**

```python
@dataclass(frozen=True)
class Purchase:
    approval_id: UUID
    trainer_id: UUID
    player_profile_id: UUID
    parent_user_id: UUID
    subject_type: ApprovalSubject
    subject_id: UUID
    amount_cents: int | None
    token_amount: int | None


class ApprovalExecutor(Protocol):
    """Events, content and tokens implement this. None is registered yet."""

    async def execute(self, purchase: Purchase) -> None:
        """Runs inside the approval transaction: database work only. Raise an AppError to
        refuse; the approval then stays pending."""
        ...
```

**Test helpers.** `tests/fakes.py`:

```python
class FakeExecutor:
    def __init__(self) -> None:
        self.done: list[Purchase] = []
        self.failure: AppError | None = None

    async def execute(self, purchase: Purchase) -> None:
        if self.failure:
            raise self.failure
        await asyncio.sleep(0.05)  # holds the transaction open, so parallel approvals overlap
        self.done.append(purchase)
```

`tests/factories.py`: `family(container) -> Family(parent, child, child_profile_id, trainer)`: a verified parent with an own profile, a child user (`new_username()`) on a dependent profile, and one trainer linked to both profiles.

**Tests** (`ask` = `container.approvals.request(f.child.id, f.trainer.id, ApprovalSubject.EVENT_RSVP, new_id(), amount_cents=500)`; `key()` = `{"Idempotency-Key": secrets.token_urlsafe(16)}`)

```python
@pytest.mark.parametrize("same_key", [False, True])
async def test_ten_parallel_approvals_have_one_effect(
    client: httpx.AsyncClient, container: Container, same_key: bool
) -> None:
    f = await family(container)
    fake = container.approvals.executors[ApprovalSubject.EVENT_RSVP] = FakeExecutor()
    approval = await ask(container, f)
    auth, shared = await sign_in(client, f.parent), key()
    url = f"/api/v1/me/approvals/{approval}/approve?trainer_id={f.trainer.id}"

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
    container.approvals.executors[ApprovalSubject.EVENT_RSVP] = FakeExecutor()
    approval = await ask(container, f)
    clock.advance(hours=48, seconds=seconds)
    auth = await sign_in(client, f.parent)  # the earlier token would be expired
    listed = await client.get(f"/api/v1/me/approvals?trainer_id={f.trainer.id}", headers=auth)
    assert len(listed.json()["items"]) == (status == 200)
    url = f"/api/v1/me/approvals/{approval}/approve?trainer_id={f.trainer.id}"
    assert (await client.post(url, headers=auth | key())).status_code == status
```

Also:

| Case | Expected |
|:---|:---|
| Child token on list, approve, deny | `403` |
| Another verified parent linked to the same trainer: approve, deny; their list | `404`; empty |
| Right parent, another of their trainers as `trainer_id`; a trainer they are not linked to | `404` |
| Trainer and coach tokens | `403` |
| Child removed, or child's link removed | list empty, approve `404` |
| Parent unverified | approve `403 EMAIL_NOT_VERIFIED`, deny `200` |
| No `Idempotency-Key` | `422` |
| Same key on a second approval | `409 IDEMPOTENCY_KEY_REUSED` |
| `fake.failure = ConflictError("SOLD_OUT", "Sold out")` | `409 SOLD_OUT`; still pending; the same key works after clearing it |
| Deny with note, then approve | `denied`, note returned, `409` |
| `request` twice for one subject | same id; after 48 h a new id |
| `request` with `token_amount`, per-child toggle off | `None`, no row; `amount_cents` still creates one |
| `request` with a trainer not linked to the child | `NotFoundError` |

**Scope** (`deps.py`), reusing the existing query for active links of the family:

```python
@dataclass(frozen=True)
class ParentTrainerScope:
    user_id: UUID
    trainer_id: UUID


async def parent_trainer_scope(
    container: ContainerDep,
    principal: Annotated[Principal, Depends(require(Caller.PLAYER))],
    trainer_id: Annotated[UUID, Query()],
) -> ParentTrainerScope:
    async with container.db.transaction() as session:
        if not await PlayerRepository(session).parent_links(principal.user_id, trainer_id):
            raise NotFoundError()
    return ParentTrainerScope(principal.user_id, trainer_id)
```

**Repository.** Every parent read goes through one filter:

```python
def _visible(self, parent_id: UUID, trainer_id: UUID) -> Select[tuple[PurchaseApproval]]:
    return (
        select(PurchaseApproval)
        .join(PlayerProfile, PlayerProfile.id == PurchaseApproval.player_profile_id)
        .join(
            TrainerPlayerLink,
            (TrainerPlayerLink.player_profile_id == PlayerProfile.id)
            & (TrainerPlayerLink.trainer_id == PurchaseApproval.trainer_id),
        )
        .where(
            PurchaseApproval.parent_user_id == parent_id,
            PurchaseApproval.trainer_id == trainer_id,
            PlayerProfile.deleted_at.is_(None),
            TrainerPlayerLink.status == LinkStatus.ACTIVE,
        )
    )
```

Methods: `page(parent_id, trainer_id, now, after, limit)` (also `status = pending`, `expires_at > now`, ordered by id, `limit + 1`), `lock(parent_id, trainer_id, approval_id)` (`with_for_update(of=PurchaseApproval)`, `populate_existing`), `pending_for(profile_id, subject_type, subject_id)`, `add`.

**Service.** `ApprovalService(db, clock)` with `self.executors: dict[ApprovalSubject, ApprovalExecutor] = {}` and `LIFETIME = timedelta(hours=48)`. `ApprovalView` has the fields of `ApprovalResponse` (`currency` is `"usd"` when `amount_cents` is set; `parent_note` with `repr=False`).

```python
async def request(
    self, child_user_id: UUID, trainer_id: UUID, subject_type: ApprovalSubject,
    subject_id: UUID, *, amount_cents: int | None = None, token_amount: int | None = None,
) -> UUID | None:
    """Called by the purchasing domain for a child. None: no approval needed, go ahead."""
    async with self._db.transaction() as session:
        players, repo = PlayerRepository(session), ApprovalRepository(session)
        child = await players.parent_of_login(child_user_id)
        if child is None or child.deleted_at is not None:
            raise NotFoundError()
        await IdentityRepository(session).lock_user(child.owner_user_id)
        link = await players.link_of(trainer_id, child.id)
        if link is None or link.status is not LinkStatus.ACTIVE:
            raise NotFoundError()
        if token_amount is not None and not child.token_spend_requires_approval:
            return None
        now = self._clock.now()
        open_one = await repo.pending_for(child.id, subject_type, subject_id)
        if open_one is not None:
            if open_one.expires_at > now:
                return open_one.id
            open_one.status = ApprovalStatus.EXPIRED
            await session.flush()
        row = PurchaseApproval(
            id=new_id(), player_profile_id=child.id, parent_user_id=child.owner_user_id,
            trainer_id=trainer_id, subject_type=subject_type, subject_id=subject_id,
            amount_cents=amount_cents, token_amount=token_amount,
            requested_at=now, expires_at=now + LIFETIME,
        )
        repo.add(row)
        await add_job(
            session, QueueName.DEFAULT, "notify_parent_approval_request",
            {"approval_id": str(row.id)}, dedup_key=f"{row.id}:requested",
        )
        return row.id


async def approve(self, parent_id: UUID, trainer_id: UUID, approval_id: UUID) -> ApprovalView:
    """The effect and the new status commit together."""
    async with self._db.transaction() as session:
        identity = IdentityRepository(session)
        parent = await identity.lock_user(parent_id)  # identity rows first
        row = await ApprovalRepository(session).lock(parent_id, trainer_id, approval_id)
        if row is None:
            raise NotFoundError()
        if parent is None or not parent.is_email_verified:
            raise PermissionDeniedError("EMAIL_NOT_VERIFIED", "Verify your email first")
        self._require_open(row)
        executor = self.executors.get(row.subject_type)
        if executor is None:  # unreachable until a purchasing domain exists
            raise ServiceUnavailableError()
        await executor.execute(purchase_of(row))
        return await self._resolve(session, row, ApprovalStatus.APPROVED)


def _require_open(self, row: PurchaseApproval) -> None:
    if row.status is not ApprovalStatus.PENDING or row.expires_at <= self._clock.now():
        raise ConflictError("APPROVAL_NOT_PENDING", "This request is no longer pending")


async def _resolve(
    self, session: AsyncSession, row: PurchaseApproval, status: ApprovalStatus
) -> ApprovalView:
    row.status, row.responded_at = status, self._clock.now()
    await add_job(
        session, QueueName.DEFAULT, "notify_child_decision",
        {"approval_id": str(row.id)}, dedup_key=f"{row.id}:{status.value}",
    )
    return view_of(row)
```

`purchase_of` and `view_of` copy the fields. `deny(parent_id, trainer_id, approval_id, note)` is `approve` without the verified and executor steps: lock, `404`, `_require_open`, set `parent_note`, `_resolve(..., DENIED)`. `list_pending` follows `DependentService.list_dependents` (`decode_cursor`, `paginate`).

**Routes** (`router = APIRouter(prefix="/me/approvals", tags=["approvals"])`, include in `api_router`). `GET ""` returns `Page[ApprovalResponse]`; `POST "/{approval_id}/deny"` takes `DenyRequest(parent_note: str | None, max 500)`.

```python
@router.post("/{approval_id}/approve", response_model=ApprovalResponse,
             responses=error_responses(401, 402, 403, 404, 409, 422, 429, 502, 503))
async def approve(
    approval_id: UUID,
    container: ContainerDep,
    scope: ParentTrainerScopeDep,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=200)],
) -> ApprovalResponse:
    async def operation() -> StoredResponse:
        view = await container.approvals.approve(scope.user_id, scope.trainer_id, approval_id)
        return StoredResponse(200, ApprovalResponse.model_validate(view).model_dump(mode="json"))

    stored = await container.idempotency.run(
        key=idempotency_key,
        principal_id=scope.user_id,
        endpoint="approve_approval",
        request={"approval_id": approval_id, "trainer_id": scope.trainer_id},
        operation=operation,
    )
    return ApprovalResponse.model_validate(stored.body)
```

`ApprovalResponse` follows the API spec, with `checkout_url: str | None = None`.

Commit: `feat(identity): parent approvals behind an executor port`

---

## Task 5: Expiry job and approval emails

**Files:** Modify `app/services/{approval_service,notification_mail}.py`, `app/repositories/approval_repo.py`, `app/jobs/{emails,maintenance}.py`, `app/worker.py`; test `tests/integration/test_approval_jobs.py`.

**Tests:** after `ask`, `run_email_jobs` sends one email to the parent. After `deny`, one more to the parent, without the note. At 48 h minus 1 s `container.approvals.expire()` leaves the row `pending`; at 48 h it is `expired` with `responded_at` null; an approved row stays `approved`. A request job run after the approval was resolved sends nothing.

**Implement**

```python
async def expire(self) -> None:
    async with self._db.transaction() as session:
        await session.execute(
            update(PurchaseApproval)  # in ApprovalRepository; a row being approved is rechecked
            .where(PurchaseApproval.status == ApprovalStatus.PENDING,
                   PurchaseApproval.expires_at <= self._clock.now())
            .values(status=ApprovalStatus.EXPIRED)
        )
```

- `NotificationMail.approval_requested(approval_id)` and `.approval_decided(approval_id)`, shaped like `share_link_blocked`: load the approval, profile, and parent; return unless the parent is active with an email, and unless the status is `pending` (requested) or `approved`/`denied` (decided). Subjects: "Your child asks you to approve a purchase", "Purchase request approved" / "denied". Body: the child's display name and the amount. No note, no link token.
- `emails.py`: `notify_parent_approval_request`, `notify_child_decision` (payload `approval_id`). `maintenance.py`: `expire_purchase_approvals`.
- `worker.py`, `DefaultWorker`: register both emails; add `cron(maintenance.expire_purchase_approvals, minute=set(range(0, 60, 5)))`.

Commit: `feat(identity): approval expiry and notification emails`

---

## Task 6: Availability

**Files:** Create `app/services/availability_service.py`, `app/repositories/availability_repo.py`, `app/api/v1/identity/availability_routes.py`, `tests/unit/test_check_conflict.py`, `tests/e2e/test_availability.py`; modify `deps.py`, `schemas.py`, `bootstrap.py`, `main.py`.

| Route | Caller | Subject |
|:---|:---|:---|
| `GET`, `PUT /me/availability` | adult, child, coach | own profile; coach association |
| `GET`, `PUT /me/players/{profile_id}/availability` | parent | own dependent |
| `GET /trainer/players/{profile_id}/availability` | trainer | player with an active link |
| `GET /trainer/coaches/{coach_id}/availability` | trainer | own active coach |

**Unit test**

```python
MONDAY = datetime(2027, 1, 4, tzinfo=UTC)


def at(value: str) -> datetime:
    return datetime.combine(MONDAY.date(), time.fromisoformat(value), UTC)


@pytest.mark.parametrize(
    ("start", "end", "conflict"),
    [("15:59", "17:00", True), ("16:00", "17:00", False),
     ("17:00", "18:00", False), ("17:00", "18:01", True), ("18:00", "19:00", True)],
)
def test_boundaries_to_the_minute(start: str, end: str, conflict: bool) -> None:
    windows = [Window(0, time(16), time(18))]
    assert check_conflict(windows, at(start), at(end)) is conflict
```

Also: adjacent `16-17`, `17-18` cover `16:00-18:00`; a gap conflicts; an unavailable window inside an available one conflicts, touching it does not; no windows, another weekday, crossing midnight conflict; a start in `ZoneInfo("Europe/Warsaw")` is compared by its local time and `end` is converted to that zone.

**E2E tests**

- Each of player, child, coach: `PUT` two windows, `GET` returns them; a second `PUT` replaces; `{"windows": []}` clears.
- Overlap in one request is `422 OVERLAPPING_WINDOWS` and the old set stays; `start >= end`, `weekday` 7, a time with an offset are `422`.
- 10 parallel `PUT`s with 10 different non-overlapping bodies: all `200`, and the final `GET` equals exactly one of them.
- Parent writes the child's set and the child reads the same, and the reverse.
- Linked trainer reads a player; own trainer reads a coach.
- `404`: another parent on the child (`GET`, `PUT`); parent on own adult profile under `/me/players`; another trainer on the player and on the coach; inactive link; removed dependent; deactivated coach; coach of an inactive trainer on `/me/availability`.
- `403`: child on `/me/players/...` and `/trainer/...`; trainer on `/me/availability` (P4); coach on `/trainer/...`; unverified coach on `/me/availability`.

**Implement**

```python
@dataclass(frozen=True)
class Window:
    weekday: int  # 0 = Monday
    start_time: time
    end_time: time
    is_available: bool = True


def check_conflict(windows: Sequence[Window], start: datetime, end: datetime) -> bool:
    """For Epic-02. `start` is aware and in the event's timezone."""
    end = end.astimezone(start.tzinfo)
    if end.date() != start.date() or end <= start:
        return True
    day = [w for w in windows if w.weekday == start.weekday()]
    first, last = start.time(), end.time()
    if any(not w.is_available and w.start_time < last and first < w.end_time for w in day):
        return True
    covered = first
    for w in sorted((w for w in day if w.is_available), key=lambda w: w.start_time):
        if w.start_time <= covered < w.end_time:
            covered = w.end_time
    return covered < last


def _require_disjoint(windows: Sequence[Window]) -> None:
    ordered = sorted(windows, key=lambda w: (w.weekday, w.start_time))
    for a, b in pairwise(ordered):
        if a.weekday == b.weekday and b.start_time < a.end_time:
            raise UnprocessableError("OVERLAPPING_WINDOWS", "Windows overlap")
```

`AvailabilityRepository`:

```python
async def replace(self, kind: AvailabilitySubject, subject_id: UUID, windows: Sequence[Window]) -> None:
    # Without the lock two replacements could both insert, and the result would be their union.
    await self._s.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(str(subject_id), 0)))
    )
    await self._s.execute(delete(AvailabilityWindow).where(
        AvailabilityWindow.subject_type == kind, AvailabilityWindow.subject_id == subject_id
    ))
    self._s.add_all(
        AvailabilityWindow(subject_type=kind, subject_id=subject_id, **asdict(w)) for w in windows
    )
    await self._s.flush()
```

and `windows(kind, subject_id) -> list[Window]` ordered by `weekday, start_time`.

The scope or a check decides the subject before the service touches windows:

```python
@dataclass(frozen=True)
class Subject:
    kind: AvailabilitySubject
    id: UUID
    timezone_user_id: UUID  # whose profile timezone applies (P9)
```

`AvailabilityService(db)`, each method in one transaction, returning `AvailabilityView(timezone, windows)`:

| Method | Resolves the subject by | Else |
|:---|:---|:---:|
| `player_subject(profile_id)` | profile not deleted; timezone user is `owner_user_id` | `404` |
| `dependent_subject(parent_id, profile_id)` | `PlayerRepository.dependent` | `404` |
| `coach_subject(trainer_id, user_id)` | `active_coach_profile(user_id)` with that `trainer_id`; timezone user is the coach | `404` |
| `trainer_player(trainer_id, profile_id)` | `link_of` is `ACTIVE`, then `player_subject` | `404` |
| `trainer_coach(trainer_id, coach_id)` | `CoachProfile` by id with that `trainer_id` and `is_active` | `404` |
| `get(subject)`, `replace(subject, windows)` | `replace` calls `_require_disjoint` first | `422` |

`deps.py`, one access rule for the shared route:

```python
@dataclass(frozen=True)
class OwnAvailability:
    coach: CoachScope | None
    player_profile_id: UUID | None


async def own_availability(
    principal: Annotated[Principal, Depends(require(Caller.PLAYER, Caller.CHILD, Caller.COACH))],
) -> OwnAvailability:
    if principal.role is Role.COACH:
        return OwnAvailability(coach_scope_of(principal), None)
    if principal.player_profile_id is None:
        raise NotFoundError()
    return OwnAvailability(None, principal.player_profile_id)
```

The `/me/availability` handlers call `coach_subject` or `player_subject` accordingly. Parent routes use `ParentScopeDep`, trainer routes `TrainerScopeDep`.

`schemas.py`: `AvailabilityWindowModel`, `AvailabilityRequest`, `AvailabilityResponse` from the API spec, plus:

```python
    @model_validator(mode="after")
    def ordered_local_times(self) -> Self:
        if self.start_time.tzinfo or self.end_time.tzinfo:
            raise ValueError("Times are local: no offset")
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be before end_time")
        return self
```

Commit: `feat(identity): weekly availability for players and coaches`

---

## Task 7: Specs

**Files:** `specs/api-designer-spec.md`, `specs/architect-architecture.md`, `specs/MANIFEST.md`. Edit in place; do not restate this plan.

- API spec: coach routes return `403 EMAIL_NOT_VERIFIED`; `login` is no longer "`null` until slice 7"; mark A3 and A6 decided (P1, P2); approve errors include `503` with no executor.
- Architecture: `ApprovalExecutor.execute` is database-only (P5); purchasing domains call `ApprovalService.request`; availability `subject_id` meaning (P10) and `check_conflict` (P11).

Commit: `docs: slice 7 and 8 spec updates`

---

## Done when

- [ ] Checks and `/verify` pass; [DOD](../../.claude/DOD.md) Standard tier.
- [ ] Still unverified by design: approve with a real charge and `checkout_url` (Epics 02, 05). Child login must not be released before the legal consent question is answered (architecture).
