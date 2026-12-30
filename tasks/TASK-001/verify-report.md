## Verification Report: TASK-001 fixes for slice 7-8 review findings (M1, m1-m5, m7) and new tests

**Tier:** Standard (pre-commit)
**Date:** 2026-12-30
**Branch:** feature/task-001-child-login-availability (HEAD `9c7914e`, changes not yet committed)
**Environment:** Windows, `PYTHONUTF8=1`, PostgreSQL, Redis and Mailpit from `compose.yaml`

| # | Check | Status | Details |
|---|-------|--------|---------|
| 1 | Uncommitted changes | PENDING COMMIT (expected) | 16 modified files (app 10, specs 1, tests 5), 1 untracked (`code-reviewer-slice-7-8-findings.md`), plus this report |
| 2 | File naming | PASS | `tasks/` and `specs/` files are prefixed (or README.md, MANIFEST.md) |
| 3 | Context Summary | PASS | Given in chat |
| 4 | Tests | PASS | 440 passed in 305 s |
| 5 | `ruff check .` | PASS | All checks passed |
| 6 | `ruff format --check .` | PASS | 157 files already formatted |
| 7 | `mypy app tests scripts` | PASS | No issues in 152 source files |
| 8 | Coverage | PASS | Total 98.19% (CI threshold 85%); the uncovered lines in touched files are older than this change |
| 9 | OWASP Top 10 | PASS | Manual review of the diff: the new query reuses the parent visibility filter; the child login limit is keyed by the signed-in parent; no new route |
| 10 | Self-review against GOLDEN-PRINCIPLES.md | PASS | No new issue; `schemas.py` was already above ~300 lines |
| - | `lint-imports` | PASS | 5 contracts kept, 0 broken |
| - | `pip-audit` | PASS | No known vulnerabilities |
| - | Alembic heads | PASS | Single head, `0007` |
| - | Specs updated | PASS | API spec: child login errors and limit, repeat approval requests, approval emails |
| - | TODO/FIXME/HACK (`app`, `tests`, `scripts`) | PASS | None |

**Result:** PASS (no blocking issues).

### Findings coverage

| Finding | Fix in the diff | Test |
|---------|-----------------|------|
| M1 | `ApprovalService.request` closes the open request; executor port states the duplicate rule | `test_turning_the_toggle_off_closes_the_open_request` |
| m1 | A different amount replaces the request | `test_asking_at_another_price_replaces_the_request` |
| m2 | `409 LOGIN_DELETED`; inactive logins can still be reactivated | `test_a_deleted_login_is_not_restored` |
| m3 | Name omitted for an unverified address, in both emails | `test_an_unverified_parent_is_not_told_the_childs_name` |
| m4 | Email uses the parent visibility filter and expiry | `test_a_request_the_parent_cannot_see_sends_nothing` |
| m5 | `child_login_limit`, 5/min per parent | `test_setting_a_login_is_limited_per_parent` |
| m7 | `parent_note` redacted; `repr=False` on both request fields | `test_request_bodies_and_logs_hide_child_data` |
| m6 | Skipped as requested | - |
| Test gaps | Parallel first `PUT`; approve against deny and expiry; consent on signed-in redemption | Added |

### Notes (not blocking)
- The child login limit fails open if Redis is down, as the architecture states for all limits
  other than login and public writes.
- m2 leaves the admin case open: `inactive` set by an admin can still be undone by a parent. The
  review defers this to the admin slice.

### Not verified
- That the new tests fail without the fixes.
- GitHub Actions on this change.
