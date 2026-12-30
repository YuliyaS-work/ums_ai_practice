# API Specification

REST contracts for the training-platform backend. Sources, in order of precedence:

1. [Epic-01 design](../tasks/TASK-001/brainstorm-design.md) (approved)
2. [Architecture](architect-architecture.md) conflict resolutions (R1-R20)
3. [Epic-01](../Task/Epics/Epic-01_User_Management_Authentication_SPEC.md) acceptance criteria
4. [Conventions](../Task/Epics/00_Backend_Conventions.md) sections 4-5

Business rules are not repeated here. Items marked **(proposed)** were not settled by those sources;
they are listed again under [Needs confirmation](#task-001-needs-confirmation-2026-12-29).

**Out of scope (user decision, 2026-12-30):** trainer portal branding (FR-114, US-01.14). There are
no branding or logo endpoints, and `logo_url` in `TrainerContext` is always `null`.

---

## [TASK-001] Identity API: common rules (2026-12-29)

**Base path:** `/api/v1`. Paths below omit it.

### Callers

| Short | Meaning |
|:---|:---|
| public | No token |
| any | Any authenticated user |
| SA / T / CO | `super_admin` / `trainer` / `coach` |
| P | Adult `player`, including a parent |
| C | Child account (a `player` whose user is some profile's `login_user_id`) |

A role not listed for an endpoint gets `403 FORBIDDEN`. A child gets `403` wherever only P is listed.

### Responses every endpoint can return

| Status | Code | When |
|:---:|:---|:---|
| 401 | `NOT_AUTHENTICATED` | Missing, invalid, or expired token, or user no longer active (not on public routes) |
| 401 | `IMPERSONATION_EXPIRED` | The impersonation session has ended |
| 403 | `FORBIDDEN` | Role not allowed |
| 403 | `PASSWORD_CHANGE_REQUIRED` | All routes except `GET /me`, password change, and logout |
| 403 | `EMAIL_NOT_VERIFIED` | Coach routes, including `/me/availability`, until the coach has verified the email. Sign-in, `GET /me`, resend, and verify still work |
| 422 | `VALIDATION_ERROR` | Schema failure, including unknown fields |
| 429 | `RATE_LIMITED` | With `Retry-After`. Default 300/min per principal, per IP on public routes |

Error body (Conventions section 5):

```json
{"error": {"code": "VALIDATION_ERROR", "message": "Validation failed",
           "details": {"fields": [{"field": "email", "message": "Invalid email"}]}}}
```

`details` must never echo submitted passwords or tokens. FastAPI's default validation error includes
the input, so the exception handler has to strip it.

A resource that belongs to another tenant or owner is always `404 NOT_FOUND`.

**Impersonated requests** carry `X-Impersonated-By: <admin_id>` on every response.
**(proposed)** They get `403 FORBIDDEN_WHILE_IMPERSONATING` on password change, email change, and
child login changes, so support access cannot take over an account.

### Trainer selector

`?trainer_id=<uuid>` is required on `GET /me/approvals` and on approve and deny. It is checked against
the active links of the caller's own and dependents' profiles, and the trainer account must be active.
No match ⇒ `404`. Other Epic-01 data is not per trainer and takes no selector.

No Epic-01 response exposes `skill_level` (R14).

---

## [TASK-001] Identity API: schemas (2026-12-29)

All request models inherit `RequestModel`, all response models `ResponseModel`.

```python
from datetime import date, datetime, time
from enum import StrEnum
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import (
    AfterValidator, BaseModel, ConfigDict, EmailStr, Field, HttpUrl, SecretStr,
    StringConstraints,
)


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


T = TypeVar("T")


class Page(ResponseModel, Generic[T]):
    items: list[T]
    next_cursor: str | None
    has_more: bool


class PageParams(RequestModel):
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=200)


# Passwords are never stripped. Length and zxcvbn score (>= 3) apply to new passwords only.
NewPassword = Annotated[
    SecretStr, StringConstraints(strip_whitespace=False), Field(min_length=12, max_length=128)
]
SuppliedPassword = Annotated[
    SecretStr, StringConstraints(strip_whitespace=False), Field(min_length=1, max_length=128)
]
Email = Annotated[EmailStr, Field(max_length=254)]
# (proposed) Stored as citext. "@" is excluded so usernames never collide with emails.
Username = Annotated[str, Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")]
Name = Annotated[str, Field(min_length=1, max_length=100)]
Phone = Annotated[str, Field(pattern=r"^\+[1-9]\d{6,14}$")]
Timezone = Annotated[str, AfterValidator(validate_iana_timezone)]  # core helper
Slug = Annotated[str, Field(min_length=3, max_length=63, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
OneTimeTokenValue = Annotated[str, Field(min_length=20, max_length=200)]


class Role(StrEnum):
    SUPER_ADMIN = "super_admin"
    TRAINER = "trainer"
    COACH = "coach"
    PLAYER = "player"


class UserStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    INACTIVE = "inactive"
    DELETED = "deleted"


class Gender(StrEnum):  # (proposed) values are not defined in the epic
    MALE = "male"
    FEMALE = "female"
    OTHER = "other"
    UNDISCLOSED = "undisclosed"


# ---- auth ----

class TokenPair(ResponseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Access token lifetime in seconds", examples=[900])


class LoginRequest(RequestModel):
    identifier: str = Field(min_length=3, max_length=254, description="Email or username")
    password: SuppliedPassword


class RefreshRequest(RequestModel):
    refresh_token: str = Field(min_length=20, max_length=200)


class PasswordResetRequest(RequestModel):
    identifier: str = Field(min_length=3, max_length=254)


class PasswordResetConfirm(RequestModel):
    token: OneTimeTokenValue
    new_password: NewPassword


class PasswordChangeRequest(RequestModel):
    current_password: SuppliedPassword
    new_password: NewPassword


class VerifyEmailRequest(RequestModel):
    token: OneTimeTokenValue


class RegisterRequest(RequestModel):
    """One body for all redemption cases; the service requires fields by case (table below)."""
    email: Email | None = None
    password: NewPassword | None = None
    first_name: Name | None = None
    last_name: Name | None = None
    phone: Phone | None = None
    birth_date: date | None = None
    gender: Gender | None = None
    player_profile_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=20)
    personal_data_consent: StrictBool | None = None  # must be true to create an account


# ---- own account ----

class ProfileOut(ResponseModel):
    first_name: str
    last_name: str
    phone: str | None
    school: str | None
    timezone: str
    avatar_url: str | None  # short-lived presigned URL


class MeResponse(ResponseModel):
    id: UUID
    role: Role
    status: UserStatus
    email: EmailStr | None
    username: str | None
    is_email_verified: bool
    must_change_password: bool
    is_child: bool
    trainer_id: UUID | None         # trainer and active coach only
    player_profile_id: UUID | None  # the caller's own profile, adult or child
    impersonated_by: UUID | None
    profile: ProfileOut


class AuthResponse(ResponseModel):
    tokens: TokenPair
    user: MeResponse


class UpdateMeRequest(RequestModel):
    # (proposed) a child may send only school and timezone, else 403 FIELD_NOT_ALLOWED
    first_name: Name | None = None
    last_name: Name | None = None
    phone: Phone | None = None
    school: str | None = Field(default=None, max_length=200)
    timezone: Timezone | None = None


class EmailChangeRequest(RequestModel):
    new_email: Email
    current_password: SuppliedPassword  # (proposed)


# ---- uploads ----

class AvatarUploadRequest(RequestModel):
    content_type: Literal["image/jpeg", "image/png", "image/webp"]
    size_bytes: int = Field(gt=0, le=5 * 1024 * 1024)


class UploadTicket(ResponseModel):
    upload_url: str
    method: Literal["PUT"] = "PUT"
    headers: dict[str, str]
    key: str
    expires_at: datetime


class UploadConfirmRequest(RequestModel):
    key: str = Field(min_length=1, max_length=512)


# ---- availability ----

class AvailabilityWindowModel(RequestModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    weekday: int = Field(ge=0, le=6, description="0 = Monday (proposed)")
    start_time: time  # local wall-clock, no offset; must be before end_time
    end_time: time
    is_available: bool = True


class AvailabilityRequest(RequestModel):
    windows: list[AvailabilityWindowModel] = Field(max_length=100)  # full week; [] clears


class AvailabilityResponse(ResponseModel):
    timezone: str
    windows: list[AvailabilityWindowModel]


# ---- trainer contexts, dependents, child login ----

class ProfileRef(ResponseModel):
    id: UUID
    display_name: str


class TrainerContext(ResponseModel):
    trainer_id: UUID
    business_name: str
    logo_url: str | None
    player_profiles: list[ProfileRef]  # which of the caller's profiles are linked


class TrainerLinkOut(ResponseModel):
    trainer_id: UUID
    business_name: str
    source: Literal["share_link", "event_registration", "coach_invite", "camp_conversion", "admin"]
    status: Literal["active", "inactive"]
    linked_at: datetime


class ChildLoginOut(ResponseModel):
    username: str
    is_active: bool


class DependentCreate(RequestModel):
    display_name: Name
    birth_date: date  # computed age 1-18
    gender: Gender
    school: str | None = Field(default=None, max_length=200)
    jersey_number: str | None = Field(default=None, max_length=10)
    emergency_contact_name: str | None = Field(default=None, max_length=200)
    emergency_contact_phone: Phone | None = None
    trainer_ids: list[UUID] = Field(default_factory=list, max_length=20)


class DependentUpdate(RequestModel):
    display_name: Name | None = None
    birth_date: date | None = None
    gender: Gender | None = None
    school: str | None = Field(default=None, max_length=200)
    jersey_number: str | None = Field(default=None, max_length=10)
    emergency_contact_name: str | None = Field(default=None, max_length=200)
    emergency_contact_phone: Phone | None = None
    token_spend_requires_approval: bool | None = None


class DependentResponse(ResponseModel):
    id: UUID
    display_name: str
    birth_date: date
    gender: Gender
    school: str | None
    jersey_number: str | None
    emergency_contact_name: str | None
    emergency_contact_phone: str | None
    token_spend_requires_approval: bool
    avatar_url: str | None  # short-lived presigned URL
    login: ChildLoginOut | None
    trainers: list[TrainerLinkOut]


class AddTrainerRequest(RequestModel):
    trainer_id: UUID


class ChildLoginRequest(RequestModel):
    username: Username
    password: NewPassword


# ---- approvals ----

class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"


class ApprovalResponse(ResponseModel):
    id: UUID
    player_profile_id: UUID
    subject_type: Literal["event_rsvp", "content", "token_purchase"]
    subject_id: UUID
    amount_cents: int | None
    currency: Literal["usd"] | None
    token_amount: int | None
    status: ApprovalStatus
    requested_at: datetime
    responded_at: datetime | None
    expires_at: datetime
    parent_note: str | None
    checkout_url: str | None = None  # set when an approved USD purchase still needs payment


class DenyRequest(RequestModel):
    parent_note: str | None = Field(default=None, max_length=500)


# ---- share links and registration results ----

class ShareLinkKind(StrEnum):
    PLAYER_STATIC = "player_static"
    COACH_UNIQUE = "coach_unique"


class ShareLinkCreate(RequestModel):
    kind: ShareLinkKind
    target_email: Email | None = None  # required for coach_unique, forbidden otherwise


class ShareLinkResponse(ResponseModel):
    id: UUID
    code: str
    kind: ShareLinkKind
    target_email: EmailStr | None
    expires_at: datetime | None
    max_uses: int | None
    use_count: int
    is_active: bool
    created_at: datetime


class ShareLinkPreview(ResponseModel):
    business_name: str
    kind: ShareLinkKind


class RedeemResponse(ResponseModel):
    trainer_id: UUID
    player_profile_ids: list[UUID]  # empty for a coach


# ---- coaches ----

class CoachProfileOut(ResponseModel):
    id: UUID  # coach_profiles.id, the trainer-coach association
    trainer_id: UUID
    bio: str | None
    credentials: str | None
    certifications: list[str]
    is_public: bool
    is_active: bool
    joined_at: datetime


class CoachProfileUpdate(RequestModel):
    bio: str | None = Field(default=None, max_length=2000)
    credentials: str | None = Field(default=None, max_length=2000)
    certifications: list[Annotated[str, Field(min_length=1, max_length=200)]] | None = Field(
        default=None, max_length=20
    )
    is_public: bool | None = None


class CoachSummary(CoachProfileOut):
    user_id: UUID
    first_name: str
    last_name: str
    email: EmailStr
    phone: str | None


# ---- admin ----

class UserFilterParams(PageParams):
    role: Role | None = None
    status: UserStatus | None = None
    trainer_id: UUID | None = None
    q: str | None = Field(default=None, min_length=2, max_length=100, description="Name, email, username")


class AdminUserSummary(ResponseModel):
    id: UUID
    email: EmailStr | None
    username: str | None
    role: Role
    status: UserStatus
    first_name: str
    last_name: str
    last_login_at: datetime | None
    created_at: datetime


class TrainerProfileOut(ResponseModel):
    business_name: str
    slug: str
    address: str | None
    website: str | None
    description: str | None


class AdminPlayerProfileOut(ResponseModel):
    id: UUID
    display_name: str
    is_dependent: bool
    trainers: list[TrainerLinkOut]


class AdminUserDetail(AdminUserSummary):
    is_email_verified: bool
    must_change_password: bool
    deleted_at: datetime | None
    profile: ProfileOut
    trainer_profile: TrainerProfileOut | None
    coach_profiles: list[CoachProfileOut]
    player_profiles: list[AdminPlayerProfileOut]


class TrainerProvisionRequest(RequestModel):
    email: Email
    first_name: Name
    last_name: Name
    phone: Phone | None = None
    business_name: str = Field(min_length=1, max_length=200)
    slug: Slug


class TrainerProvisionResponse(ResponseModel):
    id: UUID
    email: EmailStr
    business_name: str
    slug: str
    status: UserStatus


class AdminUserUpdate(RequestModel):
    email: Email | None = None
    first_name: Name | None = None
    last_name: Name | None = None
    phone: Phone | None = None
    school: str | None = Field(default=None, max_length=200)
    timezone: Timezone | None = None
    business_name: str | None = Field(default=None, min_length=1, max_length=200)  # trainers only
    slug: Slug | None = None                                                       # trainers only
    address: str | None = Field(default=None, max_length=500)                      # trainers only
    website: HttpUrl | None = None                                                 # trainers only
    description: str | None = Field(default=None, max_length=2000)                 # trainers only


class AdminReason(RequestModel):
    reason: str | None = Field(default=None, max_length=500)  # no personal data


class ImpersonationResponse(ResponseModel):
    session_id: UUID
    expires_at: datetime
    tokens: TokenPair
```

**PATCH rule:** an omitted field is unchanged (`model_fields_set`). An explicit `null` clears a
nullable column and is `422` for a required one.

---

## [TASK-001] Auth endpoints (2026-12-29)

**OpenAPI tag:** `auth`

### [TASK-001] POST /auth/register?share_code= (2026-12-29)

Register through a ShareLink, or redeem one when already signed in. Public, or P / CO with a token.
`share_code` is required and must be redacted from logs. Limit: 60/hour per IP, shared by registration
and redemption (`UMS_REGISTER_LIMIT_PER_IP`).
A trainer or super admin token gets `403 FORBIDDEN`.
Camp conversion (`submission_token`, R13) is added by Epic-08.

| Case | Required body | Result |
|:---|:---|:---|
| New player | `email`, `password`, `first_name`, `last_name`, `birth_date`, `gender`, `personal_data_consent` | `201 AuthResponse` |
| New coach | `email`, `password`, `first_name`, `last_name`, `personal_data_consent` | `201 AuthResponse` |
| Signed-in P, player link | `player_profile_ids` if the caller has dependents, else empty body | `200 RedeemResponse` |
| Signed-in CO, coach link | Empty body | `200 RedeemResponse`; client then refreshes its tokens |

Fields that do not belong to the case are `422`. **(proposed)** A new player must be 18 or older,
because minors exist only as dependents.
A used coach link is `404`, also for the person who used it.

**Personal data consent:** `personal_data_consent` must be the JSON boolean `true` to create an
account. Missing or `false` is `422 VALIDATION_ERROR` naming the field, and nothing is created. The
server stores the time in `users.personal_data_consent_at`. A signed-in redemption does not take the
field, so sending it there is `422`. There is no endpoint to read, withdraw, or renew consent.

Checks run in this order:

| Status | Code | When |
|:---:|:---|:---|
| 403 | `CHILD_CANNOT_REDEEM` | Caller is a child; also queues the parent notification |
| 404 | `SHARE_LINK_INVALID` | Unknown, inactive, expired, or used up |
| 403 | `LINK_EMAIL_MISMATCH` | Coach link, different email |
| 409 | `EMAIL_HAS_OTHER_ROLE` | Coach link, email or caller is a player or parent |
| 409 | `WRONG_LINK_KIND` | Player link used by a coach |
| 409 | `ACCOUNT_EXISTS` | No token and the email is registered; `details.action = "login_then_redeem"` |
| 403 | `EMAIL_NOT_VERIFIED` | Signed-in redemption by an unverified account |
| 409 | `COACH_ALREADY_ASSIGNED` | Coach is active elsewhere; `details.trainer_business_name` |
| 404 | `NOT_FOUND` | A `player_profile_ids` entry is not the caller's |
| 422 | `INVALID_AGE`, `WEAK_PASSWORD` | |
| 503 | `SERVICE_UNAVAILABLE` | Rate limiter store is down |

A link that already applies to the caller returns `200` without creating a second row.

### [TASK-001] POST /auth/login (2026-12-29)

Public. `LoginRequest` → `200 AuthResponse`. Limit: 10/min per IP and 5/min per identifier.
Errors: `401 INVALID_CREDENTIALS` for every failure, including inactive, pending, and erased accounts;
`503 SERVICE_UNAVAILABLE`.

### [TASK-001] POST /auth/refresh (2026-12-29)

Public. `RefreshRequest` → `200 TokenPair`. Errors: `401 INVALID_REFRESH_TOKEN` (unknown, expired,
revoked, or user not active), `401 REFRESH_REUSE_DETECTED`, `401 IMPERSONATION_EXPIRED`.

### [TASK-001] POST /auth/logout (2026-12-29)

Any. `RefreshRequest` → `204`. Revokes the token's family. An unknown token, or one belonging to
another user, is also `204` and changes nothing.

### [TASK-001] POST /auth/password-reset/request (2026-12-29)

Public. `PasswordResetRequest` → `202` with no body, whether or not the account exists. A username
sends nothing. Limit: 5/hour per identifier and 10/min per IP. Errors: `503 SERVICE_UNAVAILABLE`.

### [TASK-001] POST /auth/password-reset/confirm (2026-12-29)

Public. `PasswordResetConfirm` → `204`. Revokes all sessions.
**(proposed)** Also accepts the trainer setup token: it activates a `pending` trainer, clears
`must_change_password`, and marks the email verified. A trainer whose invite expired uses reset.
Limit: 10/min per IP, shared with `verify-email`. Errors: `422 INVALID_TOKEN`, `422 WEAK_PASSWORD`,
`503 SERVICE_UNAVAILABLE`.

### [TASK-001] POST /auth/password-change (2026-12-29)

Any, including the forced first change. `PasswordChangeRequest` → `200 TokenPair`; other sessions are
revoked. Limit: 5/min per user. Errors: `422 INVALID_CURRENT_PASSWORD`, `422 WEAK_PASSWORD`,
`422 PASSWORD_UNCHANGED`.

### [TASK-001] POST /auth/verify-email (2026-12-29)

Any with an email, signed in as the account the token was issued to. `VerifyEmailRequest` → `204`.
The emailed link alone is not enough, because anyone can register with another person's address: the
client asks the user to sign in, then sends the token. A token of another account is
`422 INVALID_TOKEN` and stays usable by its owner. **(proposed)** Accepts both verification and
email-change tokens; an email-change token also applies the new address. Errors: `401`,
`403` (child, or a password change is required), `422 INVALID_TOKEN`, `409 EMAIL_TAKEN`,
`503 SERVICE_UNAVAILABLE`. Limit: 10/min per IP, shared with `password-reset/confirm`. Email-change
tokens and `409 EMAIL_TAKEN` arrive with `POST /me/email-change`.

### [TASK-001] POST /auth/verify-email/resend (2026-12-29)

Any with an email. No body → `202`. Already verified is also `202`, with nothing sent.
Limit: 5/hour per user **(proposed)**. A child gets `403`.

### [TASK-001] POST /auth/impersonation/exit (2026-12-29)

Impersonated caller only. No body → `204`. Ends the session and revokes its refresh family.
Errors: `403 NOT_IMPERSONATING`.

---

## [TASK-001] Own account endpoints (2026-12-29)

**OpenAPI tag:** `me`

| Method and path | Caller | Request | Success | Specific errors |
|:---|:---|:---|:---|:---|
| `GET /me` | any | - | `200 MeResponse` | - |
| `PATCH /me` | any | `UpdateMeRequest` | `200 MeResponse` | `403 FIELD_NOT_ALLOWED` |
| `PUT /me/avatar` | any except C | `AvatarUploadRequest` | `200 UploadTicket` | - |
| `POST /me/avatar/confirm` | any except C | `UploadConfirmRequest` | `200 MeResponse` | `404 NOT_FOUND`, `422 INVALID_UPLOAD` |
| `POST /me/email-change` | any with email | `EmailChangeRequest` | `202` | `422 INVALID_CURRENT_PASSWORD`, `409 EMAIL_TAKEN` |
| `GET /me/availability` | P, C, CO | - | `200 AvailabilityResponse` | - |
| `PUT /me/availability` | P, C, CO | `AvailabilityRequest` | `200 AvailabilityResponse` | `422 OVERLAPPING_WINDOWS` |
| `GET /me/contexts` | P, C | `PageParams` | `200 Page[TrainerContext]` | - |
| `GET /me/coach-profile` | CO | - | `200 CoachProfileOut` | `404` if no active trainer |
| `PATCH /me/coach-profile` | CO | `CoachProfileUpdate` | `200 CoachProfileOut` | `404` if no active trainer |

- **`PATCH /me`** changes only the fields sent. `null` clears `phone` and `school`; it is `422` for
  `first_name`, `last_name`, and `timezone`. A child may send `school` and `timezone` only: any other
  field, even unchanged, is `403 FIELD_NOT_ALLOWED` naming it in `details.fields`. A child's `school`
  is one value, `player_profiles.school`: the child (`/me`) and the parent (`/me/players/{id}`) both
  read and edit it, and the last write wins. A new name is also
  copied to the caller's own player profile. A timezone change moves no availability times, and a
  child's timezone does not affect its availability, which uses the parent's. Self-edits are not
  audited.
- **Who may:** an unverified coach may edit `/me` and the avatar; `/me/coach-profile` needs a verified
  email.
- **Avatar upload:** JPEG, PNG, or WebP up to 5 MB, 20 tickets per hour per user (`429`). The upload
  key starts with `uploads/`; confirm stores a copy under `avatars/` and checks that copy.
- **Upload confirm:** the key must be one issued to this caller (otherwise `404`). Type and size are
  read from the stored object, not from the earlier request, and the file's first bytes must match the
  type. A key is used up on success, so a repeat is `404`: read `GET /me`. `502 STORAGE_UNAVAILABLE`
  when the storage fails.
- **Signing failures:** the two avatar `PUT` routes (own and dependent) answer
  `502 STORAGE_UNAVAILABLE` when a URL cannot be signed. Responses that only show an avatar, sign-in
  included, succeed with `avatar_url: null`.
- **Who sees an avatar:** its owner in `GET /me`; for a dependent, also the parent in `/me/players`.
  Trainers see none. `avatar_url` is a short-lived signed URL.
- **Photo metadata** (such as GPS position) is kept as uploaded. It must be removed before anyone
  except the owner and the parent can see avatars.
- `GET /me/contexts` lists active links to active trainers. A child sees only its own profile.
- **Availability** `PUT` replaces the whole week; `[]` clears it. Times are local wall-clock in the
  returned `timezone`: the owner's (the parent's for a dependent), or the coach's own. A child edits its
  own week, and so may the parent; the last write wins. Trainers only read (`403` on `/me/availability`).

---

## [TASK-001] Parent endpoints (2026-12-29)

**OpenAPI tag:** `dependents`, `approvals`. Caller: P only. `{id}` is a dependent profile owned by the
caller; anything else, including the caller's own profile, is `404`.

| Method and path | Request | Success | Specific errors |
|:---|:---|:---|:---|
| `GET /me/players` | `PageParams` | `200 Page[DependentResponse]` | - |
| `POST /me/players?allow_duplicate=false` | `DependentCreate` | `201 DependentResponse` | `404` trainer id, `409 DUPLICATE_PLAYER`, `422 INVALID_AGE` |
| `GET /me/players/{id}` | - | `200 DependentResponse` | - |
| `PATCH /me/players/{id}` | `DependentUpdate` | `200 DependentResponse` | `422 INVALID_AGE` |
| `DELETE /me/players/{id}` | - | `204` **(proposed)** | `409 ACTIVE_COMMITMENTS` |
| `PUT /me/players/{id}/avatar` | `AvatarUploadRequest` | `200 UploadTicket` | - |
| `POST /me/players/{id}/avatar/confirm` | `UploadConfirmRequest` | `200 DependentResponse` | `404 NOT_FOUND`, `422 INVALID_UPLOAD` |
| `POST /me/players/{id}/trainers` | `AddTrainerRequest` | `201` or `200 TrainerLinkOut` | `404` trainer id |
| `DELETE /me/players/{id}/trainers/{trainer_id}` | - | `204` | `404`, `409 ACTIVE_COMMITMENTS` (`details.rsvp_ids`) |
| `PUT /me/players/{id}/login` | `ChildLoginRequest` | `200 ChildLoginOut` | `409 USERNAME_TAKEN`, `409 LOGIN_DELETED`, `422 WEAK_PASSWORD`, `429` |
| `DELETE /me/players/{id}/login` | - | `204` | - |
| `GET /me/players/{id}/availability` | - | `200 AvailabilityResponse` | - |
| `PUT /me/players/{id}/availability` | `AvailabilityRequest` | `200 AvailabilityResponse` | `422 OVERLAPPING_WINDOWS` |
| `GET /me/approvals?trainer_id=` | `PageParams` | `200 Page[ApprovalResponse]` | `404` trainer id |
| `POST /me/approvals/{approval_id}/approve?trainer_id=` | header `Idempotency-Key` (required) | `200 ApprovalResponse` | see below |
| `POST /me/approvals/{approval_id}/deny?trainer_id=` | `DenyRequest` | `200 ApprovalResponse` | `404`, `409 APPROVAL_NOT_PENDING` |

- **Avatar of a dependent:** the parent uploads it after `POST /me/players`, with or without a child
  login. Only the parent can change it; a child with a login sees it in `GET /me`.
- **`login`** in `DependentResponse` is `null` until the parent first creates one.
- **Removing a trainer** that was never linked to the dependent is `404`; an inactive link is `204`.
- **Trainer ids** in `trainer_ids` and `AddTrainerRequest` must already be linked to the parent. Adding
  an inactive link reactivates it. A new trainer is joined by redeeming their link.
- **Child login `PUT`** creates, renames, resets, or reactivates. A reset or rename revokes all refresh
  tokens; an issued access token lives up to 15 minutes. A deleted login is never restored:
  `409 LOGIN_DELETED`. Limit: 5/min per parent.
- **Child login `DELETE`** deactivates the user and keeps `login_user_id`; repeating it, or deleting a
  login never made, is `204`. The access token also stops at the next request. Pending approvals and
  availability stay. Neither call sends email.
- **`DELETE /me/players/{id}`** **(proposed)** deactivates all links and the login and hides the
  profile. It is not GDPR erasure.
- **Approvals** list returns `pending`, unexpired requests only. A request of a removed child or trainer
  link is hidden, is `404`, and expires on schedule. Asking again for a purchase that is still pending
  returns the same approval if the amount is the same. A changed amount, or a switch between USD and
  tokens, closes it (`expired`) and creates a new one. If the request is no longer needed (tokens with
  the approval toggle off), asking again closes it and no approval is created.
- **Approval emails:** the parent is emailed about a new request, unless by then they can no longer see
  it or it has expired. An unverified address is not told the child's name, here or in the blocked
  ShareLink email. **Nothing is sent about the decision** (architecture R21).
- **`checkout_url`** stays `null` until a purchasing domain can start a payment.
- **Approve** errors: `404`, `403 EMAIL_NOT_VERIFIED`, `409 APPROVAL_NOT_PENDING`,
  `409 IDEMPOTENCY_KEY_REUSED`, `409 REQUEST_IN_PROGRESS` (with `Retry-After`), `402` or `409` passed
  through from the purchase, `502` from the payment provider, `503` while no domain has registered an
  executor for the subject (every subject today).

---

## [TASK-001] Trainer endpoints (2026-12-29)

**OpenAPI tag:** `trainer`. Caller: T only. The tenant always comes from the token.

| Method and path | Request | Success | Specific errors |
|:---|:---|:---|:---|
| `GET /trainer/share-links` | `PageParams`, `kind?`, `is_active?` | `200 Page[ShareLinkResponse]` | - |
| `POST /trainer/share-links` | `ShareLinkCreate` | `201 ShareLinkResponse` | - |
| `DELETE /trainer/share-links/{id}` | - | `204`, repeatable | `404` |
| `GET /trainer/players/{id}/availability` | - | `200 AvailabilityResponse` | `404` without an active link |
| `GET /trainer/coaches` | `PageParams`, `is_active=true` | `200 Page[CoachSummary]` | - |
| `GET /trainer/coaches/{id}/availability` | - | `200 AvailabilityResponse` | `404` if not an active coach here |
| `POST /trainer/coaches/{id}/deactivate` | - | `200 CoachSummary`, repeatable | `404` |

- `{id}` under `/players` is a player profile id; under `/coaches` it is `coach_profiles.id`.
- A coach link expires after 7 days and allows one use.
- After a coach is deactivated, their token still names the old trainer for up to 15 minutes, so
  `CoachScope` must check the active `coach_profiles` row on each request.

---

## [TASK-001] Public endpoints (2026-12-29)

**OpenAPI tag:** `public`. No token.

| Method and path | Success | Specific errors |
|:---|:---|:---|
| `GET /public/share-links/{code}` | `200 ShareLinkPreview` | `404 SHARE_LINK_INVALID` |

- The preview never returns `target_email`. It records an `opened` event.

---

## [TASK-001] Admin endpoints (2026-12-29)

**OpenAPI tag:** `admin-users`. Caller: SA only, never an impersonated principal. Each route is marked
`SuperAdminScope`, and every change writes an audit row.

| Method and path | Request | Success | Specific errors |
|:---|:---|:---|:---|
| `GET /admin/users` | `UserFilterParams` | `200 Page[AdminUserSummary]` | - |
| `POST /admin/users/trainers` | `TrainerProvisionRequest` | `201 TrainerProvisionResponse` | `409 EMAIL_TAKEN`, `409 SLUG_TAKEN` |
| `GET /admin/users/{id}` | - | `200 AdminUserDetail` | `404` |
| `PATCH /admin/users/{id}` | `AdminUserUpdate` | `200 AdminUserDetail` | `404`, `409 EMAIL_TAKEN`, `409 SLUG_TAKEN`, `409 USER_ERASED` |
| `POST /admin/users/{id}/deactivate` | `AdminReason` | `200 AdminUserDetail` | `404`, `409 LAST_SUPER_ADMIN`, `409 USER_ERASED` |
| `POST /admin/users/{id}/reactivate` | `AdminReason` | `200 AdminUserDetail` | `404`, `409 USER_ERASED` |
| `DELETE /admin/users/{id}` | `AdminReason` (optional body) | `204` | see below |
| `POST /admin/users/{id}/impersonate` | `AdminReason` | `200 ImpersonationResponse` | `403 CANNOT_IMPERSONATE_ADMIN`, `404`, `409 USER_NOT_ACTIVE` |

- **PATCH** never changes role or status. A new email is unverified. Sending an email for a child
  account, or trainer fields for a non-trainer, is `422`.
- **Deactivate and reactivate** are repeatable. A trainer who never set a password returns to
  `pending`.
- **Erasure** errors: `404`, `409 ALREADY_ERASED`, `409 TRAINER_STILL_ACTIVE`, `409 ACTIVE_COMMITMENTS`,
  `409 LAST_SUPER_ADMIN`.
- **Impersonation:** access tokens last 15 minutes and refresh until `expires_at` (60 minutes).

---

## [TASK-001] Router outline (2026-12-29)

```
app/api/v1/identity/
  schemas.py          # split by audience if it grows
  auth_routes.py      # /auth/*
  me_routes.py        # /me, avatar, availability, contexts, coach-profile
  parent_routes.py    # /me/players/*, /me/approvals/*
  trainer_routes.py   # /trainer/*
  public_routes.py    # /public/*
  admin_routes.py     # /admin/users/*
```

```python
@router.post(
    "/login",
    response_model=AuthResponse,
    summary="Sign in with email or username",
    responses=error_responses(401, 422, 429, 503),  # documents the ErrorResponse envelope
    dependencies=[Depends(rate_limit_login)],
)
async def login(payload: LoginRequest, service: AuthServiceDep) -> AuthResponse:
    return AuthResponse.model_validate(await service.login(payload.identifier, payload.password))
```

---

## [TASK-001] Needs confirmation (2026-12-29)

### Affects the data model

| # | Issue | Default used above |
|:---:|:---|:---|
| A1 | A refresh token must know its impersonation session, or refresh cannot stop at 60 minutes. The access token also needs a session claim, and one `jti` column cannot track several tokens | Add `refresh_tokens.impersonation_session_id` and a session id claim |
| A2 | `player_profiles` has no way to mark a dependent as deleted | Add `deleted_at` (**decided**, TASK-001 D3: built) |
| A3 | Revoking refresh tokens leaves access tokens valid for up to 15 minutes, although the design says a child password reset ends all sessions | Accept the 15 minutes (**decided**, TASK-001 P1: built). Disabling a login also stops the access token |

### Product and API behaviour

| # | Question | Default used above |
|:---:|:---|:---|
| A4 | Minimum age for self-registration? The epic forbids independent minor accounts but states no check | 18 (**decided**, TASK-001 D1: built) |
| A5 | One endpoint each for setup and reset tokens, and for verification and email-change tokens? | Shared |
| A6 | Which fields may a child edit, and may a child upload an avatar? | `school`, `timezone`. A child has an avatar, but only the parent sets it (**decided** by the user, 2026-12-30; fits Epic-01 §6, where a child updates only "limited fields", unnamed there; the epic's endpoint table says `any` for `/me/avatar`). Built (TASK-001 slice 9) |
| A7 | Should support staff be able to change credentials while impersonating? | No |
| A8 | Require the current password to change email? | Yes |
| A9 | Username format, gender values, first weekday | As in the schemas |
| A10 | Who sends the coach invitation? The epic lists no job for it | The trainer shares the code; no email (**decided**, TASK-001 D6: built) |

### Not covered by any endpoint

- An adult cannot edit their own player profile (birth date, gender, jersey number, emergency
  contact), except the name, which follows `PATCH /me`.
- A trainer cannot edit business name, address, website, or description; only a super admin can.
- A dependent without a login cannot be erased alone on a GDPR request, only with the parent.
- An avatar cannot be removed, only replaced.
- `is_public` on coach profiles has no public endpoint that reads it yet.
- `POST /trainer/coaches/{id}/deactivate` is not built yet.
