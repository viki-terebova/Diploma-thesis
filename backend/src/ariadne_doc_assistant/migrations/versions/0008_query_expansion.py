"""Wordings of the model for the search of step 4.

Adds `expansion` to the ways a candidate was found, the wordings that found a candidate, the reason why the
wordings of a change event could not be used, the wordings of a change event, and `expand_query` to the purposes of a model request.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-19
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None

FOUND_BY = (["catalog", "marker", "search", "reviewer"], ["catalog", "marker", "search", "reviewer", "expansion"])
PURPOSE = (["select_sections", "generate"], ["select_sections", "generate", "expand_query"])


def _found_by(values: list[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.drop_constraint(op.f("ck_candidate_found_by"), "candidate", type_="check")
    op.create_check_constraint(op.f("ck_candidate_found_by"), "candidate",
                               f"cardinality(found_by) > 0 AND found_by <@ ARRAY[{allowed}]::text[]")


def _purpose(values: list[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.drop_constraint(op.f("ck_model_request_purpose"), "model_request", type_="check")
    op.create_check_constraint(op.f("ck_model_request_purpose"), "model_request", f"purpose IN ({allowed})")


def upgrade() -> None:
    op.add_column("candidate", sa.Column("wordings", postgresql.ARRAY(sa.Text()), nullable=False,
                                         server_default=sa.text("'{}'")))
    op.add_column("change_event", sa.Column("expansion_error", sa.Text(), nullable=True))
    op.add_column("change_event", sa.Column("wordings", postgresql.ARRAY(sa.Text()), nullable=False,
                                            server_default=sa.text("'{}'")))
    _found_by(FOUND_BY[1])
    _purpose(PURPOSE[1])


def downgrade() -> None:
    op.execute("DELETE FROM model_request WHERE purpose = 'expand_query'")
    op.execute("UPDATE candidate SET found_by = array_remove(found_by, 'expansion')")
    op.execute("DELETE FROM candidate WHERE cardinality(found_by) = 0")
    _purpose(PURPOSE[0])
    _found_by(FOUND_BY[0])
    op.drop_column("change_event", "wordings")
    op.drop_column("change_event", "expansion_error")
    op.drop_column("candidate", "wordings")
