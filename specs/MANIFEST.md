# Project: Training Platform Backend (UMS)

JSON API and background workers for a multi-tenant sports-training platform. Each trainer is an
isolated tenant who manages events, players, content, payments, promotions, and public registration
forms. Server side only: no frontend, no templates.

## Specs Index

| File | Purpose | Depends On | Last Updated |
|------|---------|------------|--------------|
| architect-architecture.md | System design, components, data flow | - | 2026-12-29 |
| api-designer-spec.md | Endpoints, schemas, authentication | architect-architecture | 2026-12-29 |
| docs-generator-implementation.md | Build process, deployment, tooling | - | - |

Requirements live outside `specs/`, in [Task/Epics/](../Task/Epics/README.md).

## Key Decisions

Rationale for each is in [architect-architecture.md](architect-architecture.md).

- [TASK-001] Structure: modular monolith, one database, separate API and worker processes
- [TASK-001] Layering: route → service → repository; cross-domain calls only through Protocols
- [TASK-001] Tenancy: typed scope per request, required `trainer_id`, `404` across tenants, no RLS in MVP
- [TASK-001] Transactions: outermost service commits; no network call inside a transaction
- [TASK-001] Side effects: transactional outbox, at-least-once jobs
- [TASK-001] Payments: tokens settle in one transaction; USD uses a seat hold plus Stripe Checkout
- [TASK-001] Epic contradictions are settled in the architecture's "Conflict resolutions" tables (R1-R20), which override the epics
- [TASK-001] Accounts: one role per user; child logins use a parent-set username instead of an email
- [TASK-001] Skill level: one per trainer, stored on the trainer-player link
- [TASK-001] API domains defined: auth, own account, dependents and approvals, trainer, public, admin users
- [TASK-001] API: player requests select a trainer with `?trainer_id=`; open API questions A1-A10 are listed in the API spec

**Modules:** identity, events, crm, content, payments, marketing, admin, forms

## Tech Stack

Full table: [00_Backend_Conventions.md](../Task/Epics/00_Backend_Conventions.md) section 1.

- Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0 async, Alembic
- PostgreSQL 16, Redis 7, ARQ (maintenance-only upstream, isolated behind `JobQueue`)
- Stripe, S3-compatible storage
- `zxcvbn` (password strength), `limits` (rate limiting), `uuid-utils` (UUIDv7)
- uv, ruff, mypy, pytest, import-linter

---

*This manifest is updated automatically by architect, api-designer, and docs-generator skills.*
*See `../spec-desc.md` for specification structure guidelines.*
