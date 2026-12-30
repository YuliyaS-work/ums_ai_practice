# Architecture

System design for the training-platform backend. This file records placement, cross-epic mechanisms,
and resolutions where the epics disagree. It does **not** restate requirements:

- Stack, layering, API, testing rules: [00_Backend_Conventions.md](../Task/Epics/00_Backend_Conventions.md) ("Conventions")
- Tables, endpoints, acceptance criteria: the epic files in [Task/Epics/](../Task/Epics/README.md)
- Delivery order: [Epic_Areas_Plan_Python.md](../Task/Epics/Epic_Areas_Plan_Python.md) ("Plan")

Where this file and an epic conflict, **this file wins** for the items listed under any
"Conflict resolutions" heading; everything else in the epics stands.

---

### [TASK-001] System Baseline and Phase 0 Foundation (2026-12-29)

**Pattern:** modular monolith. One FastAPI codebase, one PostgreSQL database, layered
route → service → repository, deployed as separate API and worker processes.

**Why not a service per epic:** RSVP + token debit, submission + payment, and audit + audited change
each need one transaction. Splitting them would require distributed transactions.

#### 1. Runtime topology

| Process | Runs | Scaling |
|:---|:---|:---|
| `api` | gunicorn + uvicorn workers | Horizontal, stateless |
| `worker-critical` | Outbox relay, Stripe webhooks, refunds, seat sweepers | 2+ replicas |
| `worker-default` | Email, broadcasts, rollups, reconciliation, enrichment | Horizontal |

- PostgreSQL holds all domain state. Redis holds the queue, caches, and rate-limit counters only.
- Two queues exist so a 1 000-recipient broadcast cannot delay a payment webhook.
- API and workers share one composition root, so a route and a job run the same service code.

#### 2. Module placement

```
app/
  main.py  worker.py  cli.py  # entrypoints; cli.py holds one-off operator commands
  bootstrap.py                # composition root: binds Protocols to implementations
  core/                       # config security errors logging clock ids pagination
                              # rate_limit idempotency tenancy money
  db/                         # engine, unit_of_work, base, outbox, alembic/
  models/  repositories/      # one module per domain
  services/                   # business rules
  services/ports/             # Protocols + frozen dataclass DTOs shared across domains
  integrations/               # stripe_gateway  email  object_storage  youtube
  jobs/                       # thin wrappers over services + cron registry
  api/deps.py
  api/v1/<domain>/            # routes + schemas
```

| Domain | Epic | Services (names per Plan §2) |
|:---|:---:|:---|
| `identity` | 01 | auth, user, sharelink, availability, approval, impersonation |
| `events` | 02 | event, rsvp, attendance |
| `crm` | 03 | crm, segmentation, metrics |
| `content` | 04 | content, playlist, progress |
| `payments` | 05 | payment, token, entitlement, webhook |
| `marketing` | 06 | referral, coupon |
| `admin` | 07 | audit, feature_flag, platform_metrics |
| `forms` | 08 | form, submission, form_schema_compiler |

Placement decisions:

- **`api/v1/` is organised by domain** (Conventions §2), not by audience (Plan §2). A domain serving
  several audiences splits its routes into `trainer_routes.py`, `player_routes.py`, `admin_routes.py`.
  URLs are unaffected.
- **`stripe_gateway.py` moves to `integrations/`.** It stays the only module importing the Stripe SDK.
- Each integration is a Protocol in `services/ports/` with one adapter and one test fake.

**Dependency rules**, enforced in CI by `import-linter`:

| Rule | |
|:---|:---|
| `api`, `jobs` → `services` → `repositories` → `models` | Allowed |
| `services` → `services/ports` → another domain | Allowed; the only cross-domain path |
| `services` → `api`, `fastapi`, `integrations` | Forbidden |
| `repositories` → `services`, or another domain's repository | Forbidden |
| Any module except `integrations/stripe_gateway` → `stripe` | Forbidden |

Exception: Epic-03 read models may join other domains' tables read-only in `crm` repositories. Its
single-statement query targets cannot be met through service calls.

