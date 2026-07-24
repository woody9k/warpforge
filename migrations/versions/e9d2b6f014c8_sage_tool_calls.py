"""sage tool-call audit table

Revision ID: e9d2b6f014c8
Revises: afd4a495a7c7
Create Date: 2026-07-24 22:05:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'e9d2b6f014c8'
down_revision = 'afd4a495a7c7'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('sage_tool_calls',
    sa.Column('id', sa.String(length=64), nullable=False),
    sa.Column('program_id', sa.String(length=64), nullable=False),
    sa.Column('role', sa.String(length=24), nullable=False),
    sa.Column('tool_name', sa.String(length=64), nullable=False),
    sa.Column('allowed', sa.Integer(), nullable=False),
    sa.Column('model_run_id', sa.String(length=64), nullable=True),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_sage_tool_calls_allowed'), 'sage_tool_calls', ['allowed'], unique=False)
    op.create_index(op.f('ix_sage_tool_calls_model_run_id'), 'sage_tool_calls', ['model_run_id'], unique=False)
    op.create_index(op.f('ix_sage_tool_calls_program_id'), 'sage_tool_calls', ['program_id'], unique=False)
    op.create_index(op.f('ix_sage_tool_calls_role'), 'sage_tool_calls', ['role'], unique=False)
    op.create_index(op.f('ix_sage_tool_calls_tool_name'), 'sage_tool_calls', ['tool_name'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_sage_tool_calls_tool_name'), table_name='sage_tool_calls')
    op.drop_index(op.f('ix_sage_tool_calls_role'), table_name='sage_tool_calls')
    op.drop_index(op.f('ix_sage_tool_calls_program_id'), table_name='sage_tool_calls')
    op.drop_index(op.f('ix_sage_tool_calls_model_run_id'), table_name='sage_tool_calls')
    op.drop_index(op.f('ix_sage_tool_calls_allowed'), table_name='sage_tool_calls')
    op.drop_table('sage_tool_calls')
