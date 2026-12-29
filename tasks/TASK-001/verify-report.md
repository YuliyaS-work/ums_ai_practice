## Verification Report: TASK-001 review fixes M1, m1-m4 and decisions D1, D2

**Tier:** Standard (pre-commit)
**Date:** 2026-12-29
**Branch:** feature/task-001-identity (HEAD `12cce23`, fixes not yet committed)
**Environment:** Windows, Python 3.12.16, `PYTHONUTF8=1`

| # | Check | Status | Details |
|---|-------|--------|---------|
| 1 | Uncommitted changes | PENDING COMMIT (expected) | 11 modified files (app 4, tests 5, specs 1, review findings 1), plus this report |
| 2 | File naming | PASS | `tasks/` and `specs/` files are prefixed (or README.md, MANIFEST.md) |
| 3 | Context Summary | PASS | Given in chat |
| 4 | Tests | PASS | 214 passed |
| 5 | `ruff check .` | PASS | All checks passed |
| 6 | `ruff format --check .` | PASS | 103 files already formatted |
| 7 | `mypy .` | PASS | No issues in 98 source files |
| 8 | Coverage | PASS | Total 98% (CI threshold 85%); each fix and D1, D2 has a test in the diff |
| 9 | OWASP Top 10 | PASS | Manual review of the diff: client hashes now use a derived key, login rechecks the hash under a row lock, replays add no further audit rows. No new input or injection points |
| 10 | Code review / self-review | PASS | Self-review of the diff against GOLDEN-PRINCIPLES.md (typing, errors, imports, function size). No second-party review of these fixes |
| - | `lint-imports` | PASS | 5 kept, 0 broken |
| - | `pip-audit` | PASS | No known vulnerabilities |
| - | Decisions recorded | PASS | D1 and D2 are in `specs/architect-architecture.md` |
| - | Secret-like literals added since `origin/main` (commits and uncommitted) | PASS | Pattern search: two matches, an audit action name and a dummy test token |
| - | TODO/FIXME/HACK added since `origin/main` (`app`, `tests`, `scripts`) | PASS | None |

**Result:** PASS (no blocking issues).

### Notes (not blocking)
- The secret check is a pattern search, not a GitGuardian result; `ggshield`, `gitleaks` and
  `trufflehog` were not found on PATH. `.env*` files were not read.
- `origin/main` already holds credential-like literals, for example in `compose.yaml`,
  `app/core/config.py`, tests and the plan and API spec documents. Which of them a GitGuardian
  alert refers to was not checked. A real credential among them would need rotating.
- m5 (scope guard test for player and coach routes) was not part of this change and remains open.
- The checkboxes in `code-reviewer-findings.md` are still unticked for M1 and m1-m4.

### Not verified
- That each new test failed before its fix.
- GitHub Actions and GitGuardian on these changes.
