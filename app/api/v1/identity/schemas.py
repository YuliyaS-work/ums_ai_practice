from datetime import date, datetime, time
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StrictBool,
    field_validator,
    model_validator,
)

from app.core.enums import (
    ApprovalStatus,
    ApprovalSubject,
    Gender,
    LinkSource,
    LinkStatus,
    Role,
    ShareLinkKind,
    UserStatus,
)
from app.core.timezones import require_timezone
from app.services.avatar_service import MAX_AVATAR_BYTES
from app.services.registration_service import Registration


def _storable(value: str) -> str:
    """PostgreSQL refuses NUL, and a lone surrogate cannot be encoded for hashing."""
    if any(c == "\x00" or "\ud800" <= c <= "\udfff" for c in value):
        raise ValueError("Contains characters that are not allowed")
    return value


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="before")
    @classmethod
    def storable_text(cls, value: object) -> object:
        return _storable(value) if isinstance(value, str) else value


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# SecretStr is never stripped. New-password strength is checked in `core/security`.
SuppliedPassword = Annotated[SecretStr, Field(min_length=1, max_length=128)]


class LoginRequest(RequestModel):
    identifier: str = Field(min_length=3, max_length=254, description="Email or username")
    password: SuppliedPassword


class RefreshRequest(RequestModel):
    refresh_token: str = Field(min_length=20, max_length=200)


def _deliverable(email: str) -> str:
    # A non-ASCII domain can be sent as punycode. A local part has no such form.
    if not email.rpartition("@")[0].isascii():
        raise ValueError("The part before @ must use ASCII characters only")
    return email


