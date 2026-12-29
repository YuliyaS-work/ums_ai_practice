# Epic-01 User Management & Authentication Design

## Problem Statement

Epic-01 is the foundation for every other epic, but the requirements analysis found gaps that block
implementation. This design settles them.

It records decisions and additions only. Requirements and gap numbers (G-xx) are in
[requirements-analyst-requirements.md](requirements-analyst-requirements.md), acceptance criteria in
[Epic-01](../../Task/Epics/Epic-01_User_Management_Authentication_SPEC.md), and system design in
[architect-architecture.md](../../specs/architect-architecture.md). Where this document differs from
the epic, this document applies.

## Proposed Solution

Decisions confirmed with the user:

| Gap | Decision | Rejected alternatives and why |
|:---|:---|:---|
| G-01 Trainer selection | Named on each request with `?trainer_id=` and verified against active links | Switch endpoint: the link must be rechecked anyway, and refresh would have to remember the trainer |
| G-02 Child login | Parent sets a username and password | Child's own email: excludes children without one. No child login: drops US-01.06 |
| G-03 Coach with a player account | Invitation refused; separate account with a different email | Convert: loses parent access. Several roles: changes tokens and all later epics |
| G-11 Trainer erasure | Trainer must be deactivated first, with no upcoming paid events | One step: one irreversible call triggers many refunds. Transfer: new feature with consent questions |
| G-14 Logo formats | PNG and WebP only | SVG: can carry scripts and needs a vetted sanitiser |
| G-15 Skill level | One per trainer | Shared: breaks tenant isolation |

**Libraries** (PyPI checked 2026-12-29)

| Need | Choice | Notes |
|:---|:---|:---|
| Password strength | `zxcvbn` 4.5.0 | Score of at least 3. No separate breached-password list |
| Rate limiting | `limits` 5.8.0 | Fixed window. Async Redis uses `coredis`, a second Redis client |
| UUIDv7 | `uuid-utils` 1.3.0 | Used only by `core/ids.py` |

`bleach`, named in Conventions §9, is no longer maintained. Epic-01 does not need it; later epics
should choose a replacement such as `nh3`.

## Architecture

The work sits in the `identity` module, plus the audit and feature flag services in `admin`. It
follows the existing layering, outbox, and scope rules without new architectural pieces.

**Trainer scope**
- Player endpoints with per-trainer data require `?trainer_id=`. One shared dependency checks for an
  active link on every request and returns `404` without one.
- Player and child tokens carry no `trainer_id`. Trainer and coach tokens do. This replaces the
  child token claim in US-01.06; a child's selector is checked against that child's profile only.

**Permission matrix:** where Epic §6 allows something that has no endpoint (G-09), it is unsupported in
this task. This covers trainer availability, and super admins acting on dependents, approvals,
ShareLinks, and branding. Coaches issuing player links is deferred to Epic-03.

**Static ShareLinks:** the use counter is an atomic update made as the last step of the registration
transaction, so parallel sign-ups barely wait on each other. Coach links are locked first, as in Epic §11.

## Data Model

| Table | Change from the epic |
|:---|:---|
| `users` | `email` optional; new `username` (`citext`, unique, optional) |
| `coach_profiles` | Own `id` and `is_active`; one active row per user |
| `trainer_player_links` | New `skill_level`, nullable |
| `player_profiles` | `skill_level` removed |
| `one_time_tokens` | New: hashed, typed, single-use. Covers verification, reset, setup, email change |
| `user_erasures` | Email hash is keyed (HMAC); the key stays outside the database |

**Account rules**
- Database: every account has an email or a username, and every role except `player` has an email.
- Service: adult players must have an email. Only child logins have a username.
- Usernames cannot contain `@`, so one login field accepts either without ambiguity.
- An account is a child account when a dependent profile's `login_user_id` points to it.

**Account status:** players and coaches become `active` at registration. Trainers become `active` when
they set their password.

## API Design (if applicable)

Endpoints added to Epic §8. Schemas belong to `/api-designer`.

| Method | Path | Role | Purpose |
|:---|:---|:---|:---|
| PUT/DELETE | `/api/v1/me/players/{id}/login` | parent | Create, reset, or remove a child's login |
| POST | `/api/v1/auth/password-change` | any | Includes the forced first change |
| POST | `/api/v1/me/email-change` | any with email | Applies after verification |
| POST | `/api/v1/me/avatar/confirm` | any | Second step of upload |
| PUT, POST | `/api/v1/trainer/branding/logo`, `/logo/confirm` | trainer | Two-step logo upload |
| GET/PUT | `/api/v1/me/players/{id}/availability` | parent | Child's availability |
| GET/PATCH | `/api/v1/me/coach-profile` | coach | Public details |
| GET | `/api/v1/trainer/coaches` | trainer | Own coaches |
| GET | `/api/v1/trainer/coaches/{id}/availability` | trainer | Own coach's availability |
| POST | `/api/v1/trainer/coaches/{id}/deactivate` | trainer | End the association so the coach can join another trainer |

