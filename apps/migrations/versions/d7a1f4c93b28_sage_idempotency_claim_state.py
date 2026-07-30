"""sage_idempotency claim state + lease (S1d)

Gives the idempotency ledger row a lifecycle state and a lease so two
simultaneous writes with the same key cannot both spend a model call: the
second sees a live ``holder`` and waits for the first instead of duplicating
it.  ``object_id`` is untouched — a takeover transfers who does the work, never
which object it produces, so reserve-first still holds.

Existing rows describe work that already happened, so they backfill to
``state='completed'`` with no holder: immediately claimable, exactly as they
behaved before this revision.

Revision ID: d7a1f4c93b28
Revises: b4c7d1e60f92
Create Date: 2026-07-24 21:30:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'd7a1f4c93b28'
down_revision = 'b4c7d1e60f92'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # server_default makes the backfill part of the DDL (no separate UPDATE),
    # and is then dropped so the application supplies the value explicitly.
    with op.batch_alter_table('sage_idempotency') as batch:
        batch.add_column(sa.Column('state', sa.String(length=16),
                                   nullable=False, server_default='completed'))
        batch.add_column(sa.Column('holder', sa.String(length=64), nullable=True))
        batch.add_column(sa.Column('claimed_at', sa.DateTime(), nullable=True))
    with op.batch_alter_table('sage_idempotency') as batch:
        batch.alter_column('state', server_default=None)


def downgrade() -> None:
    with op.batch_alter_table('sage_idempotency') as batch:
        batch.drop_column('claimed_at')
        batch.drop_column('holder')
        batch.drop_column('state')
