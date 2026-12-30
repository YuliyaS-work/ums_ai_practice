"""users.personal_data_consent_at, when a registering user agreed to data processing

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("personal_data_consent_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("users", "personal_data_consent_at")
