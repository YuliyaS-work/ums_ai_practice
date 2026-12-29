## Verification Report: TASK-001 m7 fix (CI permissions and pinned actions)

**Tier:** Standard (pre-commit)
**Date:** 2026-12-29
**Branch:** feature/task-001-phase0-identity (HEAD 15728dd, m7 change not yet committed)
**Environment:** Windows, `UMS_REDIS_URL` unset (test default `redis://localhost:6380/1`), `PYTHONUTF8=1`, project compose PostgreSQL and Redis

| # | Check | Status | Details |
|---|-------|--------|---------|
| 1 | Uncommitted changes | PENDING COMMIT | `.github/workflows/ci.yml` and this report. The user approved committing and pushing after this check |
| 2 | File naming | PASS | `tasks/` and `specs/` files are prefixed (or README.md, MANIFEST.md) |
| 3 | Context Summary | PASS | Given in chat |
| 4 | Tests | PASS | 111 passed |
| 5 | `ruff check .` | PASS | All checks passed |
| 6 | `ruff format --check .` | PASS | 74 files already formatted |
| 7 | `mypy .` and `mypy app tests scripts` | PASS | No issues in 69 files |
| 8 | Coverage | PASS | 97.09% (CI floor 85%). The change is workflow configuration only, so it adds no tests |
| 9 | OWASP Top 10 | PASS | The change narrows the workflow token to `contents: read` and pins both actions. `pip-audit` found no known vulnerabilities |
| 10 | Code review / self-review | PASS | Self-review of the workflow diff. No second-party review of this change |
| - | `lint-imports` (CI step) | PASS | 5 kept, 0 broken |
| - | Workflow file | PASS | Parses as YAML |
| - | Pinned SHAs | PASS | Checked against the upstream tags: `actions/checkout` v4.4.0 and `astral-sh/setup-uv` v5.4.2 |

**Result:** PASS, pending the commit.

### Blocking Issues
None.

### Not verified
- The edited workflow has not run on GitHub Actions. It runs for the first time after the push.
- The CI badge for the branch shows "passing" for the previously pushed state (HEAD 15728dd). The badge
  does not name a commit, and the run details were not read.

### Notes
- m7 is still unchecked in `tasks/TASK-001/code-reviewer-findings.md`, although the fix is in this change.
- The compose Redis service on port 6380 was running and served this test run.
- Earlier verification runs, made before the port change with the old default, executed the test
  fixture's `flushdb` against database 1 of an unrelated Redis on 6379 (two runs).
