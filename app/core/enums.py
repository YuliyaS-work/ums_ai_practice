from enum import StrEnum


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


class Gender(StrEnum):
    MALE = "male"
    FEMALE = "female"
    OTHER = "other"
    UNDISCLOSED = "undisclosed"


class OneTimeTokenKind(StrEnum):
    """Matches the check constraint on `one_time_tokens.kind`."""

    EMAIL_VERIFICATION = "email_verification"
    PASSWORD_RESET = "password_reset"  # noqa: S105
    TRAINER_SETUP = "trainer_setup"
    EMAIL_CHANGE = "email_change"


class LinkSource(StrEnum):
    SHARE_LINK = "share_link"
    EVENT_REGISTRATION = "event_registration"
    COACH_INVITE = "coach_invite"
    CAMP_CONVERSION = "camp_conversion"
    ADMIN = "admin"


class LinkStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class ShareLinkKind(StrEnum):
    PLAYER_STATIC = "player_static"
    COACH_UNIQUE = "coach_unique"


class ShareLinkEventKind(StrEnum):
    OPENED = "opened"
    REGISTERED = "registered"


class AvailabilitySubject(StrEnum):
    PLAYER = "player"  # subject_id is player_profiles.id
    COACH = "coach"  # subject_id is coach_profiles.id


class ApprovalSubject(StrEnum):
    EVENT_RSVP = "event_rsvp"
    CONTENT = "content"
    TOKEN_PURCHASE = "token_purchase"  # noqa: S105


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
