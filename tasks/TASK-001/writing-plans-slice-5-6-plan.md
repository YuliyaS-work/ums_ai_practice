# Slices 5 and 6: ShareLinks, Registration, Dependents, Trainer Links

**Task:** TASK-001

> **For Claude:** Implement with the `coder` skill in the existing worktree `.worktrees/task-001-phase0-identity`, branch `feature/task-001-registration`. One commit per task.

**Goal:** A trainer invites players and coaches with ShareLinks, people register or join through them, and parents manage dependents and their trainers (FR-102, FR-108, FR-103, FR-104, FR-202).

**Architecture:** New `ShareLinkService`, `RegistrationService`, `DependentService` and two repositories on the existing layering. A coach link is serialised by a row lock; a static link is counted by an atomic update made last. Unique constraints decide every other race.

**Tech Stack:** Existing only (FastAPI, SQLAlchemy async, PostgreSQL 16, Redis 7, ARQ, pytest). No new dependency. Migration `0005`.

**Sources:** [requirements](requirements-analyst-requirements.md), [design](brainstorm-design.md), [API spec](../../specs/api-designer-spec.md), [architecture](../../specs/architect-architecture.md), [Epic-01](../../Task/Epics/Epic-01_User_Management_Authentication_SPEC.md) US-01.02-04, 01.08.

---

## Open product decisions

Each has a default that the plan builds.

| # | Question | Default |
|:---:|:---|:---|
| D1 | Minimum age for self-registration (A4) | 18 |
| D2 | Is a verified email needed to redeem a link (G-04)? | Not for the first registration. Yes when signed in: `403 EMAIL_NOT_VERIFIED` |
| D3 | `deleted_at` on player profiles (A2) | Add it. `DELETE` hides the dependent, deactivates links and login. No restore, not GDPR erasure |
| D4 | What does removing a trainer link check while events and RSVPs do not exist? | A `CommitmentChecker` port with no implementation, so removal always succeeds. A test fake proves `409`. **Epic-02 must register a checker** |
| D5 | Send a welcome email? The epic lists it; slice 4 assumed link emails only | Yes |
| D6 | Who sends the coach invitation (A10)? | The trainer shares the code; no email. So an invited coach's address is not treated as verified |
| D7 | Which parent link lets a trainer be added to a child? | An active link on any of the parent's profiles, own or dependent |
| D8 | Coach of an inactive trainer redeems another trainer's link | Refused, `409 COACH_ALREADY_ASSIGNED`. No endpoint here ends a coach association, so the coach cannot move yet |
| D9 | A used coach link opened again by the person who used it | `404`, like any invalid code |
| D10 | `Idempotency-Key` on register or redeem? | No: the spec asks for none, and the guard would store issued tokens. `IdempotencyGuard` is not used; unique constraints prevent duplicates |
| D11 | Registration limit | 60/hour per IP (decided by the user), setting `UMS_REGISTER_LIMIT_PER_IP` |

Already decided by the user: a coach with a player account needs a second account with another email; the trainer is chosen per request (`?trainer_id=`; none of these endpoints needs it); skill level is per trainer (stays on `trainer_player_links`, never in a response); coaches lose access while their trainer is inactive (`get_principal` already does this).

## Before you start

- `docker compose up -d --wait`, `uv sync`. Use only PostgreSQL **5433** and Redis **6380**, never 6379. Check `env | grep UMS_` shows nothing that overrides `tests/conftest.py`.
- `uv run pytest` passes before Task 1.
- **No password, token or code literal in tests.** Use `new_password()`, `PASSWORD`, `secrets.token_urlsafe()`.
- **Checks** before every commit (also run `/verify`); `PYTHONUTF8=1` for `lint-imports` on Windows:

```bash
uv run ruff format . && uv run ruff check . && uv run mypy app tests scripts && uv run lint-imports && uv run pytest
```

- Add `-m "Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>"` to each commit.
- The code below has **not been run**. Add imports as ruff and mypy require; if a test disagrees with a snippet, fix the snippet, not the assertion.

---

## Task 1: Schema

**Files:** Modify `app/core/enums.py`, `app/models/identity.py`; create `app/db/alembic/versions/0005_share_links.py`; test `tests/integration/test_share_link_schema.py`.

**Step 1: Failing test**

```python
@pytest.mark.parametrize(
    ("kind", "max_uses"),
    [(ShareLinkKind.PLAYER_STATIC, 1), (ShareLinkKind.COACH_UNIQUE, None)],
)
async def test_database_rejects_a_link_with_the_wrong_limits(
    bare_container: Container, kind: ShareLinkKind, max_uses: int | None
) -> None:
    trainer = await create_trainer(bare_container)
    with pytest.raises(IntegrityError):
        async with bare_container.db.transaction() as session:
            session.add(
                ShareLink(code=secrets.token_urlsafe(16), trainer_id=trainer.id,
                          created_by_user_id=trainer.id, kind=kind, max_uses=max_uses)
            )
```

Run `uv run pytest tests/integration/test_share_link_schema.py`. Expected: ImportError.

**Step 2: Implement**

`app/core/enums.py`:

```python
class ShareLinkKind(StrEnum):
    PLAYER_STATIC = "player_static"
    COACH_UNIQUE = "coach_unique"


class ShareLinkEventKind(StrEnum):
    OPENED = "opened"
    REGISTERED = "registered"
```

`app/models/identity.py`:

```python
class ShareLink(Timestamps, Base):
    __tablename__ = "share_links"
    __table_args__ = (
        CheckConstraint(
            "kind <> 'player_static' OR "
            "(expires_at IS NULL AND max_uses IS NULL AND target_email IS NULL)",
            name="static_unlimited",
        ),
        # target_email is required by the service only: erasure must be able to clear it.
        CheckConstraint(
            "kind <> 'coach_unique' OR (expires_at IS NOT NULL AND max_uses IS NOT NULL "
            "AND max_uses = 1 AND use_count <= 1)",
            name="coach_single_use",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(unique=True)
    trainer_id: Mapped[UUID] = mapped_column(trainer_fk(), index=True)
    created_by_user_id: Mapped[UUID] = mapped_column(user_fk())
    kind: Mapped[ShareLinkKind] = mapped_column(pg_enum(ShareLinkKind, "share_link_kind"))
    target_email: Mapped[str | None] = mapped_column(CITEXT)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    max_uses: Mapped[int | None]
    use_count: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))


class ShareLinkEvent(Base):
    __tablename__ = "share_link_events"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    share_link_id: Mapped[UUID] = mapped_column(
        ForeignKey("share_links.id", ondelete="RESTRICT"), index=True
    )
    kind: Mapped[ShareLinkEventKind] = mapped_column(
        pg_enum(ShareLinkEventKind, "share_link_event_kind")
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_agent_hash: Mapped[str | None]
    ip_hash: Mapped[str | None]
```

Also add to `TrainerPlayerLink`:

```python
    share_link_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("share_links.id", ondelete="RESTRICT")
    )
```

and to `PlayerProfile`:

```python
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
```

Migration `0005` (`down_revision = "0004"`): create both enums, then both tables with exactly the columns, defaults, checks, uniques, FKs and indexes above, using the style of `0002_identity.py` (`op.f("ck_share_links_static_unlimited")`, `op.f("ck_share_links_coach_single_use")`, `ix_share_links_trainer_id`, `ix_share_link_events_share_link_id`, `uq_share_links_code`); add the two columns and `fk_trainer_player_links_share_link_id_share_links`. `downgrade` drops the columns, `share_link_events`, `share_links`, then both enum types.

**Step 3:** Run the new test and `tests/integration/test_migrations.py`. Expected: PASS.

**Step 4:** Checks, then `git add app tests && git commit -m "feat(identity): share link tables and dependent soft delete"`

---

## Task 2: Trainer ShareLinks and public preview

**Files:**
- Create: `app/repositories/share_link_repo.py`, `app/services/share_link_service.py`, `app/api/v1/identity/trainer_routes.py`, `app/api/v1/identity/public_routes.py`
- Modify: `app/api/v1/identity/schemas.py`, `app/api/middleware.py`, `app/bootstrap.py` (`share_links: ShareLinkService`), `app/main.py` (include both routers), `tests/factories.py`
- Test: `tests/e2e/test_share_links.py`, `tests/unit/test_core.py`

**Step 1: Failing tests**

Add `def new_email() -> str: return f"{new_id().hex}@example.com"` to `tests/factories.py`.

