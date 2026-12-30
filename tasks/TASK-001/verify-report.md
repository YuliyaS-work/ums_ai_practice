## Verification Report: TASK-001 slice 9 Task 3 (object storage port, S3 adapter, local server)

**Tier:** Standard (pre-commit)
**Date:** 2026-12-30
**Branch:** feature/task-001-profiles (HEAD `2647d57`, changes not yet committed)
**Environment:** Windows; PostgreSQL, Redis, Mailpit and versitygw v1.12.0 from `compose.yaml`

| # | Check | Status | Details |
|---|-------|--------|---------|
| 1 | Uncommitted changes | PENDING COMMIT (expected) | 9 modified files, 3 new (`app/integrations/object_storage.py`, `app/services/ports/object_storage.py`, `tests/integration/test_object_storage.py`), plus this report |
| 2 | File naming | PASS | `tasks/` and `specs/` files are prefixed (or README.md, MANIFEST.md) |
| 3 | Context Summary | PASS | Given in chat |
| 4 | Tests | PASS | 465 passed in 301 s |
| 5 | `ruff check .` | PASS | All checks passed |
| 6 | `ruff format --check .` | PASS | 162 files already formatted |
| 7 | `mypy .` | PASS | No issues in 157 source files |
| 8 | Coverage | PASS | Total 98% (CI threshold 85%); `integrations/object_storage.py` 92%, port 100% |
| 9 | OWASP Top 10 | PASS | Manual review of the diff: non-local endpoint must be https; built-in key used only for a local endpoint; upload URL signs content type and length; unsigned download is refused; storage errors log the exception type only; compose ports bound to loopback |
| 10 | Self-review against GOLDEN-PRINCIPLES.md | PASS | No blocking issue |
| - | `lint-imports` (with `PYTHONUTF8=1`) | PASS | 6 contracts kept, 0 broken (includes the new boto3 contract) |
| - | `uv lock --check` | PASS | Lock file matches |
| - | `pip-audit` | PASS | No known vulnerabilities |
| - | TODO/FIXME/HACK (`app`, `tests`, `scripts`) | PASS | None |

**Result:** PASS (no blocking issues).

### Notes (not blocking)
- `presign_put` and `presign_get` do not map errors. With AWS and no usable instance role, signing raises a botocore error that becomes a 500, not `502 STORAGE_UNAVAILABLE`.
- `DEVELOPMENT.md` documents `UMS_UPLOAD_LIMIT` and the URL lifetimes; nothing reads these settings yet, and `build_storage` is not yet wired into the container. Later slice 9 tasks are expected to use them.
- The URL lifetimes accept zero or negative values.
- Uncovered lines 96, 99->102 and 114 in the adapter are error and empty-object branches.

### Not verified
- GitHub Actions on this change, including pulling and starting versitygw there.
- Behaviour against AWS S3; only the local server was exercised.
