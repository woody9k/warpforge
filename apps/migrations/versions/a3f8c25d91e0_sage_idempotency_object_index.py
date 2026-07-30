"""index sage_idempotency.object_id (reverse ownership lookups)

Revision ID: a3f8c25d91e0
Revises: e9d2b6f014c8
Create Date: 2026-07-25 01:10:00.000000
"""
from alembic import op


revision = 'a3f8c25d91e0'
down_revision = 'e9d2b6f014c8'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(op.f('ix_sage_idempotency_object_id'), 'sage_idempotency',
                    ['object_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_sage_idempotency_object_id'),
                  table_name='sage_idempotency')