```python
LINKS = "/api/v1/trainer/share-links"


async def test_trainer_issues_lists_and_deactivates_links(client, container) -> None:
    mine, other = await create_trainer(container), await create_trainer(container)
    auth = await sign_in(client, mine)

    static = (await client.post(LINKS, json={"kind": "player_static"}, headers=auth)).json()
    coach = await client.post(
        LINKS, json={"kind": "coach_unique", "target_email": new_email()}, headers=auth
    )

    assert static["expires_at"] is None and static["max_uses"] is None
    assert coach.status_code == 201 and coach.json()["max_uses"] == 1
    expires = datetime.fromisoformat(coach.json()["expires_at"])
    assert expires == container.clock.now() + timedelta(days=7)
    listed = (await client.get(f"{LINKS}?kind=player_static", headers=auth)).json()
    assert [item["id"] for item in listed["items"]] == [static["id"]]

    theirs = await sign_in(client, other)
    assert (await client.delete(f"{LINKS}/{static['id']}", headers=theirs)).status_code == 404
    for _ in range(2):
        assert (await client.delete(f"{LINKS}/{static['id']}", headers=auth)).status_code == 204


@pytest.mark.parametrize(
    "body", [{"kind": "coach_unique"}, {"kind": "player_static", "target_email": new_email()}]
)
async def test_target_email_belongs_to_coach_links_only(client, container, body) -> None:
    auth = await sign_in(client, await create_trainer(container))
    assert (await client.post(LINKS, json=body, headers=auth)).status_code == 422


async def test_preview_gives_one_404_for_every_invalid_code(client, container, clock) -> None:
    trainer = await create_trainer(container)
    closed = await create_trainer(container, status=UserStatus.INACTIVE)
    service = container.share_links

    async def issue(owner, kind=ShareLinkKind.PLAYER_STATIC):
        email = new_email() if kind is ShareLinkKind.COACH_UNIQUE else None
        return await service.issue(owner.id, kind=kind, target_email=email)

    live, off, hidden = await issue(trainer), await issue(trainer), await issue(closed)
    used = await issue(trainer, ShareLinkKind.COACH_UNIQUE)
    old = await issue(trainer, ShareLinkKind.COACH_UNIQUE)
    await service.deactivate(trainer.id, off.id)
    async with container.db.transaction() as session:
        (await session.get_one(ShareLink, used.id)).use_count = 1

    url = "/api/v1/public/share-links/"
    assert (await client.get(url + live.code)).json() == {
        "business_name": "Hoops", "kind": "player_static"
    }
    clock.advance(days=8)
    bad = [off.code, hidden.code, used.code, old.code,
           secrets.token_urlsafe(16), secrets.token_urlsafe(4), "%00", "a/b"]
    answers = [await client.get(url + code) for code in bad]
    assert {a.status_code for a in answers} == {404}
    assert len({a.text for a in answers}) == 1
    assert answers[0].json()["error"]["code"] == "SHARE_LINK_INVALID"
```

In `tests/unit/test_core.py`:

```python
def test_share_codes_are_masked_in_logged_paths() -> None:
    code = secrets.token_urlsafe(16)
    assert code not in loggable_path(f"/api/v1/public/share-links/{code}")
```

Run: expected FAIL (404 on the routes, ImportError).

**Step 2: Implement**

`app/api/middleware.py`: the access log records the path, and this path holds a secret. Log `path=loggable_path(scope["path"])`.

```python
_SECRET_PATH = re.compile(r"(/public/share-links/).+", re.DOTALL)


def loggable_path(path: str) -> str:
    return _SECRET_PATH.sub(r"\1[redacted]", path)
```

`app/repositories/share_link_repo.py`:

```python
class ShareLinkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    def add(self, entity: ShareLink | ShareLinkEvent) -> None:
        self._s.add(entity)

    async def find_by_code(self, code: str) -> ShareLink | None:
        """Public lookup. Links of a trainer who is not active do not exist."""
        return await self._s.scalar(
            select(ShareLink)
            .join(User, User.id == ShareLink.trainer_id)
            .where(ShareLink.code == code, User.status == UserStatus.ACTIVE)
        )

    async def lock(self, link_id: UUID) -> ShareLink | None:
        return await self._s.scalar(
            select(ShareLink)
            .where(ShareLink.id == link_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )

    async def count_use(self, link_id: UUID) -> bool:
        """Atomic. False if the link was deactivated meanwhile."""
        return await self._s.scalar(
            update(ShareLink)
            .where(ShareLink.id == link_id, ShareLink.is_active)
            .values(use_count=ShareLink.use_count + 1)
            .returning(ShareLink.id)
        ) is not None

    async def deactivate(self, trainer_id: UUID, link_id: UUID) -> bool:
        return await self._s.scalar(
            update(ShareLink)
            .where(ShareLink.id == link_id, ShareLink.trainer_id == trainer_id)
            .values(is_active=False)
            .returning(ShareLink.id)
        ) is not None

    async def page(
        self, trainer_id: UUID, *, kind: ShareLinkKind | None, is_active: bool | None,
        after: UUID | None, limit: int,
    ) -> list[ShareLink]:
        query = select(ShareLink).where(ShareLink.trainer_id == trainer_id)
        if kind is not None:
            query = query.where(ShareLink.kind == kind)
        if is_active is not None:
            query = query.where(ShareLink.is_active == is_active)
        if after is not None:
            query = query.where(ShareLink.id > after)
        return list(await self._s.scalars(query.order_by(ShareLink.id).limit(limit + 1)))

    async def business_name(self, trainer_id: UUID) -> str:
        return (await self._s.get_one(TrainerProfile, trainer_id)).business_name
```

`app/services/share_link_service.py`:

```python
CODE = re.compile(r"[A-Za-z0-9_-]{22}")  # token_urlsafe(16)
COACH_LINK_LIFETIME = timedelta(days=7)


def invalid_link() -> NotFoundError:
    """One answer for unknown, inactive, expired, and used up: no oracle."""
    return NotFoundError("SHARE_LINK_INVALID", "This invitation is not valid")


async def usable_link(
    repo: ShareLinkRepository, code: str, now: datetime, *, lock: bool = False
) -> ShareLink:
    """`lock` holds a coach link until commit, so that its single use is decided once."""
    link = await repo.find_by_code(code) if CODE.fullmatch(code) else None
    if link is not None and lock and link.kind is ShareLinkKind.COACH_UNIQUE:
        link = await repo.lock(link.id)
    if (
        link is None
        or not link.is_active
        or (link.expires_at is not None and link.expires_at <= now)
        or (link.max_uses is not None and link.use_count >= link.max_uses)
    ):
        raise invalid_link()
    return link


@dataclass(frozen=True)
class Preview:
    business_name: str
    kind: ShareLinkKind


class ShareLinkService:
    def __init__(self, db: Database, tokens: TokenCodec, clock: Clock) -> None:
        self._db, self._tokens, self._clock = db, tokens, clock

    async def issue(
        self, trainer_id: UUID, *, kind: ShareLinkKind, target_email: str | None
    ) -> ShareLink:
        coach = kind is ShareLinkKind.COACH_UNIQUE
        link = ShareLink(
            code=secrets.token_urlsafe(16),
            trainer_id=trainer_id,
            created_by_user_id=trainer_id,
            kind=kind,
            target_email=target_email,
            expires_at=self._clock.now() + COACH_LINK_LIFETIME if coach else None,
            max_uses=1 if coach else None,
        )
        async with self._db.transaction() as session:
            ShareLinkRepository(session).add(link)
            await session.flush()
            await session.refresh(link)  # created_at is set by the database
        return link

    async def list_links(
        self, trainer_id: UUID, *, kind: ShareLinkKind | None, is_active: bool | None,
        cursor: str | None, limit: int,
    ) -> CursorPage[ShareLink]:
        after = decode_cursor(cursor) if cursor else None
        async with self._db.transaction() as session:
            rows = await ShareLinkRepository(session).page(
                trainer_id, kind=kind, is_active=is_active, after=after, limit=limit
            )
        return paginate(rows, limit, lambda link: link.id)

    async def deactivate(self, trainer_id: UUID, link_id: UUID) -> None:
        async with self._db.transaction() as session:
            if not await ShareLinkRepository(session).deactivate(trainer_id, link_id):
                raise NotFoundError()

    async def preview(self, code: str, client: ClientInfo) -> Preview:
        async with self._db.transaction() as session:
            repo = ShareLinkRepository(session)
            link = await usable_link(repo, code, self._clock.now())
            repo.add(
                ShareLinkEvent(
                    share_link_id=link.id,
                    kind=ShareLinkEventKind.OPENED,
                    ip_hash=self._tokens.pseudonymise(client.ip),
                    user_agent_hash=self._tokens.pseudonymise(client.user_agent),
                )
            )
            return Preview(await repo.business_name(link.trainer_id), link.kind)
```

`schemas.py`:

```python
class PageParams(RequestModel):
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=200)


class Page[T](ResponseModel):
    items: list[T]
    next_cursor: str | None
    has_more: bool


class ShareLinkFilter(PageParams):
    kind: ShareLinkKind | None = None
    is_active: bool | None = None


class ShareLinkCreate(RequestModel):
    kind: ShareLinkKind
    target_email: Email | None = None

    @model_validator(mode="after")
    def email_for_coach_links_only(self) -> "ShareLinkCreate":
        if (self.kind is ShareLinkKind.COACH_UNIQUE) != (self.target_email is not None):
            raise ValueError("target_email is required for coach links and forbidden otherwise")
        return self


class ShareLinkResponse(ResponseModel):
    id: UUID
    code: str
    kind: ShareLinkKind
    target_email: str | None
    expires_at: datetime | None
    max_uses: int | None
    use_count: int
    is_active: bool
    created_at: datetime


class ShareLinkPreview(ResponseModel):
    business_name: str
    kind: ShareLinkKind
```

`trainer_routes.py`:

