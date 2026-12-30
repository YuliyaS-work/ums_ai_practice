## Verification Report: TASK-001 personal data consent at registration (migration 0007)

**Tier:** Standard (pre-commit)
**Date:** 2026-12-30
**Branch:** feature/task-001-child-login-availability (HEAD `b3554d4`, change not yet committed)
**Environment:** Windows, `PYTHONUTF8=1`, PostgreSQL, Redis and Mailpit from `compose.yaml`

| # | Check | Status | Details |
|---|-------|--------|---------|
| 1 | Uncommitted changes | PENDING COMMIT (expected) | 7 modified files (app 3, specs 2, tests 2), 1 new (`0007_personal_data_consent.py`), plus this report |
| 2 | File naming | PASS | `tasks/` and `specs/` files are prefixed (or README.md, MANIFEST.md) |
| 3 | Context Summary | PASS | Given in chat |
| 4 | Tests | PASS | 420 passed in 319 s, including the migration downgrade, upgrade and model match test |
| 5 | `ruff check .` | PASS | All checks passed |
| 6 | `ruff format --check .` | PASS | 157 files already formatted |
| 7 | `mypy app tests scripts` | PASS | No issues in 152 source files |
| 8 | Coverage | PASS | Total 98.18% (CI threshold 85%); no uncovered line is in this change |
| 9 | OWASP Top 10 | PASS | Manual review of the diff: `StrictBool`, checked server-side before any write; the time comes from the server clock; no new route or query |
| 10 | Self-review against GOLDEN-PRINCIPLES.md | PASS | One size note below. No second-party review of this change |
| - | `lint-imports` | PASS | 5 contracts kept, 0 broken |
| - | `pip-audit` | PASS | No known vulnerabilities |
| - | Alembic heads | PASS | Single head, `0007` |
| - | Specs updated | PASS | API spec (POST /auth/register) and architecture consent note |
| - | TODO/FIXME/HACK (`app`, `tests`, `scripts`) | PASS | None |

**Result:** PASS (no blocking issues).

### Notes (not blocking)
- `personal_data_consent` is now required: a registration form that does not send it gets `422`.
- No test sends the field on a signed-in redemption; the `422` the spec states there follows from
  the existing `require_fields` check.
- `registration_service.py` is 340 lines, above the ~300 line guideline.

### Not verified
- That the new tests failed before the change.
- GitHub Actions on this change.
