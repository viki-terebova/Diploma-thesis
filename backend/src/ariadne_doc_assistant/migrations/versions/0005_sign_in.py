"""Sign-in: people, sessions, started sign-ins, and who created a token or decided.

Only the SHA-256 hashes of the session identifier and of the sign-in cookie are stored.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-18
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('app_user',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('issuer', sa.Text(), nullable=False),
    sa.Column('subject', sa.Text(), nullable=False),
    sa.Column('display_name', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_sign_in_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_app_user')),
    sa.UniqueConstraint('issuer', 'subject', name=op.f('uq_app_user_issuer_subject'))
    )
    op.create_table('user_session',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('session_hash', sa.Text(), nullable=False),
    sa.Column('teams', postgresql.ARRAY(sa.Text()), nullable=False),
    sa.Column('is_admin', sa.Boolean(), nullable=False),
    sa.Column('id_token', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.id'], name=op.f('fk_user_session_user_id_app_user'),
                            ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_user_session')),
    sa.UniqueConstraint('session_hash', name=op.f('uq_user_session_session_hash'))
    )
    op.create_index(op.f('ix_user_session_user_id'), 'user_session', ['user_id'], unique=False)
    op.create_table('sign_in_attempt',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('attempt_hash', sa.Text(), nullable=False),
    sa.Column('state', sa.Text(), nullable=False),
    sa.Column('nonce', sa.Text(), nullable=False),
    sa.Column('code_verifier', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_sign_in_attempt')),
    sa.UniqueConstraint('attempt_hash', name=op.f('uq_sign_in_attempt_attempt_hash'))
    )
    op.add_column('trigger_token', sa.Column('created_by', sa.Uuid(), nullable=True))
    op.create_index(op.f('ix_trigger_token_created_by'), 'trigger_token', ['created_by'], unique=False)
    op.create_foreign_key(op.f('fk_trigger_token_created_by_app_user'), 'trigger_token', 'app_user', ['created_by'],
                          ['id'], ondelete='SET NULL')
    op.add_column('decision', sa.Column('decided_by', sa.Uuid(), nullable=True))
    op.create_index(op.f('ix_decision_decided_by'), 'decision', ['decided_by'], unique=False)
    op.create_foreign_key(op.f('fk_decision_decided_by_app_user'), 'decision', 'app_user', ['decided_by'], ['id'],
                          ondelete='SET NULL')


def downgrade() -> None:
    op.drop_constraint(op.f('fk_decision_decided_by_app_user'), 'decision', type_='foreignkey')
    op.drop_index(op.f('ix_decision_decided_by'), table_name='decision')
    op.drop_column('decision', 'decided_by')
    op.drop_constraint(op.f('fk_trigger_token_created_by_app_user'), 'trigger_token', type_='foreignkey')
    op.drop_index(op.f('ix_trigger_token_created_by'), table_name='trigger_token')
    op.drop_column('trigger_token', 'created_by')
    op.drop_table('sign_in_attempt')
    op.drop_index(op.f('ix_user_session_user_id'), table_name='user_session')
    op.drop_table('user_session')
    op.drop_table('app_user')
