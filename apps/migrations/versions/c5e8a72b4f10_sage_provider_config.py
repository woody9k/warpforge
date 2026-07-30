"""sage provider configuration (encrypted credentials at rest)

Revision ID: c5e8a72b4f10
Revises: d7a1f4c93b28
Create Date: 2026-07-25 09:40:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'c5e8a72b4f10'
down_revision = 'd7a1f4c93b28'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'sage_provider_config',
        sa.Column('provider', sa.String(length=32), nullable=False),
        sa.Column('model', sa.String(length=128), nullable=True),
        sa.Column('base_url', sa.String(length=512), nullable=True),
        # Ciphertext only. The master key lives under FORGE_DATA_DIR, never here,
        # so a database dump carries no usable credential.
        sa.Column('secret_ciphertext', sa.Text(), nullable=True),
        sa.Column('secret_last4', sa.String(length=8), nullable=True),
        sa.Column('secret_fingerprint', sa.String(length=80), nullable=True),
        sa.Column('enabled', sa.Integer(), nullable=False),
        sa.Column('updated_by', sa.String(length=128), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('provider'),
    )


def downgrade() -> None:
    op.drop_table('sage_provider_config')
