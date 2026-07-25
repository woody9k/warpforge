"""sage entity version history (S-9)

Append-only history for the versioned scientific entities (programs,
hypotheses, plans, claims).  The upgrade also backfills a version-1 row for
every entity that already exists, so history is complete rather than starting
mid-story for databases created before this revision.

Revision ID: b4c7d1e60f92
Revises: a3f8c25d91e0
Create Date: 2026-07-25 09:40:00.000000
"""
import hashlib
import json
import uuid

from alembic import op
import sqlalchemy as sa


revision = 'b4c7d1e60f92'
down_revision = 'a3f8c25d91e0'
branch_labels = None
depends_on = None


#: (source table, entity_type, program-id column).  Programs are their own
#: program scope; the rest carry an explicit program_id.
_SOURCES = (
    ('sage_programs', 'program', None),
    ('sage_hypotheses', 'hypothesis', 'program_id'),
    ('sage_plans', 'plan', 'program_id'),
    ('sage_claims', 'claim', 'program_id'),
)


def _content_hash(payload) -> str:
    """Same canonicalization as ``forge_domain.entities.content_hash``.

    Inlined rather than imported: a migration must keep meaning even when the
    application code it was written against has moved on.
    """
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                           default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _versions_table():
    return sa.table(
        'sage_entity_versions',
        sa.column('id', sa.String),
        sa.column('entity_type', sa.String),
        sa.column('entity_id', sa.String),
        sa.column('program_id', sa.String),
        sa.column('version', sa.Integer),
        sa.column('payload', sa.JSON),
        sa.column('content_hash', sa.String),
        sa.column('previous_hash', sa.String),
        sa.column('changed_fields', sa.JSON),
        sa.column('actor', sa.String),
        sa.column('created_at', sa.DateTime),
    )


def _backfill(conn) -> None:
    """Record the current state of every existing entity as its version 1.

    This is not an invention of history — it is the honest statement that the
    row looked like this when versioning began.  ``actor`` says so explicitly,
    and ``changed_fields`` lists the whole payload because no prior version is
    known.
    """

    inspector = sa.inspect(conn)
    existing = set(inspector.get_table_names())
    rows = []
    for table_name, entity_type, program_col in _SOURCES:
        if table_name not in existing:
            continue
        source = sa.table(
            table_name,
            sa.column('id', sa.String),
            sa.column('payload', sa.JSON),
            sa.column('created_at', sa.DateTime),
            *([sa.column(program_col, sa.String)] if program_col else []),
        )
        for row in conn.execute(sa.select(source)).mappings():
            payload = row['payload']
            if isinstance(payload, (str, bytes)):  # driver returned raw JSON
                payload = json.loads(payload)
            rows.append({
                'id': uuid.uuid4().hex,
                'entity_type': entity_type,
                'entity_id': row['id'],
                'program_id': row[program_col] if program_col else row['id'],
                'version': 1,
                'payload': payload,
                'content_hash': _content_hash(payload),
                'previous_hash': None,
                'changed_fields': sorted(payload) if isinstance(payload, dict) else [],
                'actor': 'migration:b4c7d1e60f92-backfill',
                'created_at': row['created_at'],
            })
    if rows:
        conn.execute(_versions_table().insert(), rows)


def upgrade() -> None:
    op.create_table(
        'sage_entity_versions',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('entity_type', sa.String(length=24), nullable=False),
        sa.Column('entity_id', sa.String(length=64), nullable=False),
        sa.Column('program_id', sa.String(length=64), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('content_hash', sa.String(length=64), nullable=False),
        sa.Column('previous_hash', sa.String(length=64), nullable=True),
        sa.Column('changed_fields', sa.JSON(), nullable=False),
        sa.Column('actor', sa.String(length=128), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('entity_type', 'entity_id', 'version',
                            name='uq_sage_entity_version'),
    )
    op.create_index(op.f('ix_sage_entity_versions_entity_type'),
                    'sage_entity_versions', ['entity_type'], unique=False)
    op.create_index(op.f('ix_sage_entity_versions_entity_id'),
                    'sage_entity_versions', ['entity_id'], unique=False)
    op.create_index(op.f('ix_sage_entity_versions_program_id'),
                    'sage_entity_versions', ['program_id'], unique=False)
    op.create_index(op.f('ix_sage_entity_versions_content_hash'),
                    'sage_entity_versions', ['content_hash'], unique=False)
    _backfill(op.get_bind())


def downgrade() -> None:
    # Downgrading discards recorded history — there is nowhere else to put it.
    # It exists so the migration chain round-trips; it is not an operational
    # procedure, and running it on a live research database loses the audit.
    op.drop_index(op.f('ix_sage_entity_versions_content_hash'),
                  table_name='sage_entity_versions')
    op.drop_index(op.f('ix_sage_entity_versions_program_id'),
                  table_name='sage_entity_versions')
    op.drop_index(op.f('ix_sage_entity_versions_entity_id'),
                  table_name='sage_entity_versions')
    op.drop_index(op.f('ix_sage_entity_versions_entity_type'),
                  table_name='sage_entity_versions')
    op.drop_table('sage_entity_versions')
