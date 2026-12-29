## Verification Report: TASK-001 plan task 10 (passwords and tokens)

**Tier:** Standard (pre-commit)
**Date:** 2026-12-29
**Branch:** feature/task-001-identity (HEAD 5d42a52, task 10 changes not yet committed)
**Environment:** Windows, `UMS_REDIS_URL` unset (test default, Redis on port 6380), `PYTHONUTF8=1`

| # | Check | Status | Details |
|---|-------|--------|---------|
| 1 | Uncommitted changes | PENDING COMMIT (expected) | Modified `app/bootstrap.py` and this report; new `app/core/security.py`, `scripts/benchmark_password_hashing.py`, `tests/factories.py`, `tests/unit/test_security.py` |
| 2 | File naming | PASS | `tasks/` and `specs/` files are prefixed (or README.md, MANIFEST.md) |
| 3 | Context Summary | PASS | Given in chat |
| 4 | Tests | PASS | 133 passed |
| 5 | `ruff check .` | PASS | All checks passed |
| 6 | `ruff format --check .` | PASS | 84 files already formatted |
| 7 | `mypy .` and `mypy app tests scripts` | PASS | No issues in 79 source files |
| 8 | New code has test coverage | PASS | `app/core/security.py` is at 100%. Total 98% (CI floor 85%) |
| 9 | OWASP Top 10 | PASS | Manual review: argon2id with a bounded pool, JWT algorithm pinned, expiry enforced, secrets generated with `secrets`. `pip-audit` found no known vulnerabilities |
| 10 | Code review / self-review | PASS | Self-review against GOLDEN-PRINCIPLES.md. No second-party review of this change |
| - | `lint-imports` (CI step) | PASS | 5 kept, 0 broken |
| - | Match with the plan | PASS | `security.py` and `factories.py` are identical to the plan. The benchmark and tests generate values at run time instead of using literals; three tests were added |
| - | Secret pattern search in changed files | PASS | No matches. This is a text search, not a GitGuardian scan |
| - | Password hashing benchmark | KNOWN FINDING (F1) | One verification takes about 50 ms here, below the 100 ms requirement. Not blocking for this task |

**Result:** PASS (no blocking issues).

### Notes (not blocking)
- F1 stays open: `time_cost` has to be calibrated on the target hardware.
- `tests/factories.py` is not imported by any test yet. It is type-checked but has not been run.
- `verify` does not limit password length. The login request schema must bound it.

### Not verified
- GitHub Actions and GitGuardian have not run on this change.
