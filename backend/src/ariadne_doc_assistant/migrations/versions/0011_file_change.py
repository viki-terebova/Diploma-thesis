"""The changed watched files of a change event with their masked diff and context.

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-25
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('file_change',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('change_event_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('file', sa.Text(), nullable=False),
    sa.Column('diff_masked', sa.Text(), nullable=False),
    sa.Column('blocks_masked', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('snippets_masked', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.CheckConstraint("jsonb_typeof(blocks_masked) = 'array'", name=op.f('ck_file_change_blocks_is_list')),
    sa.CheckConstraint("jsonb_typeof(snippets_masked) = 'array'", name=op.f('ck_file_change_snippets_is_list')),
    sa.ForeignKeyConstraint(['change_event_id'], ['change_event.id'],
                            name=op.f('fk_file_change_change_event_id_change_event'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_file_change'))
    )
    op.create_index(op.f('ix_file_change_change_event_id'), 'file_change', ['change_event_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_file_change_change_event_id'), table_name='file_change')
    op.drop_table('file_change')
