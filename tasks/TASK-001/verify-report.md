## Verification Report: TASK-001 plan task 12 (feature flag service)

**Tier:** Standard (pre-commit)
**Date:** 2026-12-29
**Branch:** feature/task-001-identity (HEAD 21cfb37, task 12 changes not yet committed)
**Environment:** Windows, `UMS_REDIS_URL` unset (test default, Redis on port 6380), `PYTHONUTF8=1`

| # | Check | Status | Details |
|---|-------|--------|---------|
| 1 | Uncommitted changes | PENDING COMMIT (expected) | Modified `app/bootstrap.py` and this report; new `app/services/feature_flag_service.py`, `tests/integration/test_feature_flags.py` |
| 2 | File naming | PASS | `tasks/` and `specs/` files are prefixed (or README.md, MANIFEST.md) |
| 3 | Context Summary | PASS | Given in chat |
| 4 | Tests | PASS | 151 passed |
| 5 | `ruff check .` | PASS | All checks passed |
| 6 | `ruff format --check .` | PASS | 92 files already formatted |
| 7 | `mypy .` and `mypy app tests scripts` | PASS | No issues in 87 source files |
| 8 | New code has test coverage | PASS | `feature_flag_service.py` at 100%. Total 98% (CI floor 85%) |
| 9 | OWASP Top 10 | PASS | Manual review: the query is parameterised by the ORM, the cache key is built from a UUID, no user input or endpoint is added. `pip-audit` found no known vulnerabilities |
| 10 | Code review / self-review | PASS | Self-review. No second-party review of this change |
| - | `lint-imports` (CI step) | PASS | 5 kept, 0 broken |
| - | Match with the plan | PASS | Listed files are present. Two differences: cached values are read over every known feature (a missing key means enabled), and two fallback tests were added |
| - | Secret pattern search in changed files | PASS | Only matches are the `Passwords` class and attribute names. This is a text search, not a GitGuardian scan |
| - | TODO/FIXME/HACK in changed files | PASS | None |

**Result:** PASS (no blocking issues).

### Notes (not blocking)
- Nothing clears the cache when a flag changes, so a change can take up to 60 seconds to apply. The code that writes flags should delete the `flags:` key.
- When Redis or a flag row is missing, the feature counts as enabled or is read from the database. This is by design, so a flag is not a substitute for authorization.
- A cached value that is not valid JSON raises an error instead of falling back to the database.

### Not verified
- GitHub Actions and GitGuardian have not run on this change.