```python
router = APIRouter(prefix="/trainer/share-links", tags=["trainer"])


@router.get("", response_model=Page[ShareLinkResponse], responses=error_responses(401, 403, 422, 429))
async def list_share_links(
    params: Annotated[ShareLinkFilter, Query()], container: ContainerDep, scope: TrainerScopeDep
) -> Page[ShareLinkResponse]:
    page = await container.share_links.list_links(scope.trainer_id, **params.model_dump())
    return Page[ShareLinkResponse].model_validate(page)


@router.post("", status_code=201, response_model=ShareLinkResponse,
             responses=error_responses(401, 403, 422, 429))
async def create_share_link(
    payload: ShareLinkCreate, container: ContainerDep, scope: TrainerScopeDep
) -> ShareLinkResponse:
    link = await container.share_links.issue(
        scope.trainer_id, kind=payload.kind, target_email=payload.target_email
    )
    return ShareLinkResponse.model_validate(link)


@router.delete("/{link_id}", status_code=204, responses=error_responses(401, 403, 404, 429))
async def deactivate_share_link(
    link_id: UUID, container: ContainerDep, scope: TrainerScopeDep
) -> None:
    await container.share_links.deactivate(scope.trainer_id, link_id)
```

`public_routes.py` (`{code:path}` so that every code gets the same 404):

```python
router = APIRouter(prefix="/public", tags=["public"])


@router.get("/share-links/{code:path}", response_model=ShareLinkPreview,
            responses=error_responses(404, 429), dependencies=[Depends(public())])
async def preview_share_link(
    code: str, container: ContainerDep, client: ClientDep
) -> ShareLinkPreview:
    return ShareLinkPreview.model_validate(await container.share_links.preview(code, client))
```

**Step 3:** Run the tests. Expected: PASS. **Step 4:** Checks, then `git add app tests && git commit -m "feat(identity): trainer share links and public preview"`

---

## Task 3: Registration through a ShareLink

**Files:**
- Create: `app/repositories/player_repo.py`, `app/services/registration_service.py`, `app/services/notification_mail.py`, `app/core/age.py`, `app/db/errors.py`
- Modify: `app/services/auth_service.py`, `app/services/user_service.py`, `app/repositories/identity_repo.py` (`add` also accepts `PlayerProfile`, `CoachProfile`), `app/jobs/emails.py`, `app/worker.py`, `app/bootstrap.py` (`registration`, `notifications`), `app/core/config.py`, `app/api/deps.py`, `app/api/v1/identity/schemas.py`, `auth_routes.py`
- Test: `tests/e2e/test_registration.py`, `tests/integration/test_registration_races.py`

**Step 1: Failing tests**

```python
REGISTER = "/api/v1/auth/register"


def person(**extra: object) -> dict[str, object]:
    return {"email": new_email(), "password": new_password(),
            "first_name": "Sam", "last_name": "Lee", **extra}


def player(**extra: object) -> dict[str, object]:
    return person(birth_date="1990-05-01", gender="undisclosed", **extra)


async def static_link(container, trainer_id):
    return await container.share_links.issue(
        trainer_id, kind=ShareLinkKind.PLAYER_STATIC, target_email=None
    )


async def coach_link(container, trainer_id, email):
    return await container.share_links.issue(
        trainer_id, kind=ShareLinkKind.COACH_UNIQUE, target_email=email
    )


async def test_player_registers_and_is_linked(client, container, mailbox) -> None:
    trainer = await create_trainer(container)
    link = await static_link(container, trainer.id)

    response = await client.post(f"{REGISTER}?share_code={link.code}", json=player())

    assert response.status_code == 201, response.text
    user = response.json()["user"]
    assert user["status"] == "active" and user["is_email_verified"] is False
    assert user["player_profile_id"]
    assert {name for name, _ in await queued_jobs(container)} == {
        "send_verification_email", "send_welcome_email"
    }
    await run_email_jobs(container)
    assert len(mailbox.sent) == 2


async def test_invited_coach_registers_and_other_cases_are_refused(client, container) -> None:
    trainer = await create_trainer(container)
    taken = await create_user(container, Role.PLAYER)
    email = new_email()
    link = await coach_link(container, trainer.id, email)
    url = f"{REGISTER}?share_code={link.code}"

    wrong = await client.post(url, json=person())
    assert wrong.json()["error"]["code"] == "LINK_EMAIL_MISMATCH"
    theirs = await coach_link(container, trainer.id, taken.email)
    refused = await client.post(
        f"{REGISTER}?share_code={theirs.code}", json=person(email=taken.email)
    )
    assert refused.json()["error"]["code"] == "EMAIL_HAS_OTHER_ROLE"
    ok = await client.post(url, json=person(email=email.upper()))
    assert ok.status_code == 201
    assert ok.json()["user"]["role"] == "coach"
    assert ok.json()["user"]["trainer_id"] == str(trainer.id)


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        (lambda: player(birth_date="2015-01-01"), 422, "INVALID_AGE"),
        (lambda: person(), 422, "VALIDATION_ERROR"),
        (lambda: player(password=secrets.token_hex(4)), 422, "WEAK_PASSWORD"),
    ],
)
async def test_bad_player_registrations_create_nothing(
    client, container, body, status, code
) -> None:
    link = await static_link(container, (await create_trainer(container)).id)
    response = await client.post(f"{REGISTER}?share_code={link.code}", json=body())
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    async with container.db.transaction() as session:
        assert await session.scalar(select(func.count()).select_from(PlayerProfile)) == 0


async def test_registration_hides_why_a_code_is_invalid(client, container) -> None:
    trainer = await create_trainer(container)
    off = await static_link(container, trainer.id)
    await container.share_links.deactivate(trainer.id, off.id)
    known = await create_user(container, Role.PLAYER)
    answers = [
        await client.post(f"{REGISTER}?share_code={code}", json=player(email=known.email))
        for code in (off.code, secrets.token_urlsafe(16), "x")
    ]
    assert {a.status_code for a in answers} == {404}
    assert len({a.text for a in answers}) == 1


async def test_existing_email_is_told_to_log_in(client, container) -> None:
    link = await static_link(container, (await create_trainer(container)).id)
    known = await create_user(container, Role.PLAYER)
    response = await client.post(
        f"{REGISTER}?share_code={link.code}", json=player(email=known.email)
    )
    assert response.status_code == 409
    assert response.json()["error"]["details"] == {"action": "login_then_redeem"}
```

`tests/integration/test_registration_races.py` (imports the helpers above):

```python
async def outcomes(calls) -> list[str]:
    results = await asyncio.gather(*calls, return_exceptions=True)
    return sorted(r.code if isinstance(r, AppError) else type(r).__name__ for r in results)


async def test_twenty_uses_of_a_coach_link_give_exactly_one_success(bare_container) -> None:
    trainer = await create_trainer(bare_container)
    email = new_email()
    link = await coach_link(bare_container, trainer.id, email)
    data = Registration(
        email=email, password=new_password(), first_name="Sam", last_name="Lee"
    )

    got = await outcomes(
        bare_container.registration.register(link.code, data, ClientInfo()) for _ in range(20)
    )

    assert got == ["LoginResult", *["SHARE_LINK_INVALID"] * 19]


async def test_parallel_sign_ups_on_a_static_link_lose_no_count(bare_container) -> None:
    link = await static_link(bare_container, (await create_trainer(bare_container)).id)

    def data() -> Registration:
        return Registration(
            email=new_email(), password=new_password(), first_name="Sam", last_name="Lee",
            birth_date=date(1990, 1, 1), gender=Gender.UNDISCLOSED,
        )

    got = await outcomes(
        bare_container.registration.register(link.code, data(), ClientInfo()) for _ in range(20)
    )

    assert got == ["LoginResult"] * 20
    async with bare_container.db.transaction() as session:
        assert (await session.get_one(ShareLink, link.id)).use_count == 20
```

In `tests/unit/test_core.py`:

```python
@pytest.mark.parametrize(
    ("born", "age"), [(date(2008, 6, 15), 18), (date(2008, 6, 16), 17), (date(2008, 2, 29), 18)]
)
def test_age_counts_completed_years(born: date, age: int) -> None:
    assert age_on(born, date(2026, 6, 15)) == age
```

Run both files. Expected: FAIL (ImportError).

**Step 2: Implement**

`app/core/age.py`:

```python
ADULT_AGE = 18


def age_on(birth_date: date, today: date) -> int:
    had_birthday = (today.month, today.day) >= (birth_date.month, birth_date.day)
    return today.year - birth_date.year - (not had_birthday)
```

`app/db/errors.py`: move `_violated_constraint` from `user_service.py` here as `violated_constraint` and import it there.

`AuthService`:

```python
    async def start_session(self, user_id: UUID, client: ClientInfo) -> IssuedTokens:
        """For an account created in the caller's transaction."""
        async with self._db.transaction() as session:
            repo = IdentityRepository(session)
            principal = await repo.get_principal(user_id)
            if principal is None:
                raise NotAuthenticatedError()
            return self._issue(repo, principal, new_id(), client)
```

`app/repositories/player_repo.py`:

```python
class PlayerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def upsert_link(
        self, trainer_id: UUID, profile_id: UUID, *, source: LinkSource,
        share_link_id: UUID | None,
    ) -> bool:
        """True when a link was created or reactivated."""
        statement = (
            insert(TrainerPlayerLink)  # sqlalchemy.dialects.postgresql
            .values(id=new_id(), trainer_id=trainer_id, player_profile_id=profile_id,
                    source=source, share_link_id=share_link_id)
            .on_conflict_do_update(
                index_elements=["trainer_id", "player_profile_id"],
                set_={"status": LinkStatus.ACTIVE, "updated_at": func.now()},
                where=TrainerPlayerLink.status == LinkStatus.INACTIVE,
            )
            .returning(TrainerPlayerLink.id)
        )
        return await self._s.scalar(statement) is not None
```

`app/services/registration_service.py`:

