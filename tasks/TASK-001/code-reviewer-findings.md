# TASK-001 Code Review, round 3: plan tasks 9-16

Scope: `origin/main...12cce23` on `feature/task-001-identity` (8 commits, 40 files): identity tables,
passwords and tokens, audit log, feature flags, login/refresh/logout, `GET /me`, the super admin
command, and tenant scopes. This replaces the round 2 review, which stays in git history.

## Summary

The code follows the architecture and all automated checks pass. One major security issue should be
fixed before merge: stored client hashes use the JWT signing key, so a stored hash can be turned into a
valid super admin token. 0 critical, 1 major, 5 minor, 2 decisions.

## Issues Found

### Critical (Must Fix)

None.

### Major (Should Fix)

- [ ] **M1. A stored user-agent hash can be a valid token signature** - `app/core/security.py:129`
  `pseudonymise()` computes HMAC-SHA256 with the JWT secret, which is exactly how HS256 signs a token.
  The user agent is chosen by the caller. Reproduced: a player logged in with an unsigned super admin
  token (`header.payload`) as `User-Agent`, then used the stored `user_agent_hash` as its signature.
  `GET /me` accepted the forged token and returned the super admin's account.
  The attacker needs any login, an admin's id, and read access to `refresh_tokens` (a backup, a
  replica, a read-only injection). That is why this is not critical. The forged expiry is also the
  attacker's choice, and only changing the secret revokes the token.
  **Fix:** derive a separate key for client hashes, for example
  `hmac.new(secret, b"client-pseudonym", sha256).digest()`, and use it in `pseudonymise()`. Add a test
  that a pseudonymised `header.payload` is rejected by `decode_access`. Nothing is deployed, so no
  data migration is needed.

### Minor (Consider)

- [ ] **m1. Raising the hash cost reveals which accounts exist** - `app/core/security.py:37,43-50`
  The dummy hash uses the current `time_cost`, but stored hashes keep their old one and are never
  upgraded. Measured with a stored cost of 3 and a current cost of 6: 33 ms for an existing account,
  63 ms for an unknown one. It has no effect until `UMS_PASSWORD_TIME_COST` changes after accounts
  exist, but the plan (F1) expects tuning.
  **Fix:** on successful login, rehash when `check_needs_rehash` says so. Accounts that have not
  logged in since the change stay distinguishable, so tune the cost before the first real accounts.
- [ ] **m2. Every replay of a used refresh token adds a permanent audit row** -
  `app/services/auth_service.py:102-110`
  Reproduced: 20 replays of one token wrote 20 rows, though the family was already revoked by the
  first. The endpoint is public and allows 300 requests a minute per IP, and audit rows cannot be
  deleted by the application.
  **Fix:** have `revoke_family` return the number of rows it revoked, and audit only when it is above 0.
- [ ] **m3. A login can outlive a password change** - `app/services/auth_service.py:61-77`
  The second transaction rechecks the status but not the password. Reproduced: replacing the hash
  during verification still gave the old password a new session. It cannot happen today, because no
  endpoint changes a password. It matters once reset ends all sessions.
  **Fix:** lock the user row in the second transaction and refuse if `password_hash` differs from the
  one verified. The password change must lock the same row.
- [ ] **m4. Every integrity error is reported as a taken email** - `app/services/user_service.py:107`
  A failed audit or profile insert would also tell the operator `EMAIL_TAKEN`.
  **Fix:** catch around the user `flush()` only, or check the constraint name.
- [ ] **m5. Player and coach routes have no scope guard test** - `tests/unit/test_route_access.py`
  Only `/trainer` routes are checked for using their scope. A future coach or player route could use
  `require(...)` alone and take a raw `trainer_id`.
  **Fix:** add the same kind of check when the first such route arrives.

### Decisions needed

- [ ] **D1.** `app/api/deps.py:139` - a coach keeps `CoachScope` when their trainer's account is
  inactive; `PlayerScope` refuses in that case. Confirmed that the principal still carries the trainer
  id. The specs only require hiding the tenant from players. Should coaches lose access too?
- [ ] **D2.** `app/api/v1/identity/auth_routes.py:54` - `/auth/refresh` is not rate limited while Redis
  is down. Architecture section 9 says public writes fail closed, but the API spec lists no `503` for
  refresh. Failing closed would end sessions during a Redis outage. Record which is intended.

### Positive Notes

- Refresh rotation is sound under concurrency. The family lock covers a replay racing a rotation, and
  a test holds the transaction open to prove it. Revocation is committed before the error is raised.
- Role, status, and tenant come from the database on each request, not from token claims, so
  deactivation works immediately.
- Login failures return identical bodies, hashing runs outside the transaction, and login is refused
  when the limiter cannot count.
- The audit log is protected twice, by grants and by triggers, with tests for both.
- The partition function pins its `search_path` and is executable only by the application role.
- Tokens and client details are kept out of `repr` and stored only as hashes.

## Earlier Findings

Checked by reading only. Resolved: R1, r3, and m1, m5, m7 of the earlier numbering; r2 now has a test.
Still open: old m6, API docs and schema are public in every environment. Not rechecked: r4 (no read
timeout on ARQ's own Redis client) and r5 (blank line).

## Verification Evidence

Run during this review on commit `12cce23`, on Windows, against the compose PostgreSQL and Redis.

| Check | Result |
|:---|:---|
| `pytest --cov` | 203 passed, 99% coverage |
| `ruff check .` | Passed |
| `ruff format --check .` | 103 files already formatted |
| `mypy app tests scripts` | No issues in 98 files |
| `lint-imports` | 5 kept, 0 broken |
| `pip-audit` | No known vulnerabilities |
| TODO/FIXME/HACK in `app`, `tests`, `scripts` | None |
| Secret-like literals in added lines | Pattern search found no credential |
| File naming | Skill prefixes correct |
| Uncommitted changes | None before this file was written |

M1, m1, m2, m3 and D1 were reproduced with temporary tests kept outside the repository. m4, m5 and D2
come from reading the code.

Not verified: GitHub Actions and GitGuardian on this branch, and hashing speed on the target hardware.