#### 3. Breaking cross-domain cycles

Events needs Payments to charge; Payments needs Events when a webhook settles. Direct imports would
cycle. Payments therefore owns two registries, populated in `bootstrap.py`:

| Registry | Keyed by | Implemented by |
|:---|:---|:---|
| `SettlementHandler` (`on_succeeded`, `on_failed`) | `transactions.kind` | events, content, tokens, subscriptions, forms |
| `ApprovalExecutor` (`execute`), owned by identity | `purchase_approvals.subject_type` | events, content, tokens |

Adding a purchasable thing means registering a handler, not editing Payments.

**`ApprovalExecutor.execute` does database work only:** it runs inside the approval transaction, so it
cannot call Stripe, and `checkout_url` stays `null` until a purchase can start a payment after the
commit. A purchasing domain calls `ApprovalService.request` when a child buys, and adds its executor to
`ApprovalService.executors` in `app/bootstrap.py`. **Epic-02 and Epic-05 must do both.** None is
registered yet, so approve answers `503`.

#### 4. Transactions and side effects

**Unit of work**

- The outermost service call (from a route or job) opens and commits the transaction. Services it
  calls join the same session and never commit.
- **Never commit in a FastAPI `yield` dependency.** Since FastAPI 0.118 its exit code runs *after* the
  response is sent, so a failed commit would follow a `201`. Dependencies only provide and close.
- One `AsyncSession` per task, `expire_on_commit=False`. Never share a session across `asyncio.gather`.
- **No network call inside a database transaction.** Applies to Stripe, S3, email, and YouTube.
- Expected constraint conflicts are caught inside a savepoint (`begin_nested`) when the outer
  transaction must continue.

**Transactional outbox** (addition to the epics)

Enqueueing after commit loses the job if the process dies in between. For `process_event_cancellation`
that means nobody is refunded, and no cron job would notice.

- Table `outbox_jobs`: `id`, `queue`, `job_name`, `payload` (ids only), `dedup_key` unique nullable,
  `available_at`, `dispatched_at`, `attempts`.
- Services insert a row in the same transaction as the change. The relay claims rows with
  `FOR UPDATE SKIP LOCKED`, enqueues, and marks them dispatched.
- The queue job id is the outbox row id. Do not use business keys as job ids for repeatable work such
  as `refresh_player_engagement`: ARQ drops an enqueue whose id is still running or has a retained
  result, which would lose a refresh.
- Delivery is at-least-once. Every job re-reads state and guards its own effect.

**Lock order** (prevents deadlocks; every multi-row transaction follows it)

`approval → event or form → rsvp or submission → coupon → subscription → referral → assist counter → token balance`

