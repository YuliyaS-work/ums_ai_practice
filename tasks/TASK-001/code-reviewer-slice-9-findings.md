# TASK-001 Code Review: slice 9, profiles, avatars, coach profile, coach list

Scope: `origin/main` (`7557f08`) to `f512c40` on `feature/task-001-profiles` (7 commits, 46 files).

## Summary

The access rules hold: only the parent can change a child's avatar, and no one can reach another
person's profile, upload, or coaches. Both suspected problems are real. The missing-credentials one is
wider than reported: it also breaks sign-in for everyone who has an avatar. 0 critical, 2 major, 8 minor.

| Asked to check | Result |
|:---|:---|
| Profile editing | Works as specified. m2: the child's `school` is a separate value from the one the parent sees |
| Avatar upload | Works. The checked copy cannot be changed through the signed URL. M2: a failure can leave a photo behind |
| Parent-only child avatar | Holds: `403` for the child on both endpoints, `404` for another parent |
| Coach profile, coach list | No issues. Limited to the coach's active trainer, and to the trainer's own coaches |
| 500 instead of 502 without S3 credentials | Confirmed, see **M1** |
| Zero or negative URL lifetimes | Confirmed, see **m1** |

"Reproduced" means run in this review with a temporary probe outside the repository.

## Issues Found

### Critical (Must Fix)

None.

### Major (Should Fix)

- [x] **M1. Without S3 credentials the API answers 500, and sign-in fails for users with an avatar** -
  `app/integrations/object_storage.py:48` and `:62`
  `presign_put` and `presign_get` do not go through `_call`, so `NoCredentialsError` is not translated.
  Reproduced: `PUT /me/avatar`, `GET /me` and `PATCH /me` return `500`; the `PATCH` is rolled back.
  By reading, `POST /auth/login` fails the same way, because it builds the same profile after the
  session is created, and so does `/me/players` when a child has an avatar.
  Reproduced: a client created without credentials never picks them up later, so if the instance role is
  briefly unavailable at start-up, the fault lasts until a restart.
  **Fix:**
  1. Translate `BotoCoreError` in both presign methods to `ExternalServiceError`, and add `502` to the
     documented responses of the two avatar `PUT` routes.
  2. In `AvatarUrls.of`, catch that error, log it, and return `None`. A `502` alone would still block
     sign-in because of a picture.
  3. Refuse to start when no credentials are found.
  4. Test both presign methods without credentials, and `GET /me` with an avatar while signing fails.

- [x] **M2. A failed confirm can leave a photo in storage that nothing refers to** -
  `app/services/avatar_service.py:81-98`
  After the copy to `avatars/`, a failure of `inspect`, of the first `delete`, or of the database step
  leaves the copy there. Its key is stored nowhere, and the bucket cleanup rule covers `uploads/` only.
  Reproduced with a failing `inspect`: `502`, and the `avatars/` object remains.
  A replaced photo can stay too: `delete_stored_object` gives up after 5 attempts, about 30 seconds in
  total (`app/jobs/retry.py`), and only a log record is left.
  These can be photos of children, and GDPR erasure (slice 12) could not find them.
  **Fix:** on any failure after the copy, queue `delete_stored_object` for the new key. For long storage
  outages and crashes, add a periodic job that deletes `avatars/` objects no row refers to, at the
  latest in slice 12.

### Minor (Consider)

- [x] **m1. URL lifetimes accept values that cannot work** - `app/core/config.py:55-56`
  Reproduced: `0`, `-5` and `10000000` are accepted at start-up. Real uploads with `-5` and with anything
  above 604800 seconds (the 7-day limit of S3 signatures) are refused with `400`. `0` worked only within
  the same second.
  **Fix:** `Field(gt=0, le=604800)` on both, or a lower upper bound, since a URL grants access while it
  lives. Add tests. `access_token_ttl_seconds` and `refresh_token_ttl_days` (lines 23-24, older code)
  have no lower bound either.