```python
NEW_COACH = {"email", "password", "first_name", "last_name"}
NEW_PLAYER = NEW_COACH | {"birth_date", "gender"}


@dataclass(frozen=True)
class Registration:
    email: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)
    first_name: str | None = None
    last_name: str | None = None
    birth_date: date | None = None
    gender: Gender | None = None
    player_profile_ids: list[UUID] | None = None

    def given(self) -> set[str]:
        return {f.name for f in fields(self) if getattr(self, f.name) is not None}


def require_fields(data: Registration, expected: set[str]) -> None:
    """Which fields belong depends on the link, so this runs after the link is found."""
    wrong = sorted(data.given() ^ expected)
    if wrong:
        message = "Missing or not allowed for this invitation"
        raise UnprocessableError(
            details={"fields": [{"field": name, "message": message} for name in wrong]}
        )


def _account_exists() -> ConflictError:
    return ConflictError(
        "ACCOUNT_EXISTS", "Sign in, then open the invitation",
        details={"action": "login_then_redeem"},
    )


async def check_invited(repo: IdentityRepository, link: ShareLink, email: str) -> None:
    if await repo.fold_identifier(email) != await repo.fold_identifier(link.target_email or ""):
        raise PermissionDeniedError("LINK_EMAIL_MISMATCH", "This invitation is for another email")


def _other_role() -> ConflictError:
    return ConflictError("EMAIL_HAS_OTHER_ROLE", "Use another email for a coach account")


class RegistrationService:
    def __init__(
        self, db: Database, passwords: Passwords, tokens: TokenCodec, audit: AuditService,
        auth: AuthService, clock: Clock,
    ) -> None:
        self._db, self._passwords, self._tokens = db, passwords, tokens
        self._audit, self._auth, self._clock = audit, auth, clock

    async def register(self, code: str, data: Registration, client: ClientInfo) -> LoginResult:
        # The lock makes the link and account checks see one state: a loser of a race
        # gets 404, never ACCOUNT_EXISTS. It is released before hashing.
        async with self._db.transaction() as session:
            link = await usable_link(
                ShareLinkRepository(session), code, self._clock.now(), lock=True
            )
            coach = link.kind is ShareLinkKind.COACH_UNIQUE
            require_fields(data, NEW_COACH if coach else NEW_PLAYER)
            assert data.email and data.password and data.first_name and data.last_name  # noqa: S101
            await self._check_new(IdentityRepository(session), link, data.email)
        if data.birth_date and age_on(data.birth_date, self._clock.now().date()) < ADULT_AGE:
            raise UnprocessableError("INVALID_AGE", "You must be 18 or older to register")
        await self._passwords.validate_new(
            data.password, [data.email, data.first_name, data.last_name]
        )
        password_hash = await self._passwords.hash(data.password)

        user_id = new_id()
        try:
            async with self._db.transaction() as session:
                links = ShareLinkRepository(session)
                repo = IdentityRepository(session)
                link = await usable_link(links, code, self._clock.now(), lock=True)
                await self._check_new(repo, link, data.email)
                role = Role.COACH if coach else Role.PLAYER
                repo.add(User(id=user_id, email=data.email, password_hash=password_hash,
                              role=role, status=UserStatus.ACTIVE))
                await repo.flush()
                repo.add(Profile(user_id=user_id, first_name=data.first_name,
                                 last_name=data.last_name))
                if coach:
                    repo.add(CoachProfile(user_id=user_id, trainer_id=link.trainer_id))
                    await repo.flush()
                else:
                    assert data.birth_date and data.gender  # noqa: S101
                    profile_id = new_id()
                    repo.add(PlayerProfile(
                        id=profile_id, owner_user_id=user_id,
                        display_name=f"{data.first_name} {data.last_name}",
                        birth_date=data.birth_date, gender=data.gender,
                    ))
                    await repo.flush()
                    await PlayerRepository(session).upsert_link(
                        link.trainer_id, profile_id,
                        source=LinkSource.SHARE_LINK, share_link_id=link.id,
                    )
                await queue_mail(session, OneTimeTokenKind.EMAIL_VERIFICATION, user_id)
                await add_job(session, QueueName.DEFAULT, "send_welcome_email",
                              {"user_id": str(user_id)}, dedup_key=f"{user_id}:welcome")
                await self._audit.record(
                    action=AuditAction.USER_CREATED, actor_user_id=user_id,
                    subject_type="user", subject_id=user_id, trainer_id=link.trainer_id,
                    details={"role": role.value, "share_link_id": str(link.id)},
                    ip_hash=self._tokens.pseudonymise(client.ip),
                )
                tokens = await self._auth.start_session(user_id, client)
                await self._use(links, link, client)  # last: the static row is hot
        except IntegrityError as err:
            if violated_constraint(err) == "uq_users_email":
                raise _account_exists() from err
            raise
        return LoginResult(user_id, tokens)

    async def _check_new(self, repo: IdentityRepository, link: ShareLink, email: str) -> None:
        existing = await repo.get_user_by_identifier(email)
        if link.kind is ShareLinkKind.COACH_UNIQUE:
            await check_invited(repo, link, email)
            if existing is not None and existing.role is not Role.COACH:
                raise _other_role()
        if existing is not None:
            raise _account_exists()

    async def _use(
        self, links: ShareLinkRepository, link: ShareLink, client: ClientInfo
    ) -> None:
        links.add(ShareLinkEvent(
            share_link_id=link.id, kind=ShareLinkEventKind.REGISTERED,
            ip_hash=self._tokens.pseudonymise(client.ip),
            user_agent_hash=self._tokens.pseudonymise(client.user_agent),
        ))
        if not await links.count_use(link.id):
            raise invalid_link()
```

`app/services/notification_mail.py`:

```python
class NotificationMail:
    def __init__(self, db: Database, sender: EmailSender) -> None:
        self._db, self._sender = db, sender

    async def welcome(self, user_id: UUID) -> None:
        async with self._db.transaction() as session:
            user = await IdentityRepository(session).get_user(user_id)
        if user is None or user.email is None or user.status is not UserStatus.ACTIVE:
            return
        await self._sender.send(
            Email(to=user.email, subject="Welcome", body="Your account is ready.\n")
        )
```

`app/jobs/emails.py` (add to `DefaultWorker.functions`):

```python
@resilient
async def send_welcome_email(ctx: dict[str, Any], payload: dict[str, str]) -> None:
    await ctx["container"].notifications.welcome(UUID(payload["user_id"]))
```

`config.py`: `register_limit_per_ip: str = "60/hour"`.

`deps.py`:

```python
async def register_access(
    container: ContainerDep,
    client: ClientDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal | None:
    """Public, or a signed-in player or coach. A child passes, to be refused by the service."""
    await container.limiter.check(
        container.settings.register_limit_per_ip, "register-ip",
        client.ip or "unknown", fail_closed=True,
    )
    if credentials is None:
        return None
    return await require(Caller.PLAYER, Caller.COACH, Caller.CHILD)(container, credentials)


register_access.__access__ = AccessRule(frozenset())  # type: ignore[attr-defined]
```

`schemas.py`:

```python
class RegisterRequest(RequestModel):
    email: Email | None = None
    password: SuppliedPassword | None = None
    first_name: Name | None = None
    last_name: Name | None = None
    birth_date: date | None = None
    gender: Gender | None = None
    player_profile_ids: list[UUID] | None = Field(default=None, max_length=50)

    def to_registration(self) -> Registration:
        data = self.model_dump()
        if self.password is not None:
            data["password"] = self.password.get_secret_value()
        return Registration(**data)
```

`auth_routes.py` (Task 4 replaces the `403` branch):

```python
@router.post("/register", status_code=201, response_model=AuthResponse,
             responses=error_responses(401, 403, 404, 409, 422, 429, 503))
async def register(
    share_code: str,
    container: ContainerDep,
    client: ClientDep,
    principal: Annotated[Principal | None, Depends(register_access)],
    payload: RegisterRequest | None = None,
) -> AuthResponse:
    if principal is not None:
        raise PermissionDeniedError()
    data = (payload or RegisterRequest()).to_registration()
    result = await container.registration.register(share_code, data, client)
    me = await container.users.get_me(result.user_id)
    return AuthResponse(
        tokens=TokenPair.model_validate(result.tokens), user=MeResponse.model_validate(me)
    )
```

**Step 3:** Run both test files. Expected: PASS. **Step 4:** Checks, then `git add app tests && git commit -m "feat(identity): registration through a share link"`

---

## Task 4: Signed-in redemption and the child block

**Files:** Modify `registration_service.py`, `player_repo.py`, `notification_mail.py`, `app/jobs/emails.py`, `app/worker.py`, `schemas.py`, `auth_routes.py`, `tests/factories.py` (`create_user(..., verified: bool = False)` sets `is_email_verified`); test `tests/e2e/test_redemption.py`, `tests/integration/test_registration_races.py`.

**Step 1: Failing tests**