"Trainer manages users" (FR-205) means only the coach endpoints above. Player lists belong to Epic-03.

**Coach link redemption**

| Person | Result |
|:---|:---|
| New email matching the invitation | `coach` account created under the trainer |
| Existing coach, no active trainer | Logs in and joins |
| Existing coach, active elsewhere | `409 COACH_ALREADY_ASSIGNED` |
| Existing player or parent | `409 EMAIL_HAS_OTHER_ROLE`; the link stays unused |
| Email differs from the invitation | `403 LINK_EMAIL_MISMATCH` |

**Registration body** includes birth date and gender for players, because a player profile is created.

**Child credentials**
- A reset by the parent ends all of the child's sessions.
- Self-service reset does nothing for a username but still returns `202`.

**Email verification** is not required for login or the first registration. It is required for
purchases and later link redemptions. For a child's purchase, the parent's email must be verified.

**Impersonation:** 15-minute access tokens, refreshable until the 60-minute session ends. A session is
checked on each request, so exit takes effect immediately.

**Erasure flow**
1. Refuse with `409` if the user is an active trainer, has upcoming paid events as a trainer, or is the
   last active super admin.
2. In one transaction: run each module's personal data eraser, erase dependents and their logins,
   revoke sessions, and write the audit and `user_erasures` rows.
3. A background job, queued in that transaction, deletes stored files.

Data cleared in addition to the epic's list: usernames, emergency contacts, coach bio and
credentials, trainer business details, approval notes, and invitation emails. Birth dates are reduced
to 1 January of the birth year. A deactivated trainer's organisation stays hidden, its history is
kept, and its players keep their accounts.

**First super admin:** created by a one-off command, never by an endpoint.

## Error Handling

All errors use the Conventions §5 format. New codes:

| Case | Response |
|:---|:---|
| Username taken | `409 USERNAME_TAKEN` |
| Coach link used with a player's email | `409 EMAIL_HAS_OTHER_ROLE` |
| Erasing an active trainer | `409 TRAINER_STILL_ACTIVE` |
| Erasing a trainer with upcoming paid events | `409 ACTIVE_COMMITMENTS` |
| Deactivating or erasing the last active super admin | `409 LAST_SUPER_ADMIN` |
| Password change still required | `403 PASSWORD_CHANGE_REQUIRED` |

- If Redis is down, login and registration are refused; other endpoints continue (architecture §9).
- Refresh token reuse must commit the family revocation and audit row even though the request fails.
- File deletion after erasure is retried; a final failure is logged for manual follow-up.

## Testing Strategy

The test plan in the requirements document applies. Additional tests:

- [ ] Another trainer's id, an inactive link, and a missing value in `?trainer_id=`
- [ ] Login by username and by email; a username containing `@` is rejected
- [ ] Database rejects an account without an identifier, and a non-player without an email
- [ ] Parent resets a child's password: old sessions end; another parent's child ⇒ `404`
- [ ] Every row of the coach redemption table
- [ ] A deactivated coach can join a second trainer
- [ ] Two trainers rate one player: neither sees nor changes the other's skill level
- [ ] Every erasure refusal; parallel removal of the last two super admins leaves one
- [ ] After erasure, no table contains the original email, username, phone number, or names
- [ ] SVG upload is rejected

**Performance:** benchmark password hashing in the first slice. If the targets need too much hardware,
they go back to the client; hashing is not weakened to meet them (G-13).

**Later epics:** paid bookings and purchase approvals run against test fakes until Epics 02 and 05
exist. Until then no real code creates an approval, so FR-104 and FR-105 stay partly unverified.
Registration from a camp form (FR-203) moves to Epic-08.

## Security Considerations

- **Login limits:** 10 per minute per IP and 5 per minute per email or username.
- **Registration limit:** 10 per hour per IP, because `ACCOUNT_EXISTS` reveals registered emails. It
  must be configurable; see Open Questions.
- **Password hashing:** runs in a bounded pool, so many logins cannot exhaust memory.
- **Audit:** rows contain ids and field names, never emails or usernames.
- **Uploads:** type and size are checked on the stored file at confirmation, not from client claims.
- **Child data:** the login stores no child contact details.

## Open Questions

| Question | Owner | Affects |
|:---|:---|:---|
| Consent rules for children's data | Legal | Release of child login |
| Retention period for `legal_retention_until`, and whether a birth year may be kept | Legal | Erasure |
| What happens to a child's account at 18? | Client | Parent control, email requirement |
| Skill level values (Q-01.01) | Client | `skill_level` stays empty until answered |
| Is 10 registrations per hour per IP too low? Families signing up on one venue's Wi-Fi share an IP and could be blocked. It also conflicts with the 200-registration load target unless the test uses several IPs | Client | Registration limit |
| Are PNG and WebP logos acceptable without SVG? | Client | US-01.14 scope |
| Required launch emails (Q-01.04), and email-only notifications | Client | Background jobs |
