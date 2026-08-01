"""platform_settings

Deployment settings that belong to no entity. The first is which model
provider is active, which was environment-only until the admin role existed
to enforce "an operator decided this" — see apps/coordinator/store.py.

Hand-written: `--autogenerate` in a platform-only environment proposes
dropping every plugin table, because all_metadata() only sees installed
plugins.

Revision ID: c8f2a71d9e04
Revises: b38ddafb2eed
"""
from alembic import op
import sqlalchemy as sa

revision = "c8f2a71d9e04"
down_revision = "b38ddafb2eed"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "platform_settings",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("platform_settings")
