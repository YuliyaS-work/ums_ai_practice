## Verification Report: TASK-001 slice 9 Task 4 (two-phase avatar upload and confirm, migration 0008)

**Tier:** Standard (pre-commit)
**Date:** 2026-12-30
**Branch:** feature/task-001-profiles (HEAD `8009bc6`, changes not yet committed)
**Environment:** Windows; PostgreSQL, Redis, Mailpit and versitygw from `compose.yaml`

| # | Check | Status | Details |
|---|-------|--------|---------|
| 1 | Uncommitted changes | PENDING COMMIT (expected) | 17 modified files, 3 new (`app/services/avatar_service.py`, `app/db/alembic/versions/0008_player_avatar.py`, `tests/e2e/test_avatar.py`), plus this report |
| 2 | File naming | PASS | `tasks/` and `specs/` files are prefixed (or README.md, MANIFEST.md) |
| 3 | Context Summary | PASS | Given in chat |
| 4 | Tests (`pytest --cov`) | PASS | 485 passed in 308 s |
| 5 | `ruff check .` | PASS | All checks passed |
| 6 | `ruff format --check .` | PASS | 165 files already formatted |
| 7 | `mypy app tests scripts` | PASS | No issues in 160 source files |
| 8 | Coverage | PASS | Total 98%; `services/avatar_service.py` 97% (line 93 not covered), `core/security.py` 100%, migration 0008 100% |
| 9 | OWASP Top 10 | PASS | Manual review of the diff: upload key is bound to its user by HMAC; a parent reaches only their own dependent; a child login gets 403; content type, size and leading bytes are checked on a copy of the object; ticket routes are rate limited |
| 10 | Self-review against GOLDEN-PRINCIPLES.md | PASS | No blocking issue |
| - | `lint-imports` | PASS | 6 contracts kept, 0 broken |
| - | `uv lock --check` | PASS | Lock file matches |
| - | `pip-audit` | PASS | No known vulnerabilities |
| - | TODO/FIXME/HACK (`app`, `tests`) | PASS | None |

**Result:** PASS (no blocking issues).

### Notes (not blocking)
- A file can be left under `avatars/` with no database reference: if `inspect` fails after the copy, if the dependent disappears before the row lock, or if the final transaction fails. The documented bucket rule only cleans `uploads/`.
- The confirm routes have no upload-specific limit; only the default per-user limit applies.

### Not verified
- GitHub Actions on this change.
- Behaviour against AWS S3; the avatar tests use the in-memory `FakeStorage`.
- No manual end-to-end upload through a running application and the local S3 server.
