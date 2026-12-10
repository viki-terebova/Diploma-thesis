"""Sections found in the document a reviewer named.

Adds `reviewer` to the ways a candidate was found and to the link sources of a section edit.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-17
"""
from __future__ import annotations

from alembic import op

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None

CONSTRAINTS = {
    ("candidate", "found_by"): (["catalog", "marker", "search"], ["catalog", "marker", "search", "reviewer"]),
    ("section_edit", "link_sources"): (["catalog", "marker", "learned", "search"],
                                       ["catalog", "marker", "learned", "search", "reviewer"]),
}


def _replace(table: str, column: str, values: list[str]) -> None:
    name = f"ck_{table}_{column}"
    allowed = ", ".join(f"'{v}'" for v in values)
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, f"cardinality({column}) > 0 AND {column} <@ ARRAY[{allowed}]::text[]")


def upgrade() -> None:
    for (table, column), (_, new) in CONSTRAINTS.items():
        _replace(table, column, new)


def downgrade() -> None:
    for (table, column), (old, _) in CONSTRAINTS.items():
        _replace(table, column, old)
