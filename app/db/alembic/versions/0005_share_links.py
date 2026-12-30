"""share links, their events, and soft deletion of dependents

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

ENUMS = {
    "share_link_kind": ("player_static", "coach_unique"),
    "share_link_event_kind": ("opened", "registered"),
}
LINK_FK = "fk_trainer_player_links_share_link_id_share_links"


def enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(*ENUMS[name], name=name, create_type=False)


def now_column(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    referred = target.split(".")[0]
    return sa.ForeignKeyConstraint(
        [column], [target], name=f"fk_{table}_{column}_{referred}"[:63], ondelete="RESTRICT"
    )


def upgrade() -> None:
    for name, values in ENUMS.items():
        postgresql.ENUM(*values, name=name).create(op.get_bind())

    op.create_table(
        "share_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("trainer_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", enum("share_link_kind"), nullable=False),
        sa.Column("target_email", postgresql.CITEXT(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("max_uses", sa.Integer(), nullable=True),
        sa.Column("use_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        now_column("created_at"),
        now_column("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_share_links"),
        sa.UniqueConstraint("code", name="uq_share_links_code"),
        fk("share_links", "trainer_id", "trainer_profiles.user_id"),
        fk("share_links", "created_by_user_id", "users.id"),
        sa.CheckConstraint(
            "kind <> 'player_static' OR "
            "(expires_at IS NULL AND max_uses IS NULL AND target_email IS NULL)",
            name=op.f("ck_share_links_static_unlimited"),
        ),
        sa.CheckConstraint(
            "kind <> 'coach_unique' OR (expires_at IS NOT NULL AND max_uses IS NOT NULL "
            "AND max_uses = 1 AND use_count <= 1)",
            name=op.f("ck_share_links_coach_single_use"),
        ),
    )
    op.create_index("ix_share_links_trainer_id", "share_links", ["trainer_id"])

    op.create_table(
        "share_link_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("share_link_id", sa.Uuid(), nullable=False),
        sa.Column("kind", enum("share_link_event_kind"), nullable=False),
        now_column("occurred_at"),
        sa.Column("user_agent_hash", sa.String(), nullable=True),
        sa.Column("ip_hash", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_share_link_events"),
        fk("share_link_events", "share_link_id", "share_links.id"),
    )
    op.create_index("ix_share_link_events_share_link_id", "share_link_events", ["share_link_id"])

    op.add_column("player_profiles", sa.Column("deleted_at", sa.DateTime(timezone=True)))
    op.add_column("trainer_player_links", sa.Column("share_link_id", sa.Uuid()))
    op.create_foreign_key(
        LINK_FK,
        "trainer_player_links",
        "share_links",
        ["share_link_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_column("trainer_player_links", "share_link_id")  # takes the foreign key with it
    op.drop_column("player_profiles", "deleted_at")
    op.drop_table("share_link_events")
    op.drop_table("share_links")
    for name in ENUMS:
        postgresql.ENUM(name=name).drop(op.get_bind())
