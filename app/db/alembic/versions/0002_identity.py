"""identity tables

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

ENUMS = {
    "user_role": ("super_admin", "trainer", "coach", "player"),
    "user_status": ("pending", "active", "inactive", "deleted"),
    "gender": ("male", "female", "other", "undisclosed"),
    "link_source": (
        "share_link",
        "event_registration",
        "coach_invite",
        "camp_conversion",
        "admin",
    ),
    "link_status": ("active", "inactive"),
}


def enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(*ENUMS[name], name=name, create_type=False)


def uuid(name: str, *, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.Uuid(), nullable=nullable)


def string(name: str, *, nullable: bool = False, default: str | None = None) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.String(), nullable=nullable, server_default=default)


def citext(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, postgresql.CITEXT(), nullable=True)


def boolean(name: str, default: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.text(default))


def moment(name: str, *, nullable: bool = True) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def now_column(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def timestamps() -> list[sa.Column]:  # type: ignore[type-arg]
    return [now_column("created_at"), now_column("updated_at")]


def fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    referred = target.split(".")[0]
    return sa.ForeignKeyConstraint(
        [column], [target], name=f"fk_{table}_{column}_{referred}"[:63], ondelete="RESTRICT"
    )


def pk(table: str, column: str = "id") -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint(column, name=f"pk_{table}")


def unique(table: str, *columns: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint(*columns, name=f"uq_{table}_{'_'.join(columns)}")


def upgrade() -> None:
    bind = op.get_bind()
    for name, values in ENUMS.items():
        postgresql.ENUM(*values, name=name).create(bind)

    op.create_table(
        "users",
        uuid("id"),
        citext("email"),
        citext("username"),
        string("password_hash"),
        sa.Column("role", enum("user_role"), nullable=False),
        sa.Column("status", enum("user_status"), nullable=False, server_default="pending"),
        boolean("is_email_verified", "false"),
        boolean("must_change_password", "false"),
        moment("last_login_at"),
        moment("deleted_at"),
        *timestamps(),
        pk("users"),
        unique("users", "email"),
        unique("users", "username"),
        sa.CheckConstraint(
            "email IS NOT NULL OR username IS NOT NULL", name=op.f("ck_users_has_identifier")
        ),
        sa.CheckConstraint(
            "role = 'player' OR email IS NOT NULL", name=op.f("ck_users_email_unless_player")
        ),
    )
    op.create_index("ix_users_role_status", "users", ["role", "status"])

    op.create_table(
        "profiles",
        uuid("user_id"),
        string("first_name"),
        string("last_name"),
        string("phone", nullable=True),
        string("avatar_key", nullable=True),
        string("school", nullable=True),
        string("timezone", default="UTC"),
        *timestamps(),
        pk("profiles", "user_id"),
        fk("profiles", "user_id", "users.id"),
    )

    op.create_table(
        "trainer_profiles",
        uuid("user_id"),
        string("business_name"),
        string("slug"),
        string("address", nullable=True),
        string("website", nullable=True),
        string("description", nullable=True),
        string("logo_key", nullable=True),
        sa.Column("brand_primary_color", sa.CHAR(7), nullable=True),
        sa.Column("brand_secondary_color", sa.CHAR(7), nullable=True),
        *timestamps(),
        pk("trainer_profiles", "user_id"),
        fk("trainer_profiles", "user_id", "users.id"),
        unique("trainer_profiles", "slug"),
        sa.CheckConstraint(
            "brand_primary_color ~ '^#[0-9A-Fa-f]{6}$'",
            name=op.f("ck_trainer_profiles_primary_color_hex"),
        ),
        sa.CheckConstraint(
            "brand_secondary_color ~ '^#[0-9A-Fa-f]{6}$'",
            name=op.f("ck_trainer_profiles_secondary_color_hex"),
        ),
    )

    op.create_table(
        "coach_profiles",
        uuid("id"),
        uuid("user_id"),
        uuid("trainer_id"),
        string("bio", nullable=True),
        string("credentials", nullable=True),
        sa.Column(
            "certifications",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        boolean("is_public", "false"),
        boolean("is_active", "true"),
        now_column("joined_at"),
        *timestamps(),
        pk("coach_profiles"),
        fk("coach_profiles", "user_id", "users.id"),
        fk("coach_profiles", "trainer_id", "trainer_profiles.user_id"),
    )
    op.create_index(
        "uq_coach_one_active_trainer",
        "coach_profiles",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )
    op.create_index("ix_coach_profiles_trainer_id", "coach_profiles", ["trainer_id"])

    op.create_table(
        "player_profiles",
        uuid("id"),
        uuid("owner_user_id"),
        uuid("login_user_id", nullable=True),
        string("display_name"),
        sa.Column("birth_date", sa.Date(), nullable=False),
        sa.Column("gender", enum("gender"), nullable=False),
        string("school", nullable=True),
        string("jersey_number", nullable=True),
        boolean("is_dependent", "false"),
        string("emergency_contact_name", nullable=True),
        string("emergency_contact_phone", nullable=True),
        boolean("token_spend_requires_approval", "true"),
        *timestamps(),
        pk("player_profiles"),
        fk("player_profiles", "owner_user_id", "users.id"),
        fk("player_profiles", "login_user_id", "users.id"),
        unique("player_profiles", "login_user_id"),
    )
    op.create_index("ix_player_profiles_owner_user_id", "player_profiles", ["owner_user_id"])

    op.create_table(
        "trainer_player_links",
        uuid("id"),
        uuid("trainer_id"),
        uuid("player_profile_id"),
        sa.Column("source", enum("link_source"), nullable=False),
        sa.Column("status", enum("link_status"), nullable=False, server_default="active"),
        string("skill_level", nullable=True),
        now_column("linked_at"),
        *timestamps(),
        pk("trainer_player_links"),
        fk("trainer_player_links", "trainer_id", "trainer_profiles.user_id"),
        fk("trainer_player_links", "player_profile_id", "player_profiles.id"),
        unique("trainer_player_links", "trainer_id", "player_profile_id"),
    )
    op.create_index("ix_tpl_trainer_status", "trainer_player_links", ["trainer_id", "status"])
    op.create_index("ix_tpl_player_profile_id", "trainer_player_links", ["player_profile_id"])

    op.create_table(
        "refresh_tokens",
        uuid("id"),
        uuid("user_id"),
        uuid("family_id"),
        string("token_hash"),
        moment("expires_at", nullable=False),
        moment("consumed_at"),
        moment("revoked_at"),
        string("user_agent_hash", nullable=True),
        string("ip_hash", nullable=True),
        *timestamps(),
        pk("refresh_tokens"),
        fk("refresh_tokens", "user_id", "users.id"),
        unique("refresh_tokens", "token_hash"),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])
    op.create_index(
        "ix_refresh_family",
        "refresh_tokens",
        ["family_id"],
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    op.create_table(
        "one_time_tokens",
        uuid("id"),
        uuid("user_id"),
        string("kind"),
        string("token_hash"),
        citext("new_email"),
        moment("expires_at", nullable=False),
        moment("consumed_at"),
        *timestamps(),
        pk("one_time_tokens"),
        fk("one_time_tokens", "user_id", "users.id"),
        unique("one_time_tokens", "token_hash"),
        sa.CheckConstraint(
            "kind IN ('email_verification', 'password_reset', 'trainer_setup', 'email_change')",
            name=op.f("ck_one_time_tokens_kind"),
        ),
    )
    op.create_index("ix_one_time_tokens_user_id", "one_time_tokens", ["user_id"])


def downgrade() -> None:
    for table in (
        "one_time_tokens",
        "refresh_tokens",
        "trainer_player_links",
        "player_profiles",
        "coach_profiles",
        "trainer_profiles",
        "profiles",
        "users",
    ):
        op.drop_table(table)
    for name in ENUMS:
        postgresql.ENUM(name=name).drop(op.get_bind())
