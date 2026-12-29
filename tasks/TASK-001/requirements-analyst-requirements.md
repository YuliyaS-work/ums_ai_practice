# Epic-01 User Management & Authentication Requirements

## Overview

The identity and access foundation: authentication, roles, tenant isolation, profiles, ShareLinks,
availability, impersonation, and GDPR erasure. Every other epic depends on it.

The scope also includes `AuditService` and `FeatureFlagService`, which the delivery plan assigns to
this phase. Their admin endpoints and dashboards stay in Epic-07.

**Prerequisite:** Phase 0 (architecture §12) must exist first. The repository has no application code yet.

## Source

| Short name | Document | Role |
|:---|:---|:---|
| Epic | [Epic-01](../../Task/Epics/Epic-01_User_Management_Authentication_SPEC.md) | Full acceptance criteria, tables, endpoints |
| Conventions | [00_Backend_Conventions](../../Task/Epics/00_Backend_Conventions.md) | Stack, API, testing, security rules |
| Architecture | [architect-architecture](../../specs/architect-architecture.md) | Its §8 resolutions (R1-R13) override the epic |
| Epic-07 | [Epic-07](../../Task/Epics/Epic-07_Super_Admin_System_Management_SPEC.md) | Audit and feature flag contracts |

This document summarises and maps the requirements. The linked acceptance criteria remain
authoritative, except where architecture §8 or a gap below says otherwise.

## Functional Requirements

"Gaps" refers to the Gap Analysis at the end.

### Platform and authentication

1. **FR-001: Login, refresh, logout** (Epic §3, §10, §11)
   - Acceptance: every login failure returns the same `401 INVALID_CREDENTIALS` in constant time.
     Refresh tokens rotate on each use. Reusing a consumed token revokes the family, writes an audit
     row, and returns `401 REFRESH_REUSE_DETECTED`. Logout revokes the family.
   - Priority: High
2. **FR-002: Password reset, email verification, forced password change** (Epic §3)
   - Acceptance: reset request always returns `202`. Reset tokens last 1 h, verification and setup
     tokens 24 h, all single-use. Provisioned trainers must change their password at first login.
   - Priority: High. Gaps: G-05, G-06, G-08
3. **FR-003: Authorization and tenant scope** (Epic §6, Conventions §3-4)
   - Acceptance: role checks are route dependencies. A disallowed role gets `403`; another tenant's
     id gets `404`. Super admin bypass is marked per route.
   - Priority: High. Gaps: G-01, G-09
4. **FR-004: Rate limiting** (Conventions §4)
   - Acceptance: exceeding a limit returns `429` with `Retry-After`.
   - Priority: High
5. **FR-005: `AuditService`** (Epic-07 §5, §7, §10)
   - Acceptance: the row commits or rolls back with the change it records. `UPDATE` and `DELETE` are
     rejected by the database. No personal data in `details`.
   - Priority: High
6. **FR-006: `FeatureFlagService`** (Epic-07 §5, §7, §11)
   - Acceptance: a missing row means enabled. Reads are cached for 60 s.
   - Priority: Medium

### User stories

| ID | Story | Acceptance summary | Priority | Gaps |
|:---|:---|:---|:---:|:---|
| FR-101 | US-01.01 Provision trainer | One transaction for all three rows; invite queued; duplicate email or slug ⇒ `409`; audited | High | G-05 |
| FR-102 | US-01.02 Register via ShareLink | Account, profile, and trainer link created together; any invalid code ⇒ the same `404`; 20 parallel uses of a coach link ⇒ exactly 1 success | High | G-03, G-04, G-07, G-08 |
| FR-103 | US-01.03 Create dependent | Age 1-18; duplicate ⇒ `409` unless allowed; only trainers linked to the parent | High | G-15 |
| FR-104 | US-01.04 Manage child's trainers | Adding is idempotent; removal deactivates; future paid RSVP ⇒ `409` | High | G-16 |
| FR-105 | US-01.05 Parent approval | Child purchase ⇒ `202`, never a charge; expires at 48 h; repeated approval ⇒ one charge | High | G-16 |
| FR-106 | US-01.06 Child login | Restricted permissions; ShareLink use ⇒ `403` and parent notified | High | G-01, G-02 |
| FR-107 | US-01.07 Impersonation | At most 60 min; never a super admin; no admin routes; every request audited | High | G-10 |
| FR-108 | US-01.08 Invite coach | Single-use, 7 days; email must match; coach already active elsewhere ⇒ `409` | High | G-03 |
| FR-109 | US-01.09 Player availability | Full weekly replacement; overlap ⇒ `422`; visible to linked trainers only | Medium | G-05 |
| FR-110 | US-01.10 Coach availability | Same contract; `check_conflict` correct at minute boundaries | Medium | G-05, G-09 |
| FR-111 | US-01.11 Edit own profile | Role, status, email not patchable; avatar at most 5 MB, two-phase upload | Medium | G-05 |
| FR-112 | US-01.12 Deactivate / reactivate | Existing tokens stop working on the next request; history untouched; audited | High | - |
| FR-113 | US-01.13 GDPR erasure | Anonymised in place, dependents included; original email found nowhere | High | G-11, G-12 |
| FR-114 | US-01.14 Portal branding | Valid hex colours; logo at most 2 MB; SVG sanitised; public endpoint cached 5 min | Low | G-05, G-14 |

