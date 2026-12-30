# TASK-001 Code Review: slices 7 and 8, child login, approvals, availability, consent

Scope: `origin/main` (`3d2e5ea`) to `9c7914e` on `feature/task-001-child-login-availability`
(9 commits, 43 files). Earlier reviews are in `code-reviewer-findings.md`,
`code-reviewer-slice-4-findings.md` and `code-reviewer-slice-5-6-findings.md`.

## Summary

No way for a child, another parent, or another trainer to reach data or actions they should not was
found. Parallel approvals of one request have one effect. One major issue: when a parent turns off
token approval, an already pending request stays open, so one purchase can take effect twice. No
purchasing domain exists yet, so it cannot happen in production today; fix it before Epic-02 builds on
`ApprovalService.request`. 0 critical, 1 major, 7 minor.

| Focus | Result |
|:---|:---|
| What a child can reach | Own account, own trainer contexts, own availability, own password, logout. `403` on `/me/players`, `/me/approvals` and trainer routes |
| Another parent or trainer | No access found; `404` in every case tested |
| One effect per approval | Holds for one approval, also under 10 parallel calls. **M1** breaks it across a toggle change |
| Races | None found in child login, approval, expiry, or availability |
| Children's personal data in logs | None found. m7 is a precaution. m3 concerns email, not logs |

"Reproduced" below means run against the real database with a temporary probe outside the repository.

## Issues Found

### Critical (Must Fix)

None.

### Major (Should Fix)

- [ ] **M1. A pending request survives when approval is no longer needed, so a purchase can happen
  twice** - `app/services/approval_service.py:101`
  `request` returns `None` ("go ahead") for tokens when the toggle is off, before it looks for an open
  request. Reproduced: the child asks to spend 3 tokens on an event (pending); the parent turns the
  toggle off; the child asks again and gets `None`, so the domain completes the purchase; the parent
  then approves the old request and the executor runs as well.
  Only a duplicate check inside each future executor would prevent this, and the port does not ask for one.
  **Fix:** look up the open request first. When no approval is needed, close it in the same
  transaction before returning `None`. Add a test for this sequence. Also state in
  `ports/approvals.py` that an executor must refuse a purchase that already exists.

### Minor (Consider)

- [ ] **m1. Asking again at a new price returns the request with the old price** -
  `app/services/approval_service.py:104`
  Reproduced: 500 cents, then 900 cents for the same subject gives the same id, still at 500. The
  parent approves the old amount and the executor receives it. The spec says a repeat returns the same
  approval but does not cover a changed amount or a switch between USD and tokens.
  **Fix:** if the amounts differ, close the old request and create a new one.
- [ ] **m2. A parent can reactivate a login that someone else closed** -
  `app/services/child_login_service.py:118`
  `_replace` sets `ACTIVE` whatever the status was. Reproduced for `inactive` and for `deleted`. Only
  parents can deactivate a child today, but the specified admin deactivate and erase endpoints would be
  undone by one `PUT`.
  **Fix:** refuse `deleted` now. When the admin slice is built, record who deactivated the account,
  because `inactive` alone does not tell a parent's action from an admin's.
- [ ] **m3. A child's name is emailed to an unverified address** -
  `app/services/notification_mail.py:45`
  Reproduced. If the parent mistyped the address at registration, a stranger receives the child's
  display name and the amount. `share_link_blocked` in the same file has the same gap from slice 6.
  **Fix:** for an unverified address, omit the name or do not send.
- [ ] **m4. The request email is sent even when the parent can no longer see the request** -
  `app/services/notification_mail.py:45`
  Reproduced for a child removed before the job ran. The code also checks neither an inactive trainer
  link nor `expires_at`; the latter matters if the queue is delayed.
  **Fix:** apply the same conditions as `ApprovalRepository._visible`, plus the expiry.
- [ ] **m5. Setting a child login has no limit of its own** -
  `app/api/v1/identity/parent_routes.py:136`
  Each call hashes a password, and `409 USERNAME_TAKEN` shows whether a username exists. Only the
  default 300/minute applies, while password change allows 5/minute. Any registered player with a
  dependent can use it to test usernames of other families' children.
  **Fix:** add a limit per parent, similar to `password_change_limit`.
- [ ] **m6. An event that ends exactly at midnight always conflicts** -
  `app/services/availability_service.py:23`
  Reproduced: 22:00-00:00 conflicts even with a window covering the whole day. The architecture
  mentions only events that cross midnight. The API also has no way to say "until the end of the day".
  **Fix:** treat an end of 00:00 on the next day as the end of the start day, and agree how a window
  expresses it, before Epic-02 calls `check_conflict`.
- [ ] **m7. Log redaction does not know `parent_note`** - `app/core/logging.py:10`
  The note is free text about a child. `ApprovalView` hides it from `repr`, but `DenyRequest` and
  `ChildLoginRequest` (username) do not. Nothing logs them now.
  **Fix:** add `parent_note` to `REDACTED_KEYS` and use `repr=False` on both request fields.

### Test gaps (for `/test-generator`)

- Parallel first `PUT` of a child login. The probe gave 5 successes and exactly one new user, so the
  code is correct, but no test in the repository protects it.
- `approve` running against `deny`, and against `expire`, at the same time. Correct by reading only.
- `personal_data_consent` sent on a signed-in redemption, which the spec says is `422`.

### Open item, not a code defect

- **Consent and child login release.** Consent is stored for the person who registers. Nothing is
  recorded when a parent adds a child or creates the child's login. This matches the request, and the
  architecture already says that child login must not be released until legal confirms it is enough.
  That confirmation is still missing.

## Positive Notes

- The approval effect and its status commit in one transaction, under the parent lock and then the row
  lock. A refused purchase stays pending and its idempotency key can be used again.
- Every parent read and decision on approvals goes through one filter: parent, trainer, removed child,
  and active link.
- A child login becomes a child account in the same commit that creates it, so it is never an
  unrestricted player. Disabling it takes effect at the next request.
- `test_parent_routes_are_closed_to_children` checks the route table, so a new route cannot forget the rule.
- Replacing a week takes a lock, and the database also refuses overlapping windows.
- Consent accepts only the JSON boolean `true`, is checked before anything is written, and uses the
  server's time. No withdrawal or version code was added, as asked.
- Audit rows for child logins hold ids only; job payloads carry the approval id only.

## Verification Evidence

Run in this review on `9c7914e`, Windows, services from `compose.yaml`:

| Check | Result |
|:---|:---|
| `uv run pytest -q` | 420 passed in 262 s |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 157 files already formatted |
| `uv run mypy app tests` | No issues in 150 files |
| `uv run lint-imports` | 5 contracts kept. Needs `PYTHONUTF8=1` on this console, otherwise it stops with an encoding error |
| Temporary probes | 6 ran; results are quoted above |
| File naming | Skill prefixes are correct |

Not verified: GitHub Actions, coverage (not re-measured), and a real purchase, because no executor exists.
No code was changed.
