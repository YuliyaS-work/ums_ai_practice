# TASK-001 Code Review, round 4: slice 4, provisioning and account recovery

Scope: `origin/main...caabc71` on `feature/task-001-accounts` (8 commits, 34 files): trainer
provisioning, setup link, password reset and change, email verification, SMTP delivery. The
round 3 review is in `code-reviewer-findings.md`.

## Summary

No account takeover path was found, and the races between login, refresh, reset, and password change
are handled correctly. One major issue should be fixed before merge: the per-identifier limits on login
and reset can be bypassed. 0 critical, 1 major, 5 minor.

The three known findings: the limit bypass is confirmed (M1). The queued reset email is confirmed, but
gives an attacker nothing new today (m1). The test gap is confirmed for `change_password`, and is
narrower than reported for login (m2).

## Issues Found

### Critical (Must Fix)

None.

### Major (Should Fix)

- [ ] **M1. A different spelling of an address gets a fresh rate limit** -
  `app/api/v1/identity/auth_routes.py:31,46`
  The limit key uses Python `lower()`, which turns `İ` (U+0130) into two characters. PostgreSQL, with
  the `en_US.utf8` locale of the compose database, turns it into `i`, so `citext` finds the same
  account. Reproduced: after the sixth request for an address got `429`, three `İ` spellings were
  accepted by both endpoints, and a login with the right password and an `İ` spelling succeeded.
  Each `i` in an address doubles the number of spellings, and every `gmail.com` address has one.
  The effect is more password guesses per account from many IPs, and more than 5 reset emails an hour
  to one person. The 10/min limit per IP still applies. Reset emails go to the stored address, never
  to the submitted spelling, so this does not redirect a link.
  The login half was already on `main`; the reset half is new.
  **Fix:** build both keys in one helper that uses the database's own folding
  (`SELECT lower(:identifier)`), after the per-IP check. Replacing only `İ` in Python closes the
  bypass for ASCII addresses, but 27 other characters also fold differently and matter for
  non-ASCII ones. Add a test for each endpoint with an `İ` spelling.

### Minor (Consider)

- [ ] **m1. A reset email queued before a password change creates a working link after it** -
  `app/services/account_mail.py:67-73,88-104`
  Reproduced: request a reset, change the password, run the job; the new link was accepted (`204`).
  The same happens if the change commits between the job's read of the user and its insert, or if a
  job is delivered twice. It breaks the rule that a password change cancels outstanding links.
  It is minor because the link goes to the account's current address, and whoever reads that mailbox
  can request a new link at any time. Fix it no later than `POST /me/email-change`, where a late job
  could send a working link to the old address.
  **Fix:** add `users.password_changed_at`, set it in `replace_password`, and put the request time in
  the job payload. In `send()`, lock the user row and skip a reset requested before the last change.
  This needs a migration. The email-change slice needs the same check for address changes.
- [ ] **m2. Tests do not cover the re-checks after hashing** - `app/services/auth_service.py:170-173`,
  `app/services/recovery_service.py:69-75`
  The code is correct: each case below was run against an uncommitted change and was refused.
  But each of these checks can be deleted and all 111 e2e, auth service, and account mail tests pass:
  the password hash and active status re-checks in `change_password`, and the `can_set_password`
  re-check in `confirm_password_reset`.
  For login, deleting the hash re-check does fail
  `test_a_login_does_not_outlive_a_password_change`. That test writes the hash directly, so only the
  login against a real reset is missing.
  **Fix:** add four tests in the style of `test_a_reset_racing_a_rotation_leaves_no_live_session`:
  reset against password change, reset against login, and deactivation against password change and
  against reset confirmation. Best done in this slice.
- [ ] **m3. A deployment can send dead or unencrypted links** - `app/core/config.py:37,45-50`
  With a remote SMTP server, settings still accept the default `http://localhost:3000` and any `http://`
  address as `UMS_APP_BASE_URL`. The first gives every user a dead link; the second loads the page that
  handles the token without encryption. `UMS_SMTP_USERNAME` without a password is also accepted, and
  login is then silently skipped (`app/integrations/smtp_email.py:42`).
  **Fix:** in the same validator, require `https` unless the base URL host is local, refuse a local
  base URL with a remote SMTP server, and require username and password together.
- [ ] **m4. A trainer with a non-ASCII address may never get the invite** -
  `app/api/v1/identity/schemas.py:38`, `app/integrations/smtp_email.py:33-44`
  Provisioning accepts `a@exämple.com`, but sending fails with `SMTPNotSupportedError` when the server
  lacks SMTPUTF8. The admin sees `201`; the only trace is `job_dead_lettered`. "Forgot password" fails
  in the same way, so the account cannot be activated.
  **Fix:** encode the domain as punycode when sending, and either refuse a non-ASCII local part with
  `422` or require an SMTPUTF8 provider.
- [ ] **m5. Response time differs slightly for a known address** -
  `app/services/recovery_service.py:42-45`
  Median of 100 local calls to the service: 6.5 ms for a known address, 4.3 ms for an unknown one. The
  plan accepts this. The per-IP limit makes it slow to measure, and M1 weakens only the per-address
  limit. No change is needed unless the client treats membership as sensitive.

### Decisions already listed in the plan

Two have a security effect and deserve an explicit answer from the client:

- **D7.** After a reset or password change, an access token already issued works for up to 15 minutes.
  A thief cannot use it to change the password without knowing the current one.
- **D9.** The owner is not told when the password changes, so a takeover through the mailbox can go
  unnoticed.

### Positive Notes

- Login, reset, and password change lock the same user row, and revocation takes each family lock.
  In 12 rounds of all four operations at once, exactly one password change won each time and no old
  session survived.
- One-time tokens have 256 bits of randomness, are stored only as hashes, work once, and are bound to
  a purpose. They travel in the URL fragment, so they reach no server log.
- Reset answers are identical for known, unknown, inactive, and username-only accounts. A weak
  password is reported only to someone who holds a valid link.
- Provisioning commits the account, profiles, audit row, and invite together, and the unique
  constraints decide between parallel requests.
- No personal data was found in logs. Job payloads carry only a user id, and SMTP errors are reduced to
  their type name because servers quote the recipient.

## Verification Evidence

Run during this review on commit `caabc71`, on Windows, against the compose PostgreSQL and Redis.

| Check | Result |
|:---|:---|
| `pytest` | 277 passed |
| `ruff check .` | Passed |
| `ruff format --check .` | 118 files already formatted |
| `mypy app tests` | No issues in 111 files |
| `lint-imports` | 5 kept, 0 broken |
| Uncommitted changes | None before this file was written |

M1, m1, and m5 were measured with temporary tests kept outside the repository. m2 was checked by
deleting each re-check in a scratch copy. m3 and m4 were run against the settings, the request schema,
and a small local SMTP stand-in. The log review and D7 come from reading the code.

Not verified: test coverage percentage, `pip-audit`, delivery through a real SMTP server or Mailpit, and
GitHub Actions and GitGuardian on this branch. Findings still open from earlier rounds were not rechecked.
