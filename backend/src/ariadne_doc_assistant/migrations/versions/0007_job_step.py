"""The step of steps 5-8 a job is in.

A job keeps the step its last attempt reached, a note on it (an answer was rejected, or the round of hints)
and the attempt at an answer with their number.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-19
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("job", sa.Column("step", sa.Text(), nullable=True))
    op.add_column("job", sa.Column("step_note", sa.Text(), nullable=True))
    op.add_column("job", sa.Column("answer_attempt", sa.Integer(), nullable=True))
    op.add_column("job", sa.Column("answer_attempts", sa.Integer(), nullable=True))
    op.create_check_constraint(op.f("ck_job_step"), "job", "step IN ('load', 'generate', 'check', 'route')")
    op.create_check_constraint(op.f("ck_job_step_note"), "job", "step_note IN ('answer_rejected', 'round_of_hints')")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_job_step_note"), "job", type_="check")
    op.drop_constraint(op.f("ck_job_step"), "job", type_="check")
    op.drop_column("job", "answer_attempts")
    op.drop_column("job", "answer_attempt")
    op.drop_column("job", "step_note")
    op.drop_column("job", "step")