- [x] **m2. A child's `school` exists twice and the two never meet** - `app/services/user_service.py:117`
  Reproduced: the child sets `school` in `PATCH /me`, and the parent still sees `null` in
  `/me/players/{id}`. The parent then sets it, and the child still sees its own value. One is stored in
  `profiles.school`, the other in `player_profiles.school`. The plan handled this for names (P3), not here.
  **Fix (needs a decision):** for a child, read and write `player_profiles.school`, as already done for
  the avatar.
- [x] **m3. Signing can make a network call on the event loop** - `app/services/avatar_service.py:43`
  The docstring says "no network call". With an instance role, boto3 renews expiring credentials inside
  the presign call. Reproduced with refreshable credentials: the renewal ran on the main thread, so a
  slow metadata service would stall every request in the process.
  **Fix:** renew credentials in a background thread, or run signing in one. Correct the docstring.
- [x] **m4. Empty credential variables stop the application** - `app/bootstrap.py:98`
  Reproduced: `UMS_S3_ACCESS_KEY=""` and `UMS_S3_SECRET_KEY=""` pass validation, then boto3 raises
  `PartialCredentialsError`, for the local server too. Deployment tools often pass unset values as empty.
  **Fix:** treat empty as unset: `access = settings.s3_access_key or None`, then test `if not access`.
- [ ] **m5. Photo metadata is kept** - `app/services/avatar_service.py:80`
  The file is copied unchanged, so a phone photo can carry GPS coordinates. Only the owner and the parent
  can open it today. **Fix:** remove metadata before anyone else can see avatars, or have the client do it
  and record the decision.
- [x] **m6. Signed URLs are printed by `repr`** - `app/services/user_service.py:31`
  `ProfileView.avatar_url` lacks `repr=False`, unlike `DependentView.avatar_url` and
  `UploadTicketView.upload_url`. `REDACTED_KEYS` in `app/core/logging.py` has neither URL name. No log
  line prints them now. **Fix:** add `repr=False` and both names.
- [x] **m7. The 5 MB limit is written twice** - `app/api/v1/identity/schemas.py:168`,
  `app/services/avatar_service.py:18`. **Fix:** use `MAX_AVATAR_BYTES` in the schema.
- [x] **m8. Outdated comment** - `app/services/dependent_service.py:61` says logos arrive with the uploads
  slice; branding is now out of scope.

### Missing tests

- Presign without credentials (M1), storage failing during confirm (M2), and the setting limits (m1).
- Two confirms at the same time. The row lock looks correct by reading only.
- The dependent being removed between the copy and the save (`avatar_service.py:93`, not covered).

## Positive Notes

- Confirm copies first and checks the copy, so a still valid upload URL cannot swap the file afterwards.
- Upload keys are bound to the user by a keyed hash and contain no personal data.
- The signature fixes size and type, which is tested against a real S3 server.
- No storage network call runs inside a database transaction, and storage errors are logged by type only.
- Replacing an avatar queues the old file's deletion in the same transaction.
- `PATCH` bodies refuse unknown fields, so role, status, email, `is_active` and `trainer_id` cannot be set.
- The coach list uses one query per page, with no query per coach.

## Verification Evidence

Run in this review on `f512c40`, Windows, services from `compose.yaml`:

| Check | Result |
|:---|:---|
| `uv run pytest -q --cov=app` | 498 passed in 282 s, coverage 98% |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 170 files already formatted |
| `uv run mypy app tests scripts` | No issues in 165 files |
| `uv run lint-imports` | 6 contracts kept (with `PYTHONUTF8=1`) |
| Temporary probes | Results are quoted above |
| File naming | Skill prefixes are correct |

Not verified: GitHub Actions, AWS S3 itself (only the local versitygw server), and `alembic check`, which
needs a JWT secret that was not set. No code was changed.
