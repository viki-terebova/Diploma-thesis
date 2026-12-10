"""Tokens of the trigger API in the database.

A source has named tokens; only the SHA-256 hash of a token is stored. The name is unique among the tokens of a
source that are not revoked.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-18
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('trigger_token',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('source_repository_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('token_hash', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['source_repository_id'], ['source_repository.id'],
                            name=op.f('fk_trigger_token_source_repository_id_source_repository'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_trigger_token')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_trigger_token_token_hash'))
    )
    op.create_index(op.f('ix_trigger_token_source_repository_id'), 'trigger_token', ['source_repository_id'],
                    unique=False)
    op.create_index('ix_trigger_token_active_name', 'trigger_token', ['source_repository_id', 'name'], unique=True,
                    postgresql_where=sa.text('revoked_at IS NULL'))


def downgrade() -> None:
    op.drop_index('ix_trigger_token_active_name', table_name='trigger_token',
                  postgresql_where=sa.text('revoked_at IS NULL'))
    op.drop_index(op.f('ix_trigger_token_source_repository_id'), table_name='trigger_token')
    op.drop_table('trigger_token')
