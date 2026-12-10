"""The automatic acceptance of a team, the record of its changes, and the automatic decision.

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-20
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('team_setting',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('owner_team', sa.Text(), nullable=False),
    sa.Column('auto_accept', sa.Boolean(), nullable=False),
    sa.Column('changed_by', sa.Uuid(), nullable=True),
    sa.Column('changed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['changed_by'], ['app_user.id'], name=op.f('fk_team_setting_changed_by_app_user'),
                            ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_team_setting')),
    sa.UniqueConstraint('owner_team', name=op.f('uq_team_setting_owner_team'))
    )
    op.create_index(op.f('ix_team_setting_changed_by'), 'team_setting', ['changed_by'], unique=False)
    op.create_table('team_setting_change',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('owner_team', sa.Text(), nullable=False),
    sa.Column('old_auto_accept', sa.Boolean(), nullable=False),
    sa.Column('new_auto_accept', sa.Boolean(), nullable=False),
    sa.Column('changed_by', sa.Uuid(), nullable=True),
    sa.Column('changed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['changed_by'], ['app_user.id'],
                            name=op.f('fk_team_setting_change_changed_by_app_user'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_team_setting_change'))
    )
    op.create_index(op.f('ix_team_setting_change_changed_by'), 'team_setting_change', ['changed_by'], unique=False)
    op.create_index(op.f('ix_team_setting_change_owner_team'), 'team_setting_change', ['owner_team'], unique=False)
    op.add_column('decision', sa.Column('automatic', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('decision', sa.Column('setting_change_id', sa.Uuid(), nullable=True))
    op.create_index(op.f('ix_decision_setting_change_id'), 'decision', ['setting_change_id'], unique=False)
    op.create_foreign_key(op.f('fk_decision_setting_change_id_team_setting_change'), 'decision',
                          'team_setting_change', ['setting_change_id'], ['id'], ondelete='RESTRICT')
    op.create_check_constraint(
        op.f('ck_decision_automatic_by_setting'), 'decision',
        "(automatic AND action = 'accept' AND decided_by IS NULL AND setting_change_id IS NOT NULL)"
        " OR (NOT automatic AND setting_change_id IS NULL)")


def downgrade() -> None:
    op.drop_constraint(op.f('ck_decision_automatic_by_setting'), 'decision', type_='check')
    op.drop_constraint(op.f('fk_decision_setting_change_id_team_setting_change'), 'decision', type_='foreignkey')
    op.drop_index(op.f('ix_decision_setting_change_id'), table_name='decision')
    op.drop_column('decision', 'setting_change_id')
    op.drop_column('decision', 'automatic')
    op.drop_index(op.f('ix_team_setting_change_owner_team'), table_name='team_setting_change')
    op.drop_index(op.f('ix_team_setting_change_changed_by'), table_name='team_setting_change')
    op.drop_table('team_setting_change')
    op.drop_index(op.f('ix_team_setting_changed_by'), table_name='team_setting')
    op.drop_table('team_setting')
