"""A section of a proposal found by a wording of the model has the link source `expansion`.

On downgrade, `expansion` is folded into `search`, since a wording is searched like the search of step 4.

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-19
"""
from __future__ import annotations

from alembic import op

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None

LINK_SOURCES = (["catalog", "marker", "learned", "search", "reviewer", "hint"],
                ["catalog", "marker", "learned", "search", "reviewer", "hint", "expansion"])


def _link_sources(values: list[str]) -> None:
    allowed = ", ".join(f"'{v}'" for v in values)
    op.drop_constraint(op.f("ck_section_edit_link_sources"), "section_edit", type_="check")
    op.create_check_constraint(op.f("ck_section_edit_link_sources"), "section_edit",
                               f"cardinality(link_sources) > 0 AND link_sources <@ ARRAY[{allowed}]::text[]")


def upgrade() -> None:
    _link_sources(LINK_SOURCES[1])


def downgrade() -> None:
    op.execute("UPDATE section_edit SET link_sources = CASE WHEN 'search' = ANY(link_sources) "
               "THEN array_remove(link_sources, 'expansion') "
               "ELSE array_replace(link_sources, 'expansion', 'search') END "
               "WHERE 'expansion' = ANY(link_sources)")
    _link_sources(LINK_SOURCES[0])
