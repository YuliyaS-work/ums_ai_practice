from datetime import date, datetime, time
from uuid import UUID

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import (
    ApprovalStatus,
    ApprovalSubject,
    AvailabilitySubject,
    Gender,
    LinkSource,
    LinkStatus,
    Role,
    ShareLinkEventKind,
    ShareLinkKind,
    UserStatus,
)
from app.core.ids import new_id
from app.db.base import Base, Timestamps, pg_enum


def user_fk() -> ForeignKey:
    return ForeignKey("users.id", ondelete="RESTRICT")


def trainer_fk() -> ForeignKey:
    return ForeignKey("trainer_profiles.user_id", ondelete="RESTRICT")


class User(Timestamps, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email IS NOT NULL OR username IS NOT NULL", name="has_identifier"),
        CheckConstraint("role = 'player' OR email IS NOT NULL", name="email_unless_player"),
        Index("ix_users_role_status", "role", "status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    email: Mapped[str | None] = mapped_column(CITEXT, unique=True)
    username: Mapped[str | None] = mapped_column(CITEXT, unique=True)
    password_hash: Mapped[str]
    role: Mapped[Role] = mapped_column(pg_enum(Role, "user_role"))
    status: Mapped[UserStatus] = mapped_column(
        pg_enum(UserStatus, "user_status"), default=UserStatus.PENDING, server_default="pending"
    )
    is_email_verified: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    must_change_password: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set once, by self-registration. Null for every account created another way.
    personal_data_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Profile(Timestamps, Base):
    __tablename__ = "profiles"

    user_id: Mapped[UUID] = mapped_column(user_fk(), primary_key=True)
    first_name: Mapped[str]
    last_name: Mapped[str]
    phone: Mapped[str | None]
    avatar_key: Mapped[str | None]
    school: Mapped[str | None]
    timezone: Mapped[str] = mapped_column(default="UTC", server_default="UTC")


class TrainerProfile(Timestamps, Base):
    __tablename__ = "trainer_profiles"
    __table_args__ = (
        CheckConstraint("brand_primary_color ~ '^#[0-9A-Fa-f]{6}$'", name="primary_color_hex"),
        CheckConstraint("brand_secondary_color ~ '^#[0-9A-Fa-f]{6}$'", name="secondary_color_hex"),
    )

    user_id: Mapped[UUID] = mapped_column(user_fk(), primary_key=True)
    business_name: Mapped[str]
    slug: Mapped[str] = mapped_column(unique=True)
    address: Mapped[str | None]
    website: Mapped[str | None]
    description: Mapped[str | None]
    logo_key: Mapped[str | None]
    brand_primary_color: Mapped[str | None] = mapped_column(CHAR(7))
    brand_secondary_color: Mapped[str | None] = mapped_column(CHAR(7))


class CoachProfile(Timestamps, Base):
    __tablename__ = "coach_profiles"
    __table_args__ = (
        Index(
            "uq_coach_one_active_trainer",
            "user_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
        Index("ix_coach_profiles_trainer_id", "trainer_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[UUID] = mapped_column(user_fk())
    trainer_id: Mapped[UUID] = mapped_column(trainer_fk())
    bio: Mapped[str | None]
    credentials: Mapped[str | None]
    certifications: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    is_public: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlayerProfile(Timestamps, Base):
    __tablename__ = "player_profiles"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    owner_user_id: Mapped[UUID] = mapped_column(user_fk(), index=True)
    login_user_id: Mapped[UUID | None] = mapped_column(user_fk(), unique=True)
    display_name: Mapped[str]
    birth_date: Mapped[date]
    gender: Mapped[Gender] = mapped_column(pg_enum(Gender, "gender"))
    school: Mapped[str | None]
    jersey_number: Mapped[str | None]
    avatar_key: Mapped[str | None]
    is_dependent: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    emergency_contact_name: Mapped[str | None]
    emergency_contact_phone: Mapped[str | None]
    token_spend_requires_approval: Mapped[bool] = mapped_column(
        default=True, server_default=text("true")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TrainerPlayerLink(Timestamps, Base):
    """The tenancy join: an active row means this player belongs to this tenant."""

    __tablename__ = "trainer_player_links"
    __table_args__ = (
        UniqueConstraint("trainer_id", "player_profile_id"),
        Index("ix_tpl_trainer_status", "trainer_id", "status"),
        Index("ix_tpl_player_profile_id", "player_profile_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    trainer_id: Mapped[UUID] = mapped_column(trainer_fk())
    player_profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("player_profiles.id", ondelete="RESTRICT")
    )
    source: Mapped[LinkSource] = mapped_column(pg_enum(LinkSource, "link_source"))
    status: Mapped[LinkStatus] = mapped_column(
        pg_enum(LinkStatus, "link_status"), default=LinkStatus.ACTIVE, server_default="active"
    )
    skill_level: Mapped[str | None]
    share_link_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("share_links.id", ondelete="RESTRICT")
    )
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RefreshToken(Timestamps, Base):
    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("ix_refresh_family", "family_id", postgresql_where=text("revoked_at IS NULL")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[UUID] = mapped_column(user_fk(), index=True)
    family_id: Mapped[UUID]
    token_hash: Mapped[str] = mapped_column(unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_agent_hash: Mapped[str | None]
    ip_hash: Mapped[str | None]


class OneTimeToken(Timestamps, Base):
    """Verification, password reset, trainer setup, and email change. Used from slice 4."""

    __tablename__ = "one_time_tokens"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('email_verification', 'password_reset', 'trainer_setup', 'email_change')",
            name="kind",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[UUID] = mapped_column(user_fk(), index=True)
    kind: Mapped[str]
    token_hash: Mapped[str] = mapped_column(unique=True)
    new_email: Mapped[str | None] = mapped_column(CITEXT)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ShareLink(Timestamps, Base):
    __tablename__ = "share_links"
    __table_args__ = (
        CheckConstraint(
            "kind <> 'player_static' OR "
            "(expires_at IS NULL AND max_uses IS NULL AND target_email IS NULL)",
            name="static_unlimited",
        ),
        # target_email is required by the service only: erasure must be able to clear it.
        CheckConstraint(
            "kind <> 'coach_unique' OR (expires_at IS NOT NULL AND max_uses IS NOT NULL "
            "AND max_uses = 1 AND use_count <= 1)",
            name="coach_single_use",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(unique=True)
    trainer_id: Mapped[UUID] = mapped_column(trainer_fk(), index=True)
    created_by_user_id: Mapped[UUID] = mapped_column(user_fk())
    kind: Mapped[ShareLinkKind] = mapped_column(pg_enum(ShareLinkKind, "share_link_kind"))
    target_email: Mapped[str | None] = mapped_column(CITEXT)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    max_uses: Mapped[int | None]
    use_count: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))


class ShareLinkEvent(Base):
    __tablename__ = "share_link_events"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    share_link_id: Mapped[UUID] = mapped_column(
        ForeignKey("share_links.id", ondelete="RESTRICT"), index=True
    )
    kind: Mapped[ShareLinkEventKind] = mapped_column(
        pg_enum(ShareLinkEventKind, "share_link_event_kind")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    user_agent_hash: Mapped[str | None]
    ip_hash: Mapped[str | None]


class AvailabilityWindow(Base):
    """Migration 0006 adds the exclusion constraint that refuses overlaps."""

    __tablename__ = "availability_windows"
    __table_args__ = (
        CheckConstraint("start_time < end_time", name="ordered"),
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday"),
        Index("ix_availability_subject", "subject_type", "subject_id", "weekday"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    subject_type: Mapped[AvailabilitySubject] = mapped_column(
        pg_enum(AvailabilitySubject, "availability_subject")
    )
    subject_id: Mapped[UUID]
    weekday: Mapped[int] = mapped_column(SmallInteger)  # 0 = Monday
    start_time: Mapped[time] = mapped_column(Time)
    end_time: Mapped[time] = mapped_column(Time)
    is_available: Mapped[bool] = mapped_column(default=True, server_default=text("true"))


class PurchaseApproval(Base):
    __tablename__ = "purchase_approvals"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(amount_cents, token_amount) = 1 "
            "AND coalesce(amount_cents, token_amount) > 0",
            name="one_amount",
        ),
        Index("ix_purchase_approvals_pending", "status", "expires_at"),
        Index(
            "uq_purchase_approvals_open",
            "player_profile_id",
            "subject_type",
            "subject_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    player_profile_id: Mapped[UUID] = mapped_column(
        ForeignKey("player_profiles.id", ondelete="RESTRICT")
    )
    parent_user_id: Mapped[UUID] = mapped_column(user_fk(), index=True)
    trainer_id: Mapped[UUID] = mapped_column(trainer_fk())
    subject_type: Mapped[ApprovalSubject] = mapped_column(
        pg_enum(ApprovalSubject, "approval_subject")
    )
    subject_id: Mapped[UUID]
    amount_cents: Mapped[int | None]
    token_amount: Mapped[int | None]
    status: Mapped[ApprovalStatus] = mapped_column(
        pg_enum(ApprovalStatus, "approval_status"),
        default=ApprovalStatus.PENDING,
        server_default="pending",
    )
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # from Clock
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    parent_note: Mapped[str | None]
