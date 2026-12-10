"""Rights of other groups on the documents of a team, and the record of their changes.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-18
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('access_grant',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('owner_team', sa.Text(), nullable=False),
    sa.Column('group_name', sa.Text(), nullable=False),
    sa.Column('access', sa.Text(), nullable=False),
    sa.Column('granted_by', sa.Uuid(), nullable=True),
    sa.Column('granted_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("access IN ('view', 'review')", name=op.f('ck_access_grant_access')),
    sa.CheckConstraint('owner_team <> group_name', name=op.f('ck_access_grant_not_own_team')),
    sa.ForeignKeyConstraint(['granted_by'], ['app_user.id'], name=op.f('fk_access_grant_granted_by_app_user'),
                            ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_access_grant')),
    sa.UniqueConstraint('owner_team', 'group_name', name=op.f('uq_access_grant_owner_team_group_name'))
    )
    op.create_index(op.f('ix_access_grant_granted_by'), 'access_grant', ['granted_by'], unique=False)
    op.create_table('access_change',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('owner_team', sa.Text(), nullable=False),
    sa.Column('group_name', sa.Text(), nullable=False),
    sa.Column('old_access', sa.Text(), nullable=True),
    sa.Column('new_access', sa.Text(), nullable=True),
    sa.Column('changed_by', sa.Uuid(), nullable=True),
    sa.Column('changed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("old_access IS NULL OR old_access IN ('view', 'review')",
                       name=op.f('ck_access_change_old_access')),
    sa.CheckConstraint("new_access IS NULL OR new_access IN ('view', 'review')",
                       name=op.f('ck_access_change_new_access')),
    sa.ForeignKeyConstraint(['changed_by'], ['app_user.id'], name=op.f('fk_access_change_changed_by_app_user'),
                            ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_access_change'))
    )
    op.create_index(op.f('ix_access_change_changed_by'), 'access_change', ['changed_by'], unique=False)
    op.create_index(op.f('ix_access_change_owner_team'), 'access_change', ['owner_team'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_access_change_owner_team'), table_name='access_change')
    op.drop_index(op.f('ix_access_change_changed_by'), table_name='access_change')
    op.drop_table('access_change')
    op.drop_index(op.f('ix_access_grant_granted_by'), table_name='access_grant')
    op.drop_table('access_grant')
