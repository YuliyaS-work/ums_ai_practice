"""purchase approvals and weekly availability

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

ENUMS = {
    "availability_subject": ("player", "coach"),
    "approval_subject": ("event_rsvp", "content", "token_purchase"),
    "approval_status": ("pending", "approved", "denied", "expired"),
}


def enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(*ENUMS[name], name=name, create_type=False)


def fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    referred = target.split(".")[0]
    return sa.ForeignKeyConstraint(
        [column], [target], name=f"fk_{table}_{column}_{referred}"[:63], ondelete="RESTRICT"
    )


def upgrade() -> None:
    for name, values in ENUMS.items():
        postgresql.ENUM(*values, name=name).create(op.get_bind())

    op.create_table(
        "availability_windows",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("subject_type", enum("availability_subject"), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("weekday", sa.SmallInteger(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column("is_available", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.PrimaryKeyConstraint("id", name="pk_availability_windows"),
        sa.CheckConstraint("start_time < end_time", name=op.f("ck_availability_windows_ordered")),
        sa.CheckConstraint("weekday BETWEEN 0 AND 6", name=op.f("ck_availability_windows_weekday")),
    )
    op.create_index(
        "ix_availability_subject",
        "availability_windows",
        ["subject_type", "subject_id", "weekday"],
    )
    # Models cannot express either of these.
    op.execute("CREATE TYPE timerange AS RANGE (subtype = time)")
    op.execute(
        "ALTER TABLE availability_windows ADD CONSTRAINT ex_availability_windows_no_overlap "
        "EXCLUDE USING gist (subject_type WITH =, subject_id WITH =, weekday WITH =, "
        "timerange(start_time, end_time) WITH &&)"
    )

    op.create_table(
        "purchase_approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("player_profile_id", sa.Uuid(), nullable=False),
        sa.Column("parent_user_id", sa.Uuid(), nullable=False),
        sa.Column("trainer_id", sa.Uuid(), nullable=False),
        sa.Column("subject_type", enum("approval_subject"), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=True),
        sa.Column("token_amount", sa.Integer(), nullable=True),
        sa.Column("status", enum("approval_status"), nullable=False, server_default="pending"),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("parent_note", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_purchase_approvals"),
        fk("purchase_approvals", "player_profile_id", "player_profiles.id"),
        fk("purchase_approvals", "parent_user_id", "users.id"),
        fk("purchase_approvals", "trainer_id", "trainer_profiles.user_id"),
        sa.CheckConstraint(
            "num_nonnulls(amount_cents, token_amount) = 1 "
            "AND coalesce(amount_cents, token_amount) > 0",
            name=op.f("ck_purchase_approvals_one_amount"),
        ),
    )
    op.create_index(
        "ix_purchase_approvals_parent_user_id", "purchase_approvals", ["parent_user_id"]
    )
    op.create_index("ix_purchase_approvals_pending", "purchase_approvals", ["status", "expires_at"])
    op.create_index(
        "uq_purchase_approvals_open",
        "purchase_approvals",
        ["player_profile_id", "subject_type", "subject_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_table("purchase_approvals")
    op.drop_table("availability_windows")
    op.execute("DROP TYPE timerange")
    for name in ENUMS:
        postgresql.ENUM(name=name).drop(op.get_bind())
