# TASK-001 Code Review: slices 5 and 6, ShareLinks, registration, dependents

Scope: `origin/main...63d1a74` on `feature/task-001-registration` (8 commits, 42 files). Earlier
reviews are in `code-reviewer-findings.md` and `code-reviewer-slice-4-findings.md`.

## Summary

No way to reach another family's children or another trainer's share links was found, and the share
link races are decided correctly. One major issue concerns registering with someone else's email: the
owner's single click on the emailed link verifies the stranger's account. 0 critical, 1 major, 7 minor.

| Focus | Result |
|:---|:---|
| Other families' children | No access found. Another parent got `404` on every `/me/players/{id}` route tried; a child login got `403` on all of them |
| Tenant isolation | No leak found. Share links always take the tenant from the token; a parent can add only trainers the family already has |
| Someone else's email | **M1**, and a decision to revisit in m1 |
| Share link races | Correct. See Positive Notes |
| Personal data in logs | None found in the application log. m4 is a precaution |

## Issues Found

### Critical (Must Fix)

None.

### Major (Should Fix)

- [ ] **M1. The owner of an email can verify a stranger's account without knowing it** -
  `app/services/registration_service.py:141,176`, `app/services/recovery_service.py:95`,
  `app/services/account_mail.py:135`
  Anyone with a player link can register with another person's address and a password of their own.
  The owner receives "Confirm your email address", and opening the link verifies the account. The
  email does not say that a new account was created, or for whom.
  Reproduced: the stranger's redemption of a second trainer's link was `403`; the email token was
  posted without a session (`204`); the same redemption with the stranger's token then gave `200`.
  The stranger now holds a verified account under that address. This defeats decision D2, and approvals
  (slice 7) will rely on the same check. The owner can recover the address by password reset, which
  revokes the stranger's sessions, but the stranger's children and trainer links stay on the account.
  The public `verify-email` endpoint dates from slice 4; self-registration makes this possible.
  **Fix:** require the session of the account being verified: `POST /auth/verify-email` with a token
  for another user, or with no session, is refused. This changes the API spec, so confirm it first. As
  a smaller step, word the email as "An account was created with this address. If this was not you, do
  not open the link". That lowers the risk but does not remove it.

### Minor (Consider)

- [ ] **m1. A new coach gets the coach role before proving the address** -
  `app/services/registration_service.py:154`
  This follows accepted decisions D2 and D6. Whoever has the code and knows the invited address becomes
  an active coach, unverified, and the invited person then gets `404`. Reproduced. A wrong address
  answers `LINK_EMAIL_MISMATCH` and does not use up the link, so guesses are limited only by 60/hour
  per IP. No route uses `CoachScope` yet, so no tenant data is exposed today, and no endpoint can remove
  such a coach yet.
  **Fix:** before the first coach route, require a verified email in `coach_scope`.
- [ ] **m2. Inviting a former coach back creates a second row for the same trainer** -
  `app/services/registration_service.py:267`
  Reproduced: `200`, and two `coach_profiles` rows for one coach and trainer. The old bio and
  certifications stay on the inactive row, and `GET /trainer/coaches?is_active=false` would list a
  current coach as inactive.
  **Fix:** reactivate the existing row for that trainer, if there is one.
- [ ] **m3. `linked_profile_ids` does not exclude removed profiles** -
  `app/repositories/identity_repo.py:118`
  It decides `PlayerScope`, and every new query in `player_repo.py` checks `deleted_at`. It is safe
  today only because removal also deactivates every link. A later slice that reactivates a link would
  give access to a removed child.
  **Fix:** add `PlayerProfile.deleted_at.is_(None)`.
- [ ] **m4. Names and birth dates are in the `repr` of internal objects** -
  `app/services/registration_service.py:59`, `app/services/dependent_service.py:33`
  `Registration` hides the email and password but prints names and birth date. `DependentView` prints a
  child's name, birth date, and emergency contact. Log redaction works by key, so it would miss an
  object logged whole. Nothing logs them now.
  **Fix:** use `repr=False` on these fields, as `Email` and `ClientInfo` do.
- [ ] **m5. Every preview writes a row, with no retention** - `app/services/share_link_service.py:99`
  `GET /public/share-links/{code}` is public and allows 300 requests a minute per IP. One known code can
  add 432,000 `share_link_events` rows a day from one address, and link-preview bots inflate `opened`.
  **Fix:** give the preview its own lower limit, and decide on retention before Epic-03 uses the counts.
- [ ] **m6. `redeem` does not re-check the account status after locking the user** -
  `app/services/registration_service.py:210`
  An account deactivated between authentication and the lock can still join a trainer. `login` and
  `change_password` do re-check. There is no deactivation endpoint until a later slice.
  **Fix:** treat a user who is not `ACTIVE` as `NotAuthenticatedError`.
- [ ] **m7. Tests miss some of the guards** - `tests/e2e/test_dependents.py`,
  `tests/e2e/test_trainer_links.py`, `tests/integration/test_registration_races.py`
  The code behaved correctly in throwaway probes, but the suite has no test for:
  another parent's `PATCH`, `DELETE`, and add-trainer on a child; a child login on `/me/players`; a
  static link deactivated while the password is hashed; a dependent removed while its parent redeems.

**Spec note:** for a coach link used by a player, Epic US-01.02 says `409 WRONG_LINK_KIND`; the API spec
and the code say `409 EMAIL_HAS_OTHER_ROLE`. The code follows the API spec. Align the epic.

### Positive Notes

- A coach link is locked by row, and a static link is counted last by one atomic update that also
  checks `is_active`. Deactivating a link during hashing gave `404` and left no account.
- Hashing runs outside the transaction, so it does not hold the link lock or a connection.
- Every change to a family locks the parent first. In 15 parallel remove-and-redeem runs no removed
  child kept an active link; the removal won each time, so the opposite order was only read, not run.
- All invalid codes give one identical `404`. The preview never returns `target_email`.
- Codes are masked in the logged path, and job payloads carry ids only.
- Request schemas forbid extra fields, so a caller cannot set the owner or login of a profile.

## Verification Evidence

Run in this review on `63d1a74`:

| Check | Result |
|:---|:---|
| `uv run pytest -q` | 341 passed in 123 s |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 140 files already formatted |
| `uv run mypy app tests scripts` | No issues in 135 files |
| `uv run lint-imports` | 5 contracts kept, 0 broken |
| Probe tests, kept outside the repository | 7 passed; results quoted above |

In the log probe, the code, email, password, first name, and birth date were absent from the
application log after a registration, a refused registration, and a preview. Not checked: coverage,
load targets, CI, and uvicorn's own access log, which must stay off (`--no-access-log`) because it
would print `share_code`.