### In scope but without a user story

| ID | Requirement | Priority | Gaps |
|:---|:---|:---:|:---|
| FR-201 | Admin user directory, detail, and edit (Epic §8, with Epic-07 US-07.02 and US-07.03) | High | - |
| FR-202 | List a player's trainer contexts | High | G-01 |
| FR-203 | Registration from a camp submission, using `submission_token` (R13) | Low | G-16 |
| FR-204 | Coach public profile: bio, credentials, certifications, visibility | Medium | G-05 |
| FR-205 | Trainer manages users in their own organisation | Medium | G-05 |

## Non-Functional Requirements

| ID | Requirement | Metric |
|:---|:---|:---|
| NFR-001 | Login latency | p95 < 300 ms at 50 RPS (G-13) |
| NFR-002 | Own profile read | p95 < 100 ms for `GET /me` |
| NFR-003 | User directory | p95 < 500 ms over 10 000 users, `limit=50` |
| NFR-004 | Registration | p95 < 400 ms at 100 concurrent (G-13) |
| NFR-005 | Registration integrity | 200 concurrent on one static link, 0 lost writes |
| NFR-006 | Tenant isolation | 0 cross-tenant reads in the isolation suite (hard gate) |
| NFR-007 | Impersonation audit | 100% of impersonated requests have an audit row |
| NFR-008 | Password hashing | argon2id, at least 100 ms on target hardware |
| NFR-009 | Test coverage | At least 85% on `app/services/` and `app/api/` |
| NFR-010 | Audit overhead | < 10 ms added per admin mutation |

## Business Rules

1. BR-001: Each user has exactly one role. A parent is a `player` with dependents.
2. BR-002: Only a super admin creates trainers. There is no trainer self-registration.
3. BR-003: A coach is active under at most one trainer.
4. BR-004: A player may have many trainers, but no endpoint returns a combined cross-trainer view.
5. BR-005: An active `trainer_player_links` row defines "this player belongs to this tenant".
6. BR-006: Every minor's profile is owned by a parent account.
7. BR-007: A child's USD purchase always needs approval. Token spending needs it by default, and the
   parent can change that per child.
8. BR-008: Approvals expire after 48 h and cannot be revived.
9. BR-009: Erasure is irreversible and never deletes user rows. Foreign keys never cascade.
10. BR-010: Static player links never expire and have no use limit. Coach links are single-use.
11. BR-011: Passwords have at least 12 characters and pass a strength check (G-14).

## Task Breakdown

### Models

Columns are in Epic §7 and Epic-07 §7. This table lists relations and required deviations only.

| Model | Relations | Deviation from the epic |
|:---|:---|:---|
| `User` | 1-1 `Profile` | - |
| `Profile` | belongs to `User` | - |
| `TrainerProfile` | belongs to `User` | No Stripe columns (R8) |
| `CoachProfile` | belongs to `User`, `TrainerProfile` | Own `id`, plus `is_active` (R9) |
| `PlayerProfile` | owner `User`, optional login `User` | Age checked in the service (R10); `skill_level` in G-15 |
| `TrainerPlayerLink` | `TrainerProfile` to `PlayerProfile` | - |
| `ShareLink`, `ShareLinkEvent` | belongs to `TrainerProfile`; events belong to the link | - |
| `AvailabilityWindow` | player or coach | Needs `btree_gist` and a custom `timerange` type |
| `PurchaseApproval` | `PlayerProfile`, parent `User`, trainer | - |
| `ImpersonationSession` | admin `User`, target `User` | - |
| `UserErasure` | erased by `User` | - |
| `RefreshToken` | belongs to `User` | - |
| `OneTimeToken` | belongs to `User` | New: the epic uses such tokens but defines no table |
| `AuditLog` | actor and impersonated `User` | PK `(id, occurred_at)`; actor is the admin (R5) |
| `FeatureFlag` | belongs to `TrainerProfile` | - |

### Services