```python
async def redeem(client, account, link, body=None):
    return await client.post(
        f"{REGISTER}?share_code={link.code}", json=body, headers=await sign_in(client, account)
    )


async def adult(container, *, verified=True):
    account = await create_user(container, Role.PLAYER, verified=verified)
    return account, await create_player_profile(container, account.id)


async def test_player_redeems_once_and_again(client, container) -> None:
    link = await static_link(container, (await create_trainer(container)).id)
    account, profile = await adult(container)
    for _ in range(2):
        response = await redeem(client, account, link)
        assert response.status_code == 200, response.text
        assert response.json()["player_profile_ids"] == [str(profile)]
    async with container.db.transaction() as session:
        assert (await session.get_one(ShareLink, link.id)).use_count == 1


async def test_parent_chooses_which_profiles_to_link(client, container) -> None:
    link = await static_link(container, (await create_trainer(container)).id)
    account, _ = await adult(container)
    kid = await create_player_profile(container, account.id, dependent=True)
    other, stranger = await adult(container)

    for body, status in (
        (None, 422),
        ({"player_profile_ids": []}, 422),
        ({"player_profile_ids": [str(stranger)]}, 404),
        ({"player_profile_ids": [str(kid)]}, 200),
    ):
        assert (await redeem(client, account, link, body)).status_code == status


@pytest.mark.parametrize(
    ("who", "kind", "code"),
    [
        ("unverified", "player", "EMAIL_NOT_VERIFIED"),
        ("coach", "player", "WRONG_LINK_KIND"),
        ("player", "coach", "EMAIL_HAS_OTHER_ROLE"),
        ("busy_coach", "coach", "COACH_ALREADY_ASSIGNED"),
    ],
)
async def test_refused_redemptions(client, container, who, kind, code) -> None:
    trainer, other = await create_trainer(container), await create_trainer(container)
    if who in ("coach", "busy_coach"):
        account = await create_coach(container, other.id)
        async with container.db.transaction() as session:
            (await session.get_one(User, account.id)).is_email_verified = True
    else:
        account, _ = await adult(container, verified=who == "player")
    link = (
        await static_link(container, trainer.id) if kind == "player"
        else await coach_link(container, trainer.id, account.email)
    )
    response = await redeem(client, account, link)
    assert response.json()["error"]["code"] == code


async def test_free_coach_joins_a_trainer(client, container) -> None:
    old, new = await create_trainer(container), await create_trainer(container)
    coach = await create_coach(container, old.id, active=False)
    async with container.db.transaction() as session:
        (await session.get_one(User, coach.id)).is_email_verified = True
    response = await redeem(client, coach, await coach_link(container, new.id, coach.email))
    assert response.json() == {"trainer_id": str(new.id), "player_profile_ids": []}


async def test_child_is_refused_and_the_parent_is_told(client, container, mailbox) -> None:
    trainer = await create_trainer(container)
    link = await static_link(container, trainer.id)
    parent, _ = await adult(container)
    child = await create_user(container, Role.PLAYER, username=f"kid_{secrets.token_hex(4)}")
    await create_player_profile(container, parent.id, login_id=child.id, dependent=True)

    for _ in range(2):
        response = await redeem(client, child, link)
        assert response.json()["error"]["code"] == "CHILD_CANNOT_REDEEM"

    assert [n for n, _ in await queued_jobs(container)] == ["notify_parent_share_link_blocked"]
    await run_email_jobs(container)
    assert mailbox.sent[0].to == parent.email
```

Races:

```python
async def test_twenty_redemptions_of_a_coach_link_give_one_success(bare_container) -> None:
    old = await create_trainer(bare_container)
    new = await create_trainer(bare_container)
    coach = await create_coach(bare_container, old.id, active=False)
    async with bare_container.db.transaction() as session:
        (await session.get_one(User, coach.id)).is_email_verified = True
    link = await coach_link(bare_container, new.id, coach.email)

    got = await outcomes(
        bare_container.registration.redeem(link.code, coach.id, Registration(), ClientInfo())
        for _ in range(20)
    )

    assert got == ["Redemption", *["SHARE_LINK_INVALID"] * 19]
```

Expected: FAIL (`403 FORBIDDEN`, no `redeem`).

**Step 2: Implement**

`player_repo.py`:

```python
    async def owned(self, owner_id: UUID) -> list[PlayerProfile]:
        return list(await self._s.scalars(
            select(PlayerProfile)
            .where(PlayerProfile.owner_user_id == owner_id, PlayerProfile.deleted_at.is_(None))
            .order_by(PlayerProfile.id)
        ))

    async def parent_of_login(self, user_id: UUID) -> PlayerProfile | None:
        return await self._s.scalar(
            select(PlayerProfile).where(PlayerProfile.login_user_id == user_id)
        )

    async def active_coach_profile(self, user_id: UUID) -> CoachProfile | None:
        return await self._s.scalar(
            select(CoachProfile).where(CoachProfile.user_id == user_id, CoachProfile.is_active)
        )
```

`registration_service.py`:

```python
@dataclass(frozen=True)
class Redemption:
    trainer_id: UUID
    player_profile_ids: list[UUID]

    # in RegistrationService:

    async def redeem(
        self, code: str, user_id: UUID, data: Registration, client: ClientInfo
    ) -> Redemption:
        await self._block_child(code, user_id)
        async with self._db.transaction() as session:
            links = ShareLinkRepository(session)
            repo = IdentityRepository(session)
            # Lock order: coach link, then user, then profiles and links.
            link = await usable_link(links, code, self._clock.now(), lock=True)
            user = await repo.lock_user(user_id)
            if user is None or user.email is None:
                raise NotAuthenticatedError()
            coach = link.kind is ShareLinkKind.COACH_UNIQUE
            if coach:
                await check_invited(repo, link, user.email)
                if user.role is not Role.COACH:
                    raise _other_role()
            elif user.role is not Role.PLAYER:
                raise ConflictError("WRONG_LINK_KIND", "This invitation is for players")
            if not user.is_email_verified:
                raise PermissionDeniedError("EMAIL_NOT_VERIFIED", "Verify your email first")
            if coach:
                ids: list[UUID] = []
                created = await self._join_coach(session, links, link, user_id, data)
            else:
                ids, created = await self._link_players(session, link, user_id, data)
            if created:
                await self._use(links, link, client)
            return Redemption(link.trainer_id, ids)

    async def _block_child(self, code: str, user_id: UUID) -> None:
        async with self._db.transaction() as session:
            child = await PlayerRepository(session).parent_of_login(user_id)
            if child is None:
                return
            with suppress(NotFoundError):  # an invalid code tells a child nothing either
                link = await usable_link(ShareLinkRepository(session), code, self._clock.now())
                await add_job(
                    session, QueueName.DEFAULT, "notify_parent_share_link_blocked",
                    {"player_profile_id": str(child.id), "share_link_id": str(link.id)},
                    dedup_key=f"blocked:{child.id}:{link.id}",
                )
        # Raised after the commit, or the notification would roll back.
        raise PermissionDeniedError("CHILD_CANNOT_REDEEM", "Ask your parent to use this link")

    async def _join_coach(
        self, session: AsyncSession, links: ShareLinkRepository, link: ShareLink,
        user_id: UUID, data: Registration,
    ) -> bool:
        require_fields(data, set())
        current = await PlayerRepository(session).active_coach_profile(user_id)
        if current is not None:
            if current.trainer_id == link.trainer_id:
                return False
            name = await links.business_name(current.trainer_id)
            raise ConflictError("COACH_ALREADY_ASSIGNED", "You already coach for a trainer",
                                details={"trainer_business_name": name})
        session.add(CoachProfile(user_id=user_id, trainer_id=link.trainer_id))
        await session.flush()
        await self._audit.record(
            action=AuditAction.USER_UPDATED, actor_user_id=user_id, subject_type="user",
            subject_id=user_id, trainer_id=link.trainer_id,
            details={"changed": ["coach_association"]},
        )
        return True

    async def _link_players(
        self, session: AsyncSession, link: ShareLink, user_id: UUID, data: Registration
    ) -> tuple[list[UUID], bool]:
        players = PlayerRepository(session)
        owned = await players.owned(user_id)
        parent = any(p.is_dependent for p in owned)
        require_fields(data, {"player_profile_ids"} if parent else set())
        if parent:
            ids = list(dict.fromkeys(data.player_profile_ids or []))
            if not ids:
                raise UnprocessableError(message="Choose at least one player")
            if set(ids) - {p.id for p in owned}:
                raise NotFoundError()
        else:
            ids = [p.id for p in owned]
        created = [
            await players.upsert_link(link.trainer_id, profile_id,
                                      source=LinkSource.SHARE_LINK, share_link_id=link.id)
            for profile_id in ids
        ]
        return ids, any(created)
```

`NotificationMail.share_link_blocked`:

```python
    async def share_link_blocked(self, player_profile_id: UUID, share_link_id: UUID) -> None:
        async with self._db.transaction() as session:
            child = await session.get(PlayerProfile, player_profile_id)
            link = await session.get(ShareLink, share_link_id)
            if child is None or link is None:
                return
            parent = await IdentityRepository(session).get_user(child.owner_user_id)
            name = await ShareLinkRepository(session).business_name(link.trainer_id)
        if parent is None or parent.email is None or parent.status is not UserStatus.ACTIVE:
            return
        await self._sender.send(Email(
            to=parent.email,
            subject="Your child tried to use an invitation",
            body=f"{child.display_name} opened an invitation from {name}. "
                 "Only you can accept it.\n",
        ))
```

Job (and register in `DefaultWorker`):

```python
@resilient
async def notify_parent_share_link_blocked(
    ctx: dict[str, Any], payload: dict[str, str]
) -> None:
    await ctx["container"].notifications.share_link_blocked(
        UUID(payload["player_profile_id"]), UUID(payload["share_link_id"])
    )
```

`schemas.py`: `class RedeemResponse(ResponseModel): trainer_id: UUID; player_profile_ids: list[UUID]`.

`auth_routes.py`: set `response_model=AuthResponse | RedeemResponse`, add a `response: Response` parameter and the same return type, and replace `raise PermissionDeniedError()` with:

