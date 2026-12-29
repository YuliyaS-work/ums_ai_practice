# TASK-001 Code Review, round 2: fixes since d846b05

Scope: all uncommitted changes on top of `d846b05`: the wipe guard, log redaction, Redis pool and
timeouts, relay stop, idempotency claim matching, job time limit, request ids on 500s, and their tests.
This replaces the round 1 review; its findings are tracked at the end.

## Summary

The three latest fixes work, and their tests fail when the fixes are removed. M1, M3, M4 and M5 from
round 1 are resolved. M2 is resolved for database errors only: Pydantic validation errors still put
personal data in logs. No critical issues, 1 major, 4 new minor, 4 minor still open from round 1.

## Issues Found

### Critical (Must Fix)

None.

### Major (Should Fix)

- [ ] **R1. Validation errors still put personal data in logs** - `app/core/safe_traceback.py:11,41-42`
  Only database errors are scrubbed. Every other exception keeps its full message, and Pydantic quotes
  the rejected input in its message. Reproduced twice with `victim@example.com` as the bad value: a
  route whose code called `model_validate`, and a route whose return value did not match its
  `response_model`. Both returned a clean 500, and both wrote the address to the `unhandled_error` log.
  Conventions section 9 says PII never reaches logs. Submitted request bodies are not affected: they
  become a 422 and are not logged.
  **Fix:** treat `pydantic.ValidationError` and FastAPI's `ValidationException` family (which includes
  `ResponseValidationError`) like database errors, and rename `DATABASE_ERRORS` and
  `involves_database` to match. Test both routes above.

### Minor (Consider)

- [ ] **r2.** `app/services/outbox_relay.py:41` - no test proves that an ordinary enqueue failure lets
  the rest of the batch continue. Making the relay stop on every error still passed all 100 tests. Add
  a queue that fails one job of three with a non-connection error, and expect 2 sent.
- [ ] **r3.** `tests/integration/test_outbox.py:22` - `FakeQueue` raises the built-in `ConnectionError`,
  but the `JobQueue` protocol now requires `QueueUnavailableError`. The "queue is down" test therefore
  exercises the wrong branch. Raise the protocol's error.
- [ ] **r4.** `app/worker.py:29` - ARQ's own Redis client gets a connect timeout but no read timeout,
  and `RedisSettings` has no option for one. By reading, not reproduced: a Redis that hangs would stall
  the worker's polling, so relay cron jobs would not start. The new timeouts do not cover this. Consider
  a liveness check on the worker, or passing ARQ a client built on `create_redis_pool`.
- [ ] **r5.** `app/api/middleware.py:28-30` - stray blank line between `status` and `started`, which
  are one group of state. Cosmetic.

Still open from round 1:

- [ ] **m1.** `app/bootstrap.py:30-32` - `aclose()` closes the main client but not the limiter's pool.
  Reproduced: one limiter connection was still open after `aclose()`. If closing Redis raises, the
  database engine is not disposed either. Give `RateLimiter` a close method and use `try/finally`.
- [ ] **m5.** `app/api/deps.py:30` - behind a proxy, all callers share one address for rate limits
  unless uvicorn's trusted proxy setting is configured. Document before login limits ship.
- [ ] **m6.** `app/main.py:31-35` - API docs and schema are public in every environment. Decide.
- [ ] **m7.** `.github/workflows/ci.yml` - no `permissions:` block, and actions use mutable tags.

### Positive Notes

- The Redis pool holds up beyond its 50 connections. With a silent Redis, 300 simultaneous calls all
  gave up in about 1 s. With a live one, 2000 simultaneous limiter checks all succeeded.
- Matching `claimed_at` is a small, precise fix. The tests cover both a late failure and a late success.
- `QueueUnavailableError` keeps Redis types out of the service layer, so import contracts still hold.
- The job time limit leaves shutdown cancellation alone, and a test proves it.
- The middleware re-raises when a response has already started, instead of sending a second one.

## Round 1 Findings

| Finding | Status |
|:---|:---|
| M1 Redis timeout on the main client | Resolved |
| M2 Personal data in exception text | Resolved for database errors; the rest is R1 |
| M3 Redaction misses password variants | Resolved |
| M4 Timed-out job neither retried nor dead-lettered | Resolved |
| M5 Request id lost on 500s | Resolved |
| m2 Claim matching, m3 stale claim tests, m4 handler tests | Resolved |
| m1, m5, m6, m7 | Open, listed above |

## Verification Evidence

Run during this review, on Windows, in the worktree, with `PYTHONUTF8=1` and
`UMS_REDIS_URL=redis://localhost:6380/1`.

| Check | Result |
|:---|:---|
| `pytest --cov` | 100 passed, 97% coverage (CI floor 85%) |
| `ruff check .` | Passed |
| `ruff format --check .` | 74 files already formatted |
| `mypy app tests scripts` | No issues in 69 files |
| `lint-imports` | 5 kept, 0 broken |
| `pip-audit` | No known vulnerabilities |
| File naming | Skill prefixes correct |
| No uncommitted task changes | **Not met:** 20 modified and 10 untracked files, including this one |

Fixes were also reverted one at a time in a scratch copy, running the full suite each time:

| Change | Tests failing |
|:---|:---|
| Drop the `claimed_at` match | 2 |
| Relay does not stop on a connection failure | 2 |
| Relay stops on every failure | **0** (r2) |
| Default Redis pool instead of the blocking one | 2 |
| No time limit inside `resilient` | 1 |
| `hide_parameters=False` | 1 |
| Error envelope sent after the response started | 1 |
| Redis pool left open on close | 1 |

Not verified: the CI workflow, and a real ARQ worker process against a hung Redis.
