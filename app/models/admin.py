from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ids import new_id
from app.db.base import Base, pg_enum


class AuditAction(StrEnum):
    """Closed set from Epic-07 section 10."""

    USER_CREATED = "user.created"
    USER_UPDATED = "user.updated"
    USER_DEACTIVATED = "user.deactivated"
    USER_REACTIVATED = "user.reactivated"
    USER_ERASED = "user.erased"
    TRAINER_CREATED = "trainer.created"
    TRAINER_DEACTIVATED = "trainer.deactivated"
    TRAINER_REACTIVATED = "trainer.reactivated"
    IMPERSONATION_STARTED = "impersonation.started"
    IMPERSONATION_ENDED = "impersonation.ended"
    IMPERSONATION_REQUEST = "impersonation.request"
    FEATURE_TOGGLED = "feature.toggled"
    PRICING_UPDATED = "pricing.updated"
    CONFLICT_OVERRIDDEN = "conflict.overridden"
    EVENT_ADMIN_EDITED = "event.admin_edited"
    EVENT_ADMIN_CANCELED = "event.admin_canceled"
    REFUND_MANUAL = "refund.manual"
    TOKENS_GIFTED = "tokens.gifted"
    FLAG_APPLIED = "flag.applied"
    FLAG_RESOLVED = "flag.resolved"
    REFERRAL_RULE_UPDATED = "referral_rule.updated"
    STRIPE_DASHBOARD_ACCESSED = "stripe.dashboard_accessed"
    REFRESH_REUSE_DETECTED = "auth.refresh_reuse_detected"
    RATE_LIMITED = "auth.rate_limited"


class Feature(StrEnum):
    LPPP = "lppp"
    MARKETING = "marketing"
    CAMPS = "camps"


class AuditLog(Base):
    """Append-only. Partitioned by month; the primary key must include the partition key."""

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_time", text("occurred_at DESC")),
        Index("ix_audit_actor", "actor_user_id", text("occurred_at DESC")),
        Index("ix_audit_subject", "subject_type", "subject_id"),
        Index("ix_audit_trainer", "trainer_id", text("occurred_at DESC")),
        Index("ix_audit_details", "details", postgresql_using="gin"),
        {"postgresql_partition_by": "RANGE (occurred_at)"},
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=new_id)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, server_default=func.now()
    )
    action: Mapped[AuditAction] = mapped_column(pg_enum(AuditAction, "audit_action"))
    actor_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    impersonated_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    subject_type: Mapped[str]
    subject_id: Mapped[UUID | None]
    trainer_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("trainer_profiles.user_id", ondelete="RESTRICT")
    )
    details: Mapped[dict[str, object]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    request_id: Mapped[str]
    ip_hash: Mapped[str | None]


class FeatureFlag(Base):
    """A missing row means enabled, so only deviations are stored."""

    __tablename__ = "feature_flags"

    trainer_id: Mapped[UUID] = mapped_column(
        ForeignKey("trainer_profiles.user_id", ondelete="RESTRICT"), primary_key=True
    )
    feature: Mapped[Feature] = mapped_column(pg_enum(Feature, "feature"), primary_key=True)
    is_enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    updated_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
