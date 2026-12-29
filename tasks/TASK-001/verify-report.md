## Verification Report: TASK-001 plan task 13 (auth service)

**Tier:** Standard (pre-commit)
**Date:** 2026-12-29
**Branch:** feature/task-001-identity (HEAD e174a91, task 13 changes not yet committed)
**Environment:** Windows, `UMS_REDIS_URL` unset (test default, Redis on port 6380), `PYTHONUTF8=1`

| # | Check | Status | Details |
|---|-------|--------|---------|
| 1 | Uncommitted changes | PENDING COMMIT (expected) | Modified `app/bootstrap.py`, `app/core/logging.py`, `app/jobs/maintenance.py`, `app/repositories/identity_repo.py`, `app/worker.py`, `tests/unit/test_core.py` and this report; new `app/services/auth_service.py`, `tests/integration/test_auth_service.py` |
| 2 | File naming | PASS | `tasks/` and `specs/` files are prefixed (or README.md, MANIFEST.md) |
| 3 | Context Summary | PASS | Given in chat |
| 4 | Tests | PASS | 166 passed. The auth service tests also passed 5 times in a row (9 of 9 each time) |
| 5 | `ruff check .` | PASS | All checks passed |
| 6 | `ruff format --check .` | PASS | 94 files already formatted |
| 7 | `mypy .` and `mypy app tests scripts` | PASS | No issues in 89 source files |
| 8 | New code has test coverage | PASS | `auth_service.py` at 92%, total 98% (CI floor 85%). Not executed: wrong-password rejection, logout of the caller's own token, two defensive branches |
| 9 | OWASP Top 10 | PASS | Manual review: ORM-parameterised queries, refresh tokens and client details stored hashed, one error for every login failure, password verified for unknown accounts too, reuse revocation committed and audited. No endpoint is added yet. `pip-audit` found no known vulnerabilities |
| 10 | Code review / self-review | PASS | Self-review. No second-party review was run in this verification |
| - | `lint-imports` (CI step) | PASS | 5 kept, 0 broken |
| - | Match with the plan | PASS | Listed files are present. Additions beyond the plan: family advisory lock, fresh row read under lock, more redacted log keys, sensitive fields hidden from reprs, three more tests |
| - | Secret pattern search in changed files | PASS | No credentials, connection strings with passwords or key material found; matches are short dummy test values. This is a text search, not a GitGuardian scan |
| - | TODO/FIXME/HACK in changed files | PASS | None |

**Result:** PASS (no blocking issues).

### Notes (not blocking)
- Wrong-password login and own-token logout have no test at service level. The plan covers both in the task 14 end-to-end tests; check them there.
- Login does not re-check the password hash in its second transaction, and the family lock does not cover a revocation of all of a user's sessions. Password change or deactivation work should handle both.
- The service has no rate limit; the task 14 endpoints must add it.

### Not verified
- GitHub Actions and GitGuardian have not run on this change. The `gh` CLI is not available here, so the status of earlier GitGuardian runs was not checked.
