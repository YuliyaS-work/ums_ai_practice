"""audit_log (partitioned, append-only) and feature_flags

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

ACTIONS = (
    "user.created",
    "user.updated",
    "user.deactivated",
    "user.reactivated",
    "user.erased",
    "trainer.created",
    "trainer.deactivated",
    "trainer.reactivated",
    "impersonation.started",
    "impersonation.ended",
    "impersonation.request",
    "feature.toggled",
    "pricing.updated",
    "conflict.overridden",
    "event.admin_edited",
    "event.admin_canceled",
    "refund.manual",
    "tokens.gifted",
    "flag.applied",
    "flag.resolved",
    "referral_rule.updated",
    "stripe.dashboard_accessed",
    "auth.refresh_reuse_detected",
    "auth.rate_limited",
)
FEATURES = ("lppp", "marketing", "camps")

APPEND_ONLY = """
CREATE FUNCTION audit_log_is_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END $$
"""

# SECURITY DEFINER lets the application role add partitions without any DDL right of its own.
CREATE_PARTITION = """
CREATE FUNCTION create_audit_partition(month date) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    first_day timestamp := date_trunc('month', month::timestamp);
    partition text := 'audit_log_' || to_char(first_day, 'YYYY_MM');
BEGIN
    IF to_regclass('public.' || partition) IS NULL THEN
        EXECUTE format(
            'CREATE TABLE public.%I PARTITION OF public.audit_log FOR VALUES FROM (%L) TO (%L)',
            partition,
            first_day AT TIME ZONE 'UTC',
            (first_day + interval '1 month') AT TIME ZONE 'UTC'
        );
        -- Writes go through the parent, so the application needs no grant on the partition.
        EXECUTE format('REVOKE ALL ON public.%I FROM app', partition);
    END IF;
    RETURN partition;
END $$
"""


def upgrade() -> None:
    bind = op.get_bind()
    postgresql.ENUM(*ACTIONS, name="audit_action").create(bind)
    postgresql.ENUM(*FEATURES, name="feature").create(bind)

    op.create_table(
        "audit_log",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "action",
            postgresql.ENUM(*ACTIONS, name="audit_action", create_type=False),
            nullable=False,
        ),
        sa.Column("actor_user_id", sa.Uuid(), nullable=False),
        sa.Column("impersonated_user_id", sa.Uuid(), nullable=True),
        sa.Column("subject_type", sa.String(), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=True),
        sa.Column("trainer_id", sa.Uuid(), nullable=True),
        sa.Column(
            "details", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("request_id", sa.String(), nullable=False),
        sa.Column("ip_hash", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id", "occurred_at", name="pk_audit_log"),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_audit_log_actor_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["impersonated_user_id"],
            ["users.id"],
            name="fk_audit_log_impersonated_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["trainer_id"],
            ["trainer_profiles.user_id"],
            name="fk_audit_log_trainer_id_trainer_profiles",
            ondelete="RESTRICT",
        ),
        postgresql_partition_by="RANGE (occurred_at)",
    )
    op.create_index("ix_audit_time", "audit_log", [sa.text("occurred_at DESC")])
    op.create_index("ix_audit_actor", "audit_log", ["actor_user_id", sa.text("occurred_at DESC")])
    op.create_index("ix_audit_subject", "audit_log", ["subject_type", "subject_id"])
    op.create_index("ix_audit_trainer", "audit_log", ["trainer_id", sa.text("occurred_at DESC")])
    op.create_index("ix_audit_details", "audit_log", ["details"], postgresql_using="gin")

    op.execute(APPEND_ONLY)
    op.execute(
        "CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log "
        "FOR EACH ROW EXECUTE FUNCTION audit_log_is_append_only()"
    )
    op.execute(
        "CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log "
        "FOR EACH STATEMENT EXECUTE FUNCTION audit_log_is_append_only()"
    )
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM app")

    op.execute(CREATE_PARTITION)
    op.execute("REVOKE ALL ON FUNCTION create_audit_partition(date) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION create_audit_partition(date) TO app")
    for offset in range(3):
        op.execute(
            "SELECT create_audit_partition("
            f"(date_trunc('month', now()) + interval '{offset} month')::date)"
        )

    op.create_table(
        "feature_flags",
        sa.Column("trainer_id", sa.Uuid(), nullable=False),
        sa.Column(
            "feature",
            postgresql.ENUM(*FEATURES, name="feature", create_type=False),
            nullable=False,
        ),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("updated_by_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("trainer_id", "feature", name="pk_feature_flags"),
        sa.ForeignKeyConstraint(
            ["trainer_id"],
            ["trainer_profiles.user_id"],
            name="fk_feature_flags_trainer_id_trainer_profiles",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_feature_flags_updated_by_user_id_users",
            ondelete="RESTRICT",
        ),
    )


def downgrade() -> None:
    op.drop_table("feature_flags")
    op.drop_table("audit_log")
    op.execute("DROP FUNCTION create_audit_partition(date)")
    op.execute("DROP FUNCTION audit_log_is_append_only()")
    postgresql.ENUM(name="feature").drop(op.get_bind())
    postgresql.ENUM(name="audit_action").drop(op.get_bind())
