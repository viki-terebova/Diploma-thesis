"""The masked names of a file change, used for the search of step 4.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('file_change', sa.Column('names_masked', postgresql.JSONB(astext_type=sa.Text()), nullable=False,
                                           server_default=sa.text("'[]'::jsonb")))
    op.create_check_constraint(op.f('ck_file_change_names_is_list'), 'file_change',
                               "jsonb_typeof(names_masked) = 'array'")


def downgrade() -> None:
    op.drop_constraint(op.f('ck_file_change_names_is_list'), 'file_change', type_='check')
    op.drop_column('file_change', 'names_masked')