| Service | Purpose | Methods |
|:---|:---|:---|
| `AuthService` | Sessions and credentials | login, refresh, logout, request/confirm reset, verify email, change password |
| `UserService` | Accounts, profiles, dependents, branding, erasure | provision trainer, list, update, deactivate, reactivate, erase, manage dependents |
| `ShareLinkService` | Invitations and registration | issue, list, deactivate, preview, redeem |
| `AvailabilityService` | Weekly windows | get, replace, check_conflict |
| `ApprovalService` | Child purchases | request, approve, deny, expire |
| Impersonation (module to be decided) | Admin support sessions | start, exit, expire |
| `AuditService` | Audit trail | record |
| `FeatureFlagService` | Feature gates | is_enabled, enabled_map |

### Endpoints

Full table in Epic §8. Endpoints it omits are listed in G-05.

| Resource | Endpoints | Purpose |
|:---|:---|:---|
| Auth | `/api/v1/auth/*` | Register, login, refresh, logout, reset, verify, exit impersonation |
| Own account | `/api/v1/me`, `/me/avatar`, `/me/availability`, `/me/contexts` | Self-service |
| Dependents | `/api/v1/me/players/*` | Child profiles and trainer links |
| Approvals | `/api/v1/me/approvals/*` | Approve or deny child purchases |
| Trainer | `/api/v1/trainer/share-links`, `/players/{id}/availability`, `/branding` | Invitations, scheduling data, branding |
| Public | `/api/v1/public/share-links/{code}`, `/public/trainers/{slug}/branding` | Unauthenticated previews |
| Admin | `/api/v1/admin/users/*` | Directory, provisioning, lifecycle, impersonation |

### Implementation order

Each slice includes its migration, repository, service, routes, schemas, and tests.

- [ ] **1. Identity core:** `User`, `Profile`, `RefreshToken`, `OneTimeToken`; password hashing; login, refresh, logout (FR-001)
- [ ] **2. Audit and flags:** both services, `audit_log` with trigger and restricted grants, and the `create_audit_partitions` job, without which inserts fail once the partitions run out (FR-005, FR-006)
- [ ] **3. Authorization:** role dependency, tenant scopes, route-enumerating architecture test (FR-003, FR-004). *Player scope waits for G-01*
- [ ] **4. Trainer provisioning and account recovery** (FR-101, FR-002)
- [ ] **5. ShareLinks and registration** (FR-102, FR-108). *Waits for G-03*
- [ ] **6. Dependents and trainer links** (FR-103, FR-104, FR-202)
- [ ] **7. Child login and approvals** (FR-105, FR-106). *Waits for G-02*
- [ ] **8. Availability** (FR-109, FR-110)
- [ ] **9. Profiles, uploads, branding** (FR-111, FR-114, FR-204)
- [ ] **10. Admin directory and lifecycle** (FR-201, FR-112)
- [ ] **11. Impersonation** (FR-107)
- [ ] **12. GDPR erasure:** last, because it must cover every table above (FR-113). *Waits for G-11*
- [ ] **13. Load tests and OpenAPI review**

Slices 8, 9, and 10 can run in parallel once slice 6 is done. FR-203 and FR-205 are unscheduled until
G-16 and G-05 are settled.

### Background jobs

Ten jobs are defined in Epic §12, plus `create_audit_partitions` from Epic-07 §12. All are queued
through the transactional outbox (architecture §4).

### Testing Tasks

- [ ] **Unit:** availability boundaries (15:59, 16:00, 18:00, 18:01), age limits, 48 h approval and 60 min impersonation expiry with an injected clock, password policy
- [ ] **Integration:** transaction rollback, audit atomicity and append-only trigger, overlap constraint, each background job, migration downgrade
- [ ] **E2E, permissions:** `403` for each of the 33 ❌ cells in Epic §6, `404` for its 3 "own tenant" cells. Cells without an endpoint depend on G-09
- [ ] **E2E, isolation:** `404` for another tenant's id on every tenant-scoped route
- [ ] **E2E, concurrency:** 20 coach link redemptions ⇒ 1 success; 10 parallel approvals ⇒ 1 effect; 200 static link registrations ⇒ 0 lost
- [ ] **E2E, security:** refresh reuse, rate limits, equal responses for known and unknown emails at login and reset
- [ ] **GDPR:** scan all tables for the original email after erasure
- [ ] **Load:** NFR-001 to NFR-005 against 10 000 seeded users

### Completeness check

| Check | Status |
|:---|:---|
| All 14 user stories mapped | Yes, FR-101 to FR-114 |
| Happy paths and error cases | Yes, in the linked acceptance criteria |
| Edge cases | Partly; see the gaps below |
| Security requirements | Yes, except G-02, G-11, and G-12 |
| Performance requirements | Yes; feasibility risk in G-13 |
| Testing strategy | Yes |

