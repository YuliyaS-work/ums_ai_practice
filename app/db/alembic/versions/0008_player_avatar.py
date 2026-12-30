"""player_profiles.avatar_key, the avatar a parent sets for a dependent

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("player_profiles", sa.Column("avatar_key", sa.String()))


def downgrade() -> None:
    op.drop_column("player_profiles", "avatar_key")