Identity rows are locked before all of these; their own order is in
[Epic-01 section 3](#3-transactions-and-locks).

RSVP cancellation must also lock the event row **before** touching the RSVP. Updating the RSVP first
can deadlock against a concurrent rebooking by the same player.

**Idempotency**

- A service-level guard, not middleware, because it must know the principal and the outcome.
- Claim: insert the key with `response_status = NULL` in its own short transaction, then execute, then
  store the response.
- Same key with a different `request_hash` ⇒ `409`. Key still in progress ⇒ `409` with `Retry-After`.
- A stale claim may be retaken. That is safe because domain keys (`rsvp:{id}:debit`) still block a
  second effect.
- Rows are purged after 48 hours, since stored responses may contain personal data.

#### 5. Payment and capacity flow

Token and USD payments differ because only USD involves a network call.

| Method | Flow |
|:---|:---|
| Free, tokens, subscription, coupon to zero | One transaction: reserve seat, insert RSVP, debit if needed, commit. Failure rolls everything back |
| USD | Three steps, below |

```
1. TX1     reserve seat + consume coupon + INSERT rsvp (settlement pending, hold_expires_at)
           + INSERT transaction (pending)
2. no TX   create Stripe Checkout Session, idempotency key txn:{id}
              failure → compensate: release seat and coupon, 502
           return 201 with checkout_url
3. webhook SettlementHandler → settled, or compensate
```

**Releasing a hold safely.** Stripe Checkout sessions live 30 minutes at minimum, but the RSVP sweeper
runs at 15. Releasing the seat alone would let a customer pay for a seat already given away.
`sweep_unpaid_rsvps` and `expire_pending_submissions` must therefore:

1. Call Stripe's *expire session* endpoint.
2. On success, release the seat.
3. If the session is already complete, process it as a settlement and keep the seat.

**Backstop:** a payment that succeeds for a released hold is refunded automatically with reason
`failed_fulfilment`.

**Required schema additions**

| Table | Column | Why |
|:---|:---|:---|
| `rsvps` | `settlement_status` (`not_required`/`pending`/`settled`/`released`), `hold_expires_at` | See resolution R3 |
| `rsvps` | `full_refund_until` nullable | Stores the 48 h window after a price increase (US-02.14) |
| `coupons` | `inactive_reason` (`manual`/`exhausted`) | Releasing a use may reactivate an exhausted coupon, never one the trainer switched off |
| `coupon_redemptions` | `released_at` nullable | Excludes compensated redemptions from analytics |

#### 6. Tenancy and authorization

`api/deps.py` resolves one typed scope per request. Services accept a scope, never a raw client id.

| Scope | Tenant comes from |
|:---|:---|
| `TrainerScope` | Token |
| `CoachScope` | Token, plus confirmed assignments for player data. Needs an active association with an active trainer |
| `PlayerScope` | `?trainer_id=` as a *selector*, verified against active `trainer_player_links` on each request |
| `SuperAdminScope` | Explicit per route; carries no tenant |

- Player tokens carry no `trainer_id` claim, because a player may have many trainers. For a child the
  selector is verified against that one player profile.
- A coach whose trainer's account is not active has no tenant: `CoachScope` answers `404`, as
  `PlayerScope` does, and `GET /me` returns a null `trainer_id`. The coach can still sign in, and the
  association is unchanged, so access returns when the trainer is reactivated.
- User status and impersonation-session validity are read from PostgreSQL on each request in one
  query, so deactivation takes effect immediately.
- Tenant-scoped repositories require `trainer_id` and offer no bare `get(id)`.
- Public content (Epic-04) is the only non-admin cross-tenant read. It lives in a separate
  `PublicLibraryRepository`, so the relaxation cannot spread.
- **PostgreSQL row-level security: not in MVP.** Public content, multi-tenant players, and admin reads
  would each need policy exceptions. The guard is required parameters plus an architecture test that
  enumerates routes. Revisit if direct SQL access is ever granted.

#### 7. Core entity relationships

Columns are defined in each epic's domain-model section.

- `User` 1–1 `Profile`; 1–0..1 `TrainerProfile`; 1–N `CoachProfile` (one active)
- `User` 1–N `PlayerProfile` (self and dependents)
- `TrainerProfile` N–M `PlayerProfile` through `trainer_player_links`, **the tenancy join**
- `Event` 1–N `Rsvp`, `CoachAssignment`, `AttendanceRecord`
- `Playlist` N–M `ContentItem` through ordered `playlist_items`
- `(owner User, Trainer)` 1–1 `TokenBalance`, 1–N `TokenLedgerEntry`
- `Transaction` 1–N `Refund`, 1–0..1 `Rsvp`, `Entitlement`, or `FormSubmission`
- `Form` 1–N `FormSubmission` 0..1–1 `User` (conversion)

Foreign keys are `ON DELETE RESTRICT`. Ids are UUIDv7 generated in `core/ids.py`: neither
PostgreSQL 16 nor Python 3.12 provides a generator, so Phase 0 adds `uuid-utils`.

#### 8. Conflict resolutions

| # | Conflict | Decision |
|:---:|:---|:---|
| R1 | Epic-02 §10 puts every paid RSVP through reserve, commit, charge. Conventions §6 and US-05.03 want the token debit and RSVP in one transaction | One transaction for tokens; Epic-02 ordering for USD only |
| R2 | Epic-02 charges by PaymentIntent, Epic-05 by Checkout Session | Checkout Session |
| R3 | The sweeper cancels RSVPs with a null `payment_transaction_id`. Token and subscription RSVPs have no `transactions` row, so **valid bookings would be cancelled** | Sweep on `settlement_status = 'pending'` and `hold_expires_at` |
| R4 | Epic-06 charges inside the coupon transaction, which for USD spans a Stripe call | Consume the coupon in TX1; release it on compensation |
| R5 | Impersonation: Epic-07 §7 and §10 define `actor_user_id` in opposite ways | `actor_user_id` is the admin; `impersonated_user_id` is the target |
| R6 | Conventions and Epic-01 audit every impersonated request, Epic-07 only mutations | Audit every request |
| R7 | Subscription daily limit: Epic-02 counts per *event* date, Epic-05 stores the *booking* date | Count RSVPs per event date under a subscription row lock; drop `advance_bookings_used_on` |
| R8 | Stripe columns on `trainer_profiles` (Epic-01) or `stripe_accounts` (Epic-05) | `stripe_accounts` |
| R9 | `coach_profiles` uses `user_id` as primary key but keeps history rows per user | Surrogate `id`, plus the missing `is_active` column |
| R10 | Dependent age enforced by a `CHECK` | Enforce in the service with `Clock`. A time-dependent `CHECK` would block edits and restores once a child turns 19 |
| R11 | `COUNT(*) OVER ()` with a keyset cursor counts only the remaining rows | Count in a CTE before applying the cursor; still one statement |
| R12 | Public submit limit: 20/h/IP (Conventions) or 5/h/IP (Epic-08) | 5/h/IP and 20/h/form |
| R13 | Conversion parameter: `camp_submission_id` or `submission_token` | `submission_token`; an id alone proves nothing |

**Gaps filled**

- `one_time_tokens` (hashed, typed, single-use) covers email verification, password reset, trainer
  setup, and email change. Epic-01 references these tokens but defines no table.
- `audit_log` primary key is `(id, occurred_at)`; PostgreSQL requires the partition key in it.
- Availability overlap needs the `btree_gist` extension and a custom `timerange` type.
- `player_profiles` lacks the `team` and `club` columns that US-03.02 searches.
- `player_profiles.search_text` is an ordinary column maintained by job. A generated column cannot
  read the parent's name from another table.
- `content_daily_stats` is used by US-04.11 but undefined; Epic-04 design must specify it.

#### 9. Security

- [x] **Authentication:** Conventions §4. Argon2 runs in a bounded thread pool: at 64 MiB per hash,
      unbounded logins would exhaust memory and block the event loop.
- [x] **Authorization:** role dependency at the route, ownership in the service, `404` across tenants.
- [x] **Input validation:** Pydantic with `extra="forbid"`; whitelisted type map for dynamic forms.
- [x] **Rate limiting:** Redis. If Redis is down, login and public writes fail closed; the rest fail open.
      `POST /auth/refresh` is the exception and fails open: failing closed would end every session
      during a Redis outage, and the endpoint needs an unguessable single-use token.
- [x] **Audit:** written in the same transaction as the change.
- [x] **Append-only tables:** separate `migrator`, `app`, and `retention` database roles, plus triggers
      on `audit_log` and `token_ledger`.
- [x] **Card data:** never received; all card entry is Stripe-hosted.
- [x] **Encryption:** TLS in transit; volume and bucket encryption at rest, set by deployment.
- [x] **GDPR erasure:** each domain registers a `PersonalDataEraser`; `user_service` runs all of them in
      one transaction. Epic-01 lists only identity tables, but the email also appears in
      `form_submissions`, `share_links.target_email`, `webhook_events.payload`, and stored idempotent
      responses.

#### 10. Scalability

- [x] **Indexing:** as defined per epic. Query-count and `EXPLAIN` tests guard the hot paths.
- [x] **Caching:** feature flags 60 s, dashboards 5 min, branding 5 min, public forms 30 s. A cache
      failure falls back to PostgreSQL.
- [x] **Aggregates:** dashboards and segmentation read rollup tables, never history.
- [x] **Async work:** all email, webhook processing, enrichment, and rollups.
- [x] **Horizontal scaling:** the API is stateless. Keep
      `processes × (pool_size + max_overflow)` below PostgreSQL `max_connections`.
- [x] **Contention point:** one hot event serialises on its row lock. Transactions there stay short
      because no network call happens inside them.

#### 11. Technology notes

| Choice | Decision |
|:---|:---|
| ARQ | Keep, as Conventions specify, but behind a `JobQueue` Protocol. ARQ is in **maintenance-only mode** and pins `redis<6`. The outbox and Protocol limit a later swap to `worker.py` and one adapter |
| Stripe SDK | `StripeClient` with its async HTTP client, which rejects accidental synchronous calls |
| boto3 | Any S3 call goes to a thread, presigning too: it can renew role credentials over the network. The application does not start without credentials |
| `import-linter` | New dev dependency for section 2 rules |

#### 12. Phase 0 scope

Build in this order; no user stories land here.

1. `uv` project, ruff, mypy, pytest tiers, CI, compose file with PostgreSQL and Redis
2. `core/`: config, errors and handler, logging with redaction, clock, ids, pagination, money
3. `db/`: engine, unit of work, base, Alembic, database roles, required extensions
4. `outbox_jobs`, relay, `JobQueue`, and both worker queues
5. `idempotency_keys` and its guard; rate limiter
6. `bootstrap.py`, the import contracts, and a health endpoint as the walking skeleton

`AuditService` and `FeatureFlagService` follow in Phase 1A with Epic-01.

#### 13. Needs product confirmation

The stated default is used until answered. Plan §7 decisions 1–4 also remain unconfirmed.

| # | Question | Default |
|:---:|:---|:---|
| P1 | Is the subscription limit one advance booking per event date, or per day of booking? (R7) | Per event date |
| P2 | Automatically refund a payment that lands after its hold was released, including camps, where refunds are otherwise manual? | Yes |
| P3 | Several jobs say "email + in-app", but no notification store exists and messaging is post-MVP | Email only |
| P4 | Do coupons apply to token payments? Epic-06 defines cents only | No; USD only |

---

### [TASK-001] Epic-01 Identity: Accounts, Skill Level, Libraries (2026-12-29)

Extends the baseline above. Flows, endpoints, account rules, and error codes are in the approved
[Epic-01 design](../tasks/TASK-001/brainstorm-design.md) and are not repeated here. This section records
the structural decisions, their reasons, and what they mean for other epics.

**Placement:** the `identity` domain, plus `AuditService` and `FeatureFlagService` in `admin`.
Impersonation is its own service in `identity`, because it issues tokens and ends sessions. The first
super admin is created by a command in `app/cli.py`, which calls `user_service` like any other entrypoint.

#### 1. Accounts

| Decision | Reason |
|:---|:---|
| One `users` table; `email` optional, `username` optional and unique | Child logins need no email, and sessions, status, and audit work the same for every account |
| One login field. A value containing `@` is looked up as an email, otherwise as a username | Usernames cannot contain `@`, so the two never collide |
| One role per user. A coach who also plays has two accounts | Several roles would change the token, the scopes, and every later epic |
| "Child account" is derived from `player_profiles.login_user_id`, never stored in the token or on `users` | One source of truth. The column needs a unique index: one login per profile, one profile per login |

**Database constraints**

- `CHECK (email IS NOT NULL OR username IS NOT NULL)`
- `CHECK (role = 'player' OR email IS NOT NULL)`
- "Adult players have an email" and "only children have a username" depend on another table, so
  `user_service` enforces them.

**Consequences to implement**

- **Per-request user check** (baseline section 6): the same single query also returns
  `must_change_password` and whether the user is a child.
- **Removing a child's login** sets that user to `inactive`, revokes its sessions, and **keeps**
  `login_user_id`. Clearing the column would turn the child's user into an unrestricted player.
  Creating the login again reactivates the same user.
- **Erasing a child** clears the username, so the row takes the epic's `erased+<uuid>@invalid` email to
  satisfy the first constraint.
- **Code that sends email** must handle a user without an address. For a child, it goes to the parent.
- **`PlayerScope`** also requires the trainer's account to be active. This hides a deactivated
  trainer's organisation without changing its player links.

#### 2. Skill level

`skill_level` belongs to `trainer_player_links`, not `player_profiles`. It is one trainer's opinion of a
player, so it is tenant data and follows the tenancy join.

- **Type:** nullable `text`, unused until the values are decided (Q-01.01). A later migration converts it
  safely, because every row is still null.
- **Writes:** only through an identity Protocol taking a `TrainerScope`. Epic-01 exposes no endpoint;
  Epic-03's `PATCH` is the first caller.
- **Lifetime:** kept when a link is deactivated, so it returns if the link is reactivated.

| Affected epic | Required change |
|:---|:---|
| 02 Events | Eligibility uses the link of the event's trainer |
| 03 CRM | Filter on the already joined link; no extra join. The super admin list shows one level per trainer link, not per player |
| 04 Content | Targeting uses the link of the selected trainer |

#### 3. Transactions and locks

Identity lock order, taken before the baseline order:

`coach share link → active super admins (by id) → user → profiles and links`

- The super admin rows are locked only when deactivating or erasing a super admin. Without that lock,
  two parallel requests could each see the other admin as remaining.
- Exception: the static ShareLink counter is updated **last**, to hold its hot row briefly.
- Refresh token reuse: the service commits the revocation and audit row, then raises the error. Raising
  inside the unit of work would roll the revocation back. Only a replay that revokes something is
  audited.
- Login locks the user row and refuses if `password_hash` changed after it was verified. A password
  change must update that row before it revokes sessions, in one transaction.

**Registries**, following baseline section 3. Identity owns both, so it never imports a later epic:

| Registry | Used for | Implemented by |
|:---|:---|:---|
| `PersonalDataEraser` | Erasure (baseline section 9) | every domain holding personal data |
| `CommitmentChecker` | Refusing erasure, or removal of a child's trainer, while paid events are ahead | events; a test fake until Epic-02 |

**Epic-02 must register a `CommitmentChecker`** (port in `app/services/ports/commitments.py`, passed to
`DependentService` in `app/bootstrap.py`). Until then removing a dependent or its trainer link always
succeeds.

**Registration jobs:** `send_welcome_email` and `notify_parent_share_link_blocked` carry ids only.

**File deletion after erasure:** the transaction clears the file keys, so the job cannot re-read them.
Its outbox payload carries the object keys, an exception to "ids only". Object keys must therefore be
random and contain no personal data.

**Availability** (`availability_windows`)

- `subject_id` is `player_profiles.id` or `coach_profiles.id`, by `subject_type`. A coach's week belongs
  to the association with one trainer: it does not follow the coach, and returns with the coach.
- Epic-02 calls `check_conflict` in `availability_service.py`. An event conflicts unless it lies fully
  inside available windows of its day and touches no unavailable one. No windows, or an event crossing
  midnight, is a conflict.
- Named timezones need the `tzdata` package on Windows. It is a dependency (TASK-001 slice 9).

#### 4. Libraries

Versions checked on PyPI and behaviour checked in the package source on 2026-12-29.

| Need | Choice | Wrapped by | Rejected |
|:---|:---|:---|:---|
| Password strength | `zxcvbn` 4.5.0, score at least 3 | `core/security` | Breached-password list: a second check with data to maintain |
| Rate limiting | `limits` 5.8.0, fixed window | `core/rate_limit` | Own Redis scripts: more code to test |
| UUIDv7 | `uuid-utils` 1.3.0 | `core/ids` | Own generator: ordering within a millisecond is easy to get wrong |

Each library is imported only by its wrapper, enforced by `import-linter`.

**Usage constraints**

- **`limits`: use `implementation="redispy"`.** The default is `coredis`, but the redis-py option works
  with the `redis` 5.x that ARQ already installs. Require `redis>=5.2,<6` and do not install the
  `async-redis` extra. This **replaces** the design document's note about a second Redis client.
- **`zxcvbn` is not thread-safe.** Each call writes the user's own inputs into a module-level dictionary.
  Run it in a dedicated single-thread executor, not in the Argon2 pool.
- **`zxcvbn` raises an error above 72 characters.** Score the first 72 and accept longer passwords, up to
  a schema limit of 128. Measured cost is 6 to 26 ms per call.
- **`uuid-utils`: import from `uuid_utils.compat`.** It returns standard `uuid.UUID` objects; the main
  module returns its own type.

#### 5. Security

- [x] **Login limits** apply to the submitted identifier, email or username, and to the IP.
- [x] **One-time tokens** are created by the job that emails them, because only the hash is stored.
      Job payloads carry `user_id` only, which replaces the token ids in Epic-01 section 12. The link
      puts the token in the URL fragment, so it reaches no server log.
- [x] **Client hashes** (IP, user agent) use a key derived from the JWT secret, never the secret
      itself, which would let a stored hash serve as a token signature.
- [x] **Hash cost changes:** login rehashes a password stored with other settings. Accounts that have
      not signed in since a change differ in login timing, so tune the cost before real accounts exist.
- [x] **Registration limit** is a setting, not a constant. The default is 60/hour per IP.
- [x] **Erasure hash:** HMAC with its own secret, separate from the JWT key. Changing or losing the
      secret makes earlier hashes unmatchable, so it is not rotated with other keys.
- [x] **Logos** accept PNG and WebP only, so no SVG sanitiser is needed.
- [x] **Uploads:** the client writes to a signed URL under `uploads/`. Confirm copies the object to a
      new `avatars/` key and checks the copy, so the signed URL cannot change what was checked, and the
      file's first bytes must match its content type. The local S3 server is versitygw. A confirm that
      fails after the copy queues the copy's deletion. A periodic job must also delete `avatars/`
      objects that no row refers to (crashes, long storage outages): slice 12 at the latest.
- [x] **Photo metadata:** kept as uploaded. It must be removed before anyone except the owner and the
      parent can see avatars.
- [x] **Personal data consent:** legal asked for consent to storing personal data, given once at
      self-registration (players, parents, coaches) and not withdrawable. Only its time is stored, in
      `users.personal_data_consent_at`; there are no text versions. Trainers are not asked. Accounts
      created earlier or by another route have no value. The front end links the privacy policy.
- [x] **Child data:** see the design's open questions. Child login must not be released before legal
      review of consent. Whether the consent above satisfies that review is not yet confirmed.

#### 6. Scalability

- [x] **Indexes:** unique on `username` and on `login_user_id`. No index on `skill_level` yet; Epic-03
      decides once its queries exist.
- [x] **Password hashing** is the limit on login and registration throughput. It is benchmarked in the
      first slice and must not be weakened to meet a target.

#### 7. Conflict resolutions

Continues the baseline table.

| # | Conflict | Decision |
|:---:|:---|:---|
| R14 | Epic-01 stores `skill_level` on `player_profiles`; Epics 02, 03, and 04 read it as a player attribute | `trainer_player_links` (section 2) |
| R15 | Epic-01 requires `users.email` | Optional, under the constraints in section 1 |
| R16 | US-01.06 puts `trainer_id` in child tokens | No claim; the `?trainer_id=` selector applies |
| R17 | Epic-01 §7 stores a plain SHA-256 of an erased email | HMAC; a plain hash can be reversed by guessing |
| R18 | US-01.14 allows SVG logos | PNG and WebP only |
| R19 | Epic-01 §10 combines a breached-password list with a `zxcvbn` score | Score only |
| R20 | Conventions §9 and Epic-04 name `bleach`, which is no longer maintained | Do not add it. Epic-04 picks a replacement, such as `nh3` |
| R21 | Epic-01 (US-01.05, approval flow, job table) enqueues `notify_child_decision` | Not built: no job, no email about the decision. A child has no address, and the parent made the decision |

#### 8. Needs product confirmation

Other open questions are in the design document. This one follows from R14:

| # | Question | Default |
|:---:|:---|:---|
| P5 | May an unrated player join an event restricted by skill level? Every new player starts unrated with each trainer | No, unless explicitly invited |