Email = Annotated[EmailStr, Field(max_length=254), AfterValidator(_deliverable)]
Name = Annotated[str, Field(min_length=1, max_length=100)]
Phone = Annotated[str, Field(pattern=r"^\+[1-9]\d{6,14}$")]
Slug = Annotated[str, Field(min_length=3, max_length=63, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]


class TrainerProvisionRequest(RequestModel):
    email: Email
    first_name: Name
    last_name: Name
    phone: Phone | None = None
    business_name: str = Field(min_length=1, max_length=200)
    slug: Slug


class TrainerProvisionResponse(ResponseModel):
    id: UUID
    email: str  # plain str on output, as in MeResponse
    business_name: str
    slug: str
    status: UserStatus


# Opaque: only its hash is ever looked up.
OneTimeTokenValue = Annotated[str, Field(min_length=20, max_length=200)]


class PasswordResetRequest(RequestModel):
    identifier: str = Field(min_length=3, max_length=254, description="Email or username")


class PasswordResetConfirm(RequestModel):
    token: OneTimeTokenValue
    new_password: SuppliedPassword


class PasswordChangeRequest(RequestModel):
    current_password: SuppliedPassword
    new_password: SuppliedPassword


class VerifyEmailRequest(RequestModel):
    token: OneTimeTokenValue


class TokenPair(ResponseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int = Field(description="Access token lifetime in seconds", examples=[900])


class ProfileOut(ResponseModel):
    first_name: str
    last_name: str
    phone: str | None
    school: str | None
    timezone: str
    avatar_url: str | None


class MeResponse(ResponseModel):
    id: UUID
    role: Role
    status: UserStatus
    # Plain str on output: re-validating a stored address could turn a read into a 500.
    email: str | None
    username: str | None
    is_email_verified: bool
    must_change_password: bool
    is_child: bool
    trainer_id: UUID | None
    player_profile_id: UUID | None
    impersonated_by: UUID | None
    profile: ProfileOut


Timezone = Annotated[str, AfterValidator(require_timezone)]


class UpdateMeRequest(RequestModel):
    first_name: Name | None = None
    last_name: Name | None = None
    phone: Phone | None = None
    school: str | None = Field(default=None, max_length=200)
    timezone: Timezone | None = None

    @field_validator("first_name", "last_name", "timezone")
    @classmethod
    def not_null(cls, value: object) -> object:  # runs only for supplied fields
        if value is None:
            raise ValueError("Cannot be null")
        return value


class AvatarUploadRequest(RequestModel):
    content_type: Literal["image/jpeg", "image/png", "image/webp"]
    size_bytes: int = Field(gt=0, le=MAX_AVATAR_BYTES)


class UploadTicket(ResponseModel):
    upload_url: str
    method: Literal["PUT"] = "PUT"
    headers: dict[str, str]
    key: str
    expires_at: datetime


class UploadConfirmRequest(RequestModel):
    key: str = Field(min_length=1, max_length=512)


class AuthResponse(ResponseModel):
    tokens: TokenPair
    user: MeResponse


class PageParams(RequestModel):
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=200)


class Page[T](ResponseModel):
    items: list[T]
    next_cursor: str | None
    has_more: bool


class ShareLinkFilter(PageParams):
    kind: ShareLinkKind | None = None
    is_active: bool | None = None


class ShareLinkCreate(RequestModel):
    kind: ShareLinkKind
    target_email: Email | None = None

    @model_validator(mode="after")
    def email_for_coach_links_only(self) -> "ShareLinkCreate":
        if (self.kind is ShareLinkKind.COACH_UNIQUE) != (self.target_email is not None):
            raise ValueError("target_email is required for coach links and forbidden otherwise")
        return self


class ShareLinkResponse(ResponseModel):
    id: UUID
    code: str
    kind: ShareLinkKind
    target_email: str | None
    expires_at: datetime | None
    max_uses: int | None
    use_count: int
    is_active: bool
    created_at: datetime


class ShareLinkPreview(ResponseModel):
    business_name: str
    kind: ShareLinkKind


class RegisterRequest(RequestModel):
    """Which fields are required depends on the invitation: the service checks."""

    email: Email | None = None
    password: SuppliedPassword | None = None
    first_name: Name | None = None
    last_name: Name | None = None
    birth_date: date | None = None
    gender: Gender | None = None
    player_profile_ids: list[UUID] | None = Field(default=None, max_length=50)
    personal_data_consent: StrictBool | None = Field(
        default=None, description="Required, and must be true, to create an account"
    )

    def to_registration(self) -> Registration:
        data = self.model_dump()
        if self.password is not None:
            data["password"] = self.password.get_secret_value()
        return Registration(**data)


class RedeemResponse(ResponseModel):
    trainer_id: UUID
    player_profile_ids: list[UUID]


class TrainerLinkOut(ResponseModel):
    trainer_id: UUID
    business_name: str
    source: LinkSource
    status: LinkStatus
    linked_at: datetime


class ChildLoginOut(ResponseModel):
    username: str
    is_active: bool


# No "@", so a username never looks like an email address.
Username = Annotated[
    str, Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
]


class ChildLoginRequest(RequestModel):
    username: Username = Field(repr=False)
    password: SuppliedPassword


class DependentCreate(RequestModel):
    display_name: Name
    birth_date: date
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

    @field_validator("display_name", "birth_date", "gender", "token_spend_requires_approval")
    @classmethod
    def not_null(cls, value: object) -> object:  # runs only for supplied fields
        if value is None:
            raise ValueError("Cannot be null")
        return value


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
    avatar_url: str | None
    login: ChildLoginOut | None
    trainers: list[TrainerLinkOut]


class AddTrainerRequest(RequestModel):
    trainer_id: UUID


class ProfileRefOut(ResponseModel):
    id: UUID
    display_name: str


class TrainerContextOut(ResponseModel):
    trainer_id: UUID
    business_name: str
    logo_url: str | None
    player_profiles: list[ProfileRefOut]


class ApprovalResponse(ResponseModel):
    id: UUID
    player_profile_id: UUID
    subject_type: ApprovalSubject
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
    parent_note: str | None = Field(default=None, max_length=500, repr=False)


class AvailabilityWindowModel(RequestModel):
    model_config = ConfigDict(from_attributes=True)

    weekday: int = Field(ge=0, le=6, description="0 = Monday")
    start_time: time
    end_time: time
    is_available: bool = True

    @model_validator(mode="after")
    def ordered_local_times(self) -> Self:
        if self.start_time.tzinfo or self.end_time.tzinfo:
            raise ValueError("Times are local: no offset")
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be before end_time")
        return self


class AvailabilityRequest(RequestModel):
    windows: list[AvailabilityWindowModel] = Field(max_length=100)  # the full week; [] clears


class AvailabilityResponse(ResponseModel):
    timezone: str
    windows: list[AvailabilityWindowModel]


# `storable_text` does not look inside lists, so list items are checked here.
Certification = Annotated[str, Field(min_length=1, max_length=200), AfterValidator(_storable)]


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
    certifications: list[Certification] | None = Field(default=None, max_length=20)
    is_public: bool | None = None

    @field_validator("certifications", "is_public")
    @classmethod
    def not_null(cls, value: object) -> object:  # runs only for supplied fields
        if value is None:
            raise ValueError("Cannot be null")
        return value


class CoachFilter(PageParams):
    is_active: bool = True


class CoachSummary(CoachProfileOut):
    user_id: UUID
    first_name: str
    last_name: str
    email: str  # plain str on output, as in MeResponse
    phone: str | None