```python
    data = (payload or RegisterRequest()).to_registration()
    if principal is not None:
        redeemed = await container.registration.redeem(share_code, principal.user_id, data, client)
        response.status_code = 200
        return RedeemResponse.model_validate(redeemed)
```

**Step 3:** Run both files. Expected: PASS. **Step 4:** Checks, then `git add app tests && git commit -m "feat(identity): redeem share links when signed in"`

---

## Task 5: Dependent profiles

**Files:** Create `app/services/dependent_service.py`, `app/api/v1/identity/parent_routes.py`; modify `player_repo.py`, `schemas.py`, `app/api/deps.py`, `app/bootstrap.py` (`dependents`), `app/main.py`; test `tests/e2e/test_dependents.py`.

**Step 1: Failing tests**

```python
PLAYERS = "/api/v1/me/players"


def kid(**extra: object) -> dict[str, object]:
    return {"display_name": "Mia Lee", "birth_date": "2015-03-01", "gender": "female", **extra}


async def parent(client, container):
    account = await create_user(container, Role.PLAYER)
    profile = await create_player_profile(container, account.id)
    return account, profile, await sign_in(client, account)


async def test_parent_creates_reads_and_edits_a_dependent(client, container) -> None:
    _, own, auth = await parent(client, container)
    mine, foreign = await create_trainer(container), await create_trainer(container)
    await link(container, mine.id, own)

    refused = await client.post(PLAYERS, json=kid(trainer_ids=[str(foreign.id)]), headers=auth)
    made = await client.post(PLAYERS, json=kid(trainer_ids=[str(mine.id)]), headers=auth)

    assert refused.status_code == 404 and made.status_code == 201
    assert [t["source"] for t in made.json()["trainers"]] == ["share_link"]
    assert "skill_level" not in made.text
    url = f"{PLAYERS}/{made.json()['id']}"
    assert (await client.get(url, headers=auth)).json() == made.json()
    assert len((await client.get(PLAYERS, headers=auth)).json()["items"]) == 1
    patched = await client.patch(
        url, json={"school": "North", "token_spend_requires_approval": False}, headers=auth
    )
    assert patched.json()["school"] == "North"
    assert patched.json()["display_name"] == "Mia Lee"
    assert (await client.patch(url, json={"gender": None}, headers=auth)).status_code == 422
    assert (await client.get(f"{PLAYERS}/{own}", headers=auth)).status_code == 404
    _, _, other = await parent(client, container)
    assert (await client.get(url, headers=other)).status_code == 404


# 1 January is never after today, so the age is exactly `years`.
@pytest.mark.parametrize(("years", "status"), [(0, 422), (1, 201), (18, 201), (19, 422)])
async def test_dependent_age_is_1_to_18(client, container, clock, years, status) -> None:
    _, _, auth = await parent(client, container)
    born = date(clock.now().year - years, 1, 1)
    response = await client.post(PLAYERS, json=kid(birth_date=born.isoformat()), headers=auth)
    assert response.status_code == status


async def test_duplicates_need_consent_even_in_parallel(client, container) -> None:
    _, _, auth = await parent(client, container)
    got = await asyncio.gather(
        *(client.post(PLAYERS, json=kid(), headers=auth) for _ in range(5))
    )
    assert sorted(r.status_code for r in got) == [201, 409, 409, 409, 409]
    again = await client.post(
        f"{PLAYERS}?allow_duplicate=true", json=kid(display_name="mia lee"), headers=auth
    )
    assert again.status_code == 201
```

Expected: FAIL with 404.

**Step 2: Implement**

`player_repo.py`:

```python
    async def dependent(self, owner_id: UUID, profile_id: UUID) -> PlayerProfile | None:
        return await self._s.scalar(
            select(PlayerProfile).where(
                PlayerProfile.id == profile_id, PlayerProfile.owner_user_id == owner_id,
                PlayerProfile.is_dependent, PlayerProfile.deleted_at.is_(None),
            )
        )

    async def dependents_page(
        self, owner_id: UUID, after: UUID | None, limit: int
    ) -> list[PlayerProfile]:
        query = select(PlayerProfile).where(
            PlayerProfile.owner_user_id == owner_id, PlayerProfile.is_dependent,
            PlayerProfile.deleted_at.is_(None),
        )
        if after is not None:
            query = query.where(PlayerProfile.id > after)
        return list(await self._s.scalars(query.order_by(PlayerProfile.id).limit(limit + 1)))

    async def exists_like(self, owner_id: UUID, name: str, birth_date: date) -> bool:
        return await self._s.scalar(
            select(PlayerProfile.id).where(
                PlayerProfile.owner_user_id == owner_id, PlayerProfile.deleted_at.is_(None),
                func.lower(PlayerProfile.display_name) == func.lower(name),
                PlayerProfile.birth_date == birth_date,
            ).limit(1)
        ) is not None

    async def parent_links(
        self, owner_id: UUID, trainer_id: UUID
    ) -> list[tuple[TrainerPlayerLink, bool]]:
        """The parent's active links to an active trainer; the flag marks a dependent's."""
        rows = await self._s.execute(
            select(TrainerPlayerLink, PlayerProfile.is_dependent)
            .join(PlayerProfile, PlayerProfile.id == TrainerPlayerLink.player_profile_id)
            .join(User, User.id == TrainerPlayerLink.trainer_id)
            .where(
                PlayerProfile.owner_user_id == owner_id, PlayerProfile.deleted_at.is_(None),
                TrainerPlayerLink.trainer_id == trainer_id,
                TrainerPlayerLink.status == LinkStatus.ACTIVE,
                User.status == UserStatus.ACTIVE,
            )
        )
        return [(link, dependent) for link, dependent in rows.all()]

    async def links_of(
        self, profile_ids: Collection[UUID]
    ) -> list[tuple[TrainerPlayerLink, str]]:
        rows = await self._s.execute(
            select(TrainerPlayerLink, TrainerProfile.business_name)
            .join(TrainerProfile, TrainerProfile.user_id == TrainerPlayerLink.trainer_id)
            .where(TrainerPlayerLink.player_profile_id.in_(profile_ids))
            .order_by(TrainerPlayerLink.id)
            .execution_options(populate_existing=True)  # an upsert may have changed a row
        )
        return [(link, name) for link, name in rows.all()]
```

`app/services/dependent_service.py`:

```python
@dataclass(frozen=True)
class TrainerLinkView:
    trainer_id: UUID
    business_name: str
    source: LinkSource
    status: LinkStatus
    linked_at: datetime


@dataclass(frozen=True)
class DependentView:
    id: UUID
    display_name: str
    birth_date: date
    gender: Gender
    school: str | None
    jersey_number: str | None
    emergency_contact_name: str | None
    emergency_contact_phone: str | None
    token_spend_requires_approval: bool
    trainers: list[TrainerLinkView]
    login: None = None  # slice 7 creates child logins


def link_view(link: TrainerPlayerLink, business_name: str) -> TrainerLinkView:
    return TrainerLinkView(link.trainer_id, business_name, link.source, link.status, link.linked_at)


async def views(repo: PlayerRepository, profiles: list[PlayerProfile]) -> list[DependentView]:
    links: dict[UUID, list[TrainerLinkView]] = defaultdict(list)
    for link, name in await repo.links_of([p.id for p in profiles]):
        links[link.player_profile_id].append(link_view(link, name))
    return [
        DependentView(
            p.id, p.display_name, p.birth_date, p.gender, p.school, p.jersey_number,
            p.emergency_contact_name, p.emergency_contact_phone,
            p.token_spend_requires_approval, links[p.id],
        )
        for p in profiles
    ]


class DependentService:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db, self._clock = db, clock

    def _check_age(self, birth_date: date) -> None:
        if not 1 <= age_on(birth_date, self._clock.now().date()) <= ADULT_AGE:
            raise UnprocessableError("INVALID_AGE", "A dependent must be 1 to 18 years old")

    async def create(
        self, user_id: UUID, data: dict[str, Any], trainer_ids: list[UUID], *,
        allow_duplicate: bool,
    ) -> DependentView:
        self._check_age(data["birth_date"])
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            await IdentityRepository(session).lock_user(user_id)  # one change per parent
            if not allow_duplicate and await repo.exists_like(
                user_id, data["display_name"], data["birth_date"]
            ):
                raise ConflictError("DUPLICATE_PLAYER", "This player already exists")
            profile = PlayerProfile(
                id=new_id(), owner_user_id=user_id, is_dependent=True, **data
            )
            session.add(profile)
            await session.flush()
            for trainer_id in dict.fromkeys(trainer_ids):
                known = await repo.parent_links(user_id, trainer_id)
                if not known:
                    raise NotFoundError()
                # Inherited from the parent's own link where known, otherwise `admin`.
                own = next((link for link, dependent in known if not dependent), None)
                await repo.upsert_link(
                    trainer_id, profile.id,
                    source=own.source if own else LinkSource.ADMIN,
                    share_link_id=own.share_link_id if own else None,
                )
            return (await views(repo, [profile]))[0]

    async def list_dependents(
        self, user_id: UUID, *, cursor: str | None, limit: int
    ) -> CursorPage[DependentView]:
        after = decode_cursor(cursor) if cursor else None
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            page = paginate(
                await repo.dependents_page(user_id, after, limit), limit, lambda p: p.id
            )
            return CursorPage(await views(repo, page.items), page.next_cursor, page.has_more)

    async def get(self, user_id: UUID, profile_id: UUID) -> DependentView:
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            return (await views(repo, [await self._owned(repo, user_id, profile_id)]))[0]

    async def update(
        self, user_id: UUID, profile_id: UUID, changes: dict[str, Any]
    ) -> DependentView:
        if "birth_date" in changes:  # only then: a child past 18 can still be edited (R10)
            self._check_age(changes["birth_date"])
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            await IdentityRepository(session).lock_user(user_id)
            profile = await self._owned(repo, user_id, profile_id)
            for name, value in changes.items():
                setattr(profile, name, value)
            await session.flush()
            return (await views(repo, [profile]))[0]

    async def _owned(
        self, repo: PlayerRepository, user_id: UUID, profile_id: UUID
    ) -> PlayerProfile:
        profile = await repo.dependent(user_id, profile_id)
        if profile is None:
            raise NotFoundError()
        return profile
```