## Gap Analysis

Proposed defaults are suggestions from this analysis, not approved decisions.

### Blocking: need a decision before the affected slice

- [ ] **G-01: How does a player choose the active trainer?** The epic defines a `trainer_id` token
      claim and a list of contexts, but no way to switch. Left open at the user's request. Options:
      an endpoint that issues a new token for the chosen trainer, or a trainer selector on each
      request. **Architecture §6 already assumes the per-request selector**, so confirm or change it
      there. It also conflicts with US-01.06, which expects the claim in child tokens.
- [ ] **G-02: How does a child log in?** `users.email` is required and unique, but a child may have no
      email. No endpoint creates the login. Rules on children's data and consent also need legal input.
      Proposed: the parent creates the login; the identifier needs a product decision.
- [ ] **G-03: How does a new coach get an account?** US-01.02 describes only player registration, and
      roles cannot be changed later. Proposed: registering with a coach link creates a `coach` user
      directly. Undecided: what happens when the invited person already has a player account.
- [ ] **G-11: What exactly is erased?** The epic does not mention birth date, emergency contacts, coach
      bio, trainer business details, or approval notes. It also does not say what happens to a tenant
      whose trainer is erased, or how long `legal_retention_until` should be. Needs legal input.

### Important: a default allows work to continue

- [ ] **G-04: Email verification** (Q-01.05). The epic assumes verification is required to redeem a
      ShareLink, yet new users register through one before they can verify. Proposed: exempt the
      initial registration; require it for purchases and later redemptions.
- [ ] **G-05: Endpoints missing from Epic §8.** Mentioned in the stories: `/me/email-change`,
      `/me/avatar/confirm`, `/me/players/{id}/availability`. Implied only: password change, logo upload
      and confirmation, child login creation, coach profile editing, trainer reading coach availability,
      and trainer user management. Proposed: define them in `/api-designer`; clarify the scope of
      trainer user management first.
- [ ] **G-06: First super admin.** No way to create one is defined. Proposed: a one-off command.
- [ ] **G-07: Registration fields.** Registration creates a player profile, which requires a birth
      date, but no request body is specified. Proposed: require birth date and gender.
- [ ] **G-08: Account status.** Users start as `pending`, but nothing defines when they become
      `active`. Proposed: ShareLink users at registration, trainers after setting a password.
- [ ] **G-09: Permission matrix and endpoints disagree.** Trainers may set availability, but no
      endpoint or data type supports it. Super admins may create dependents, approve purchases, issue
      ShareLinks, and edit branding, but have no endpoints for these. Coaches may issue player links,
      which is deferred to Epic-03. Proposed: treat these as unsupported in this task.
- [ ] **G-10: Impersonation token lifetime.** Access tokens last 15 min, but this story allows 60.
      Proposed: 15 min access tokens, refreshable until the 60 min session ends.
- [ ] **G-12: Email hash after erasure.** A plain SHA-256 of an email can be reversed by guessing.
      Proposed: a keyed hash with the key stored outside the database.
- [ ] **G-13: Performance targets may need substantial hardware.** At 100 ms of CPU per hash, 50 logins
      per second keep at least 5 cores busy, and 100 concurrent registrations within 400 ms need about
      25. Proposed: benchmark early and agree on the target hardware.
- [ ] **G-14: Library choices.** The password rule mixes a breached-password list with a `zxcvbn`
      strength score, which are different checks, and `zxcvbn` is not in the package list. No SVG
      sanitiser is named either. Proposed: strength score only; allow PNG and WebP logos until one is chosen.
- [ ] **G-15: Skill level is shared between trainers.** It is set by a trainer but stored on the
      player, so one trainer's rating is visible to and overwritten by others. Proposed: move it to
      `trainer_player_links`. Its allowed values are also undecided (Q-01.01).
- [ ] **G-16: Dependencies on later epics.** Paid RSVP checks and approval effects need Epics 02 and 05;
      camp conversion needs Epic-08. Proposed: build against Protocols with test fakes and complete the
      end-to-end checks when those epics land. FR-104 and FR-105 cannot be fully verified before then.

### Minor

- [ ] **G-17:** Required launch emails (Q-01.04), age grouping (Q-01.02), and coach override
      notifications (Q-01.06) are unanswered. Refresh token lifetime (Q-01.07) is assumed to be 30 days.
      Q-01.03 is missing from the epic's list.
- [ ] **G-18:** Registration returns `409 ACCOUNT_EXISTS`, which reveals whether an email is registered
      to anyone holding a valid link. Proposed: accept this and rate-limit registration.