`schemas.py`:

```python
class TrainerLinkOut(ResponseModel):
    trainer_id: UUID
    business_name: str
    source: LinkSource
    status: LinkStatus
    linked_at: datetime


class ChildLoginOut(ResponseModel):
    username: str
    is_active: bool


class DependentCreate(RequestModel):
    display_name: Name
    birth_date: date
    gender: Gender
    school: str | None = Field(default=None, max_length=200)
    jersey_number: str | None = Field(default=None, max_length=10)
    emergency_contact_name: str | None = Field(default=None, max_length=200)
    emergency_contact_phone: Phone | None = None
    trainer_ids: list[UUID] = Field(default_factory=list, max_length=20)


class DependentUpdate(RequestModel):
    display_name: Name | None = None
    birth_date: date | None = None
    gender: Gender | None = None
    school: str | None = Field(default=None, max_length=200)
    jersey_number: str | None = Field(default=None, max_length=10)
    emergency_contact_name: str | None = Field(default=None, max_length=200)
    emergency_contact_phone: Phone | None = None
    token_spend_requires_approval: bool | None = None

    @field_validator("display_name", "birth_date", "gender", "token_spend_requires_approval")
    @classmethod
    def not_null(cls, value: object) -> object:  # runs only for supplied fields
        if value is None:
            raise ValueError("Cannot be null")
        return value


class DependentResponse(ResponseModel):
    id: UUID
    display_name: str
    birth_date: date
    gender: Gender
    school: str | None
    jersey_number: str | None
    emergency_contact_name: str | None
    emergency_contact_phone: str | None
    token_spend_requires_approval: bool
    login: ChildLoginOut | None
    trainers: list[TrainerLinkOut]
```

`deps.py`:

```python
@dataclass(frozen=True)
class ParentScope:
    """An adult player acting on their own family."""

    user_id: UUID


async def parent_scope(
    principal: Annotated[Principal, Depends(require(Caller.PLAYER))],
) -> ParentScope:
    return ParentScope(principal.user_id)


ParentScopeDep = Annotated[ParentScope, Depends(parent_scope)]
```

`parent_routes.py`:

```python
router = APIRouter(prefix="/me/players", tags=["dependents"])


@router.get("", response_model=Page[DependentResponse],
            responses=error_responses(401, 403, 422, 429))
async def list_dependents(
    params: Annotated[PageParams, Query()], container: ContainerDep, scope: ParentScopeDep
) -> Page[DependentResponse]:
    page = await container.dependents.list_dependents(scope.user_id, **params.model_dump())
    return Page[DependentResponse].model_validate(page)


@router.post("", status_code=201, response_model=DependentResponse,
             responses=error_responses(401, 403, 404, 409, 422, 429))
async def create_dependent(
    payload: DependentCreate, container: ContainerDep, scope: ParentScopeDep,
    allow_duplicate: bool = False,
) -> DependentResponse:
    view = await container.dependents.create(
        scope.user_id, payload.model_dump(exclude={"trainer_ids"}), payload.trainer_ids,
        allow_duplicate=allow_duplicate,
    )
    return DependentResponse.model_validate(view)


@router.get("/{profile_id}", response_model=DependentResponse,
            responses=error_responses(401, 403, 404, 429))
async def get_dependent(
    profile_id: UUID, container: ContainerDep, scope: ParentScopeDep
) -> DependentResponse:
    return DependentResponse.model_validate(
        await container.dependents.get(scope.user_id, profile_id)
    )


@router.patch("/{profile_id}", response_model=DependentResponse,
              responses=error_responses(401, 403, 404, 422, 429))
async def update_dependent(
    profile_id: UUID, payload: DependentUpdate, container: ContainerDep, scope: ParentScopeDep
) -> DependentResponse:
    view = await container.dependents.update(
        scope.user_id, profile_id, payload.model_dump(exclude_unset=True)
    )
    return DependentResponse.model_validate(view)
```

**Step 3:** Run the tests. Expected: PASS. **Step 4:** Checks, then `git add app tests && git commit -m "feat(identity): dependent profiles"`

---

## Task 6: Trainer links, contexts, and dependent removal

**Files:** Create `app/services/ports/commitments.py`; modify `dependent_service.py`, `player_repo.py`, `parent_routes.py`, `me_routes.py`, `schemas.py`; test `tests/e2e/test_trainer_links.py`.

**Step 1: Failing tests** (helpers `parent`, `kid`, `PLAYERS` from Task 5)

```python
async def family(client, container):
    account, own, auth = await parent(client, container)
    trainer = await create_trainer(container)
    await link(container, trainer.id, own)
    child = await create_player_profile(container, account.id, dependent=True)
    return account, own, child, trainer, auth


async def test_adding_and_removing_a_trainer(client, container) -> None:
    _, _, child, trainer, auth = await family(client, container)
    url = f"{PLAYERS}/{child}/trainers"
    body = {"trainer_id": str(trainer.id)}

    assert (await client.post(url, json=body, headers=auth)).status_code == 201
    assert (await client.post(url, json=body, headers=auth)).status_code == 200
    for _ in range(2):
        assert (await client.delete(f"{url}/{trainer.id}", headers=auth)).status_code == 204
    links = (await client.get(f"{PLAYERS}/{child}", headers=auth)).json()["trainers"]
    assert [t["status"] for t in links] == ["inactive"]
    assert (await client.post(url, json=body, headers=auth)).status_code == 201

    stranger = {"trainer_id": str((await create_trainer(container)).id)}
    assert (await client.post(url, json=stranger, headers=auth)).status_code == 404
    _, _, other = await parent(client, container)
    assert (await client.delete(f"{url}/{trainer.id}", headers=other)).status_code == 404


async def test_future_commitments_block_removal(client, container) -> None:
    _, _, child, trainer, auth = await family(client, container)
    await link(container, trainer.id, child)
    rsvp = new_id()

    class Booked:
        async def blocking_rsvp_ids(self, trainer_id: UUID, profile_id: UUID) -> list[UUID]:
            return [rsvp]

    container.dependents = DependentService(container.db, container.clock, [Booked()])
    for url in (f"{PLAYERS}/{child}/trainers/{trainer.id}", f"{PLAYERS}/{child}"):
        response = await client.delete(url, headers=auth)
        assert response.status_code == 409
        assert response.json()["error"]["details"] == {"rsvp_ids": [str(rsvp)]}


async def test_removing_a_dependent_hides_it_and_ends_its_login(client, container) -> None:
    account, _, _, trainer, auth = await family(client, container)
    login = await create_user(container, Role.PLAYER, username=f"kid_{secrets.token_hex(4)}")
    child = await create_player_profile(container, account.id, login_id=login.id, dependent=True)
    await link(container, trainer.id, child)
    childs = await sign_in(client, login)

    assert (await client.delete(f"{PLAYERS}/{child}", headers=auth)).status_code == 204
    assert (await client.get(f"{PLAYERS}/{child}", headers=auth)).status_code == 404
    assert (await client.get("/api/v1/me", headers=childs)).status_code == 401


async def test_contexts_list_each_trainer_with_the_linked_profiles(client, container) -> None:
    _, own, child, trainer, auth = await family(client, container)
    await link(container, trainer.id, child)
    closed = await create_trainer(container, status=UserStatus.INACTIVE)
    await link(container, closed.id, own)

    items = (await client.get("/api/v1/me/contexts", headers=auth)).json()["items"]

    assert [c["trainer_id"] for c in items] == [str(trainer.id)]
    assert {p["id"] for p in items[0]["player_profiles"]} == {str(own), str(child)}
```

Expected: FAIL.

**Step 2: Implement**

`app/services/ports/commitments.py`:

```python
class CommitmentChecker(Protocol):
    """Implemented by domains that book players (Epic-02). None is registered yet."""

    async def blocking_rsvp_ids(self, trainer_id: UUID, player_profile_id: UUID) -> list[UUID]:
        """Future paid RSVPs. Runs inside the removal transaction."""
        ...
```

`player_repo.py`:

```python
    async def link_of(self, trainer_id: UUID, profile_id: UUID) -> TrainerPlayerLink | None:
        return await self._s.scalar(
            select(TrainerPlayerLink).where(
                TrainerPlayerLink.trainer_id == trainer_id,
                TrainerPlayerLink.player_profile_id == profile_id,
            )
        )

    def _context_filter(self, user_id: UUID, *, is_child: bool) -> list[ColumnElement[bool]]:
        mine = PlayerProfile.login_user_id if is_child else PlayerProfile.owner_user_id
        return [
            mine == user_id, PlayerProfile.deleted_at.is_(None),
            TrainerPlayerLink.status == LinkStatus.ACTIVE, User.status == UserStatus.ACTIVE,
        ]

    async def context_rows(
        self, user_id: UUID, *, is_child: bool, after: UUID | None, limit: int
    ) -> list[tuple[UUID, str]]:
        query = (
            select(TrainerProfile.user_id, TrainerProfile.business_name)
            .join(User, User.id == TrainerProfile.user_id)
            .join(TrainerPlayerLink, TrainerPlayerLink.trainer_id == TrainerProfile.user_id)
            .join(PlayerProfile, PlayerProfile.id == TrainerPlayerLink.player_profile_id)
            .where(*self._context_filter(user_id, is_child=is_child))
            .distinct()
        )
        if after is not None:
            query = query.where(TrainerProfile.user_id > after)
        rows = await self._s.execute(query.order_by(TrainerProfile.user_id).limit(limit + 1))
        return [(trainer_id, name) for trainer_id, name in rows.all()]

    async def context_profiles(
        self, user_id: UUID, trainer_ids: Collection[UUID], *, is_child: bool
    ) -> list[tuple[UUID, UUID, str]]:
        rows = await self._s.execute(
            select(TrainerPlayerLink.trainer_id, PlayerProfile.id, PlayerProfile.display_name)
            .join(PlayerProfile, PlayerProfile.id == TrainerPlayerLink.player_profile_id)
            .join(User, User.id == TrainerPlayerLink.trainer_id)
            .where(*self._context_filter(user_id, is_child=is_child),
                   TrainerPlayerLink.trainer_id.in_(trainer_ids))
            .order_by(PlayerProfile.id)
        )
        return [(t, p, name) for t, p, name in rows.all()]
```

`dependent_service.py`: the constructor becomes
`__init__(self, db, clock, commitment_checkers: Sequence[CommitmentChecker] = ())`, stored as `self._checkers`. Add:

```python
@dataclass(frozen=True)
class ProfileRef:
    id: UUID
    display_name: str


@dataclass(frozen=True)
class TrainerContext:
    trainer_id: UUID
    business_name: str
    player_profiles: list[ProfileRef]
    logo_url: str | None = None  # object storage arrives with the uploads slice

    # in DependentService:

    async def add_trainer(
        self, user_id: UUID, profile_id: UUID, trainer_id: UUID
    ) -> tuple[TrainerLinkView, bool]:
        """The flag says whether a link was created or reactivated."""
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            await IdentityRepository(session).lock_user(user_id)
            await self._owned(repo, user_id, profile_id)
            known = await repo.parent_links(user_id, trainer_id)
            if not known:
                raise NotFoundError()
            own = next((link for link, dependent in known if not dependent), None)
            created = await repo.upsert_link(
                trainer_id, profile_id,
                source=own.source if own else LinkSource.ADMIN,
                share_link_id=own.share_link_id if own else None,
            )
            view = next(
                link_view(link, name)
                for link, name in await repo.links_of([profile_id])
                if link.trainer_id == trainer_id
            )
            return view, created

    async def remove_trainer(self, user_id: UUID, profile_id: UUID, trainer_id: UUID) -> None:
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            await IdentityRepository(session).lock_user(user_id)
            await self._owned(repo, user_id, profile_id)
            link = await repo.link_of(trainer_id, profile_id)
            if link is None:
                raise NotFoundError()
            if link.status is LinkStatus.ACTIVE:
                await self._check_commitments([link])
                link.status = LinkStatus.INACTIVE

    async def remove(self, user_id: UUID, profile_id: UUID) -> None:
        """Hides the profile and ends its links and login. Not GDPR erasure."""
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            identity = IdentityRepository(session)
            await identity.lock_user(user_id)
            profile = await self._owned(repo, user_id, profile_id)
            active = [
                link for link, _ in await repo.links_of([profile_id])
                if link.status is LinkStatus.ACTIVE
            ]
            await self._check_commitments(active)
            for link in active:
                link.status = LinkStatus.INACTIVE
            profile.deleted_at = self._clock.now()
            if profile.login_user_id is not None:
                login = await identity.lock_user(profile.login_user_id)
                if login is not None:
                    login.status = UserStatus.INACTIVE
                    await identity.flush()
                    await identity.revoke_user_sessions(login.id, self._clock.now())

    async def _check_commitments(self, links: list[TrainerPlayerLink]) -> None:
        blocking = [
            str(rsvp_id)
            for link in links
            for checker in self._checkers
            for rsvp_id in await checker.blocking_rsvp_ids(link.trainer_id, link.player_profile_id)
        ]
        if blocking:
            raise ConflictError("ACTIVE_COMMITMENTS", "Cancel upcoming bookings first",
                                details={"rsvp_ids": blocking})

    async def contexts(
        self, user_id: UUID, *, is_child: bool, cursor: str | None, limit: int
    ) -> CursorPage[TrainerContext]:
        after = decode_cursor(cursor) if cursor else None
        async with self._db.transaction() as session:
            repo = PlayerRepository(session)
            rows = await repo.context_rows(user_id, is_child=is_child, after=after, limit=limit)
            page = paginate(rows, limit, lambda row: row[0])
            members: dict[UUID, list[ProfileRef]] = defaultdict(list)
            for trainer_id, profile_id, name in await repo.context_profiles(
                user_id, [t for t, _ in page.items], is_child=is_child
            ):
                members[trainer_id].append(ProfileRef(profile_id, name))
        items = [TrainerContext(t, name, members[t]) for t, name in page.items]
        return CursorPage(items, page.next_cursor, page.has_more)
```

`schemas.py`:

```python
class AddTrainerRequest(RequestModel):
    trainer_id: UUID


class ProfileRefOut(ResponseModel):
    id: UUID
    display_name: str


class TrainerContextOut(ResponseModel):
    trainer_id: UUID
    business_name: str
    logo_url: str | None
    player_profiles: list[ProfileRefOut]
```

`parent_routes.py`:

```python
@router.delete("/{profile_id}", status_code=204,
               responses=error_responses(401, 403, 404, 409, 429))
async def remove_dependent(
    profile_id: UUID, container: ContainerDep, scope: ParentScopeDep
) -> None:
    await container.dependents.remove(scope.user_id, profile_id)


@router.post("/{profile_id}/trainers", status_code=201, response_model=TrainerLinkOut,
             responses={200: {"model": TrainerLinkOut},
                        **error_responses(401, 403, 404, 422, 429)})
async def add_trainer(
    profile_id: UUID, payload: AddTrainerRequest, response: Response,
    container: ContainerDep, scope: ParentScopeDep,
) -> TrainerLinkOut:
    view, created = await container.dependents.add_trainer(
        scope.user_id, profile_id, payload.trainer_id
    )
    if not created:
        response.status_code = 200
    return TrainerLinkOut.model_validate(view)


@router.delete("/{profile_id}/trainers/{trainer_id}", status_code=204,
               responses=error_responses(401, 403, 404, 409, 429))
async def remove_trainer(
    profile_id: UUID, trainer_id: UUID, container: ContainerDep, scope: ParentScopeDep
) -> None:
    await container.dependents.remove_trainer(scope.user_id, profile_id, trainer_id)
```

`me_routes.py`:

```python
@router.get("/contexts", response_model=Page[TrainerContextOut],
            responses=error_responses(401, 403, 422, 429))
async def list_contexts(
    params: Annotated[PageParams, Query()],
    container: ContainerDep,
    principal: Annotated[Principal, Depends(require(Caller.PLAYER, Caller.CHILD))],
) -> Page[TrainerContextOut]:
    page = await container.dependents.contexts(
        principal.user_id, is_child=principal.is_child, **params.model_dump()
    )
    return Page[TrainerContextOut].model_validate(page)
```

**Step 3:** Run the tests. Expected: PASS. **Step 4:** Checks, then `git add app tests && git commit -m "feat(identity): child trainer links, contexts, dependent removal"`

---

## Task 7: Specs, settings doc, final verification

**Files:** Modify `specs/api-designer-spec.md`, `specs/architect-architecture.md`, `DEVELOPMENT.md`.

1. API spec, register: add `403 FORBIDDEN` for trainer and super admin tokens; a used coach link is `404` even for its user. Parent endpoints: `login` is `null` until slice 7. Mark A2 and A4 with the defaults D3 and D1, and keep "needs confirmation" on those still unanswered.
2. Architecture, Epic-01 section: Epic-02 must register a `CommitmentChecker` (port in `app/services/ports/commitments.py`); registration events `send_welcome_email` and `notify_parent_share_link_blocked` carry ids only.
3. `DEVELOPMENT.md`: add `UMS_REGISTER_LIMIT_PER_IP` (default `60/hour`) under Settings.
4. Verify:

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy app tests scripts
PYTHONUTF8=1 uv run lint-imports
uv run pytest --cov --cov-fail-under=85
uv run pip-audit
```

Expected: all pass, 5 contracts kept.

5. `git add specs DEVELOPMENT.md && git commit -m "docs: slice 5 and 6 spec updates"`

---

## Not in this plan

- Child login creation (`PUT/DELETE /me/players/{id}/login`), approvals: slice 7.
- Availability: slice 8. `logo_url`, uploads, branding: slice 9.
- Coach list and deactivate endpoints (FR-205), camp conversion (`submission_token`).
- 200-registration and latency load tests (NFR-004, NFR-005): slice 13.
- FR-104's booking check stays unverified against real bookings until Epic-02.
