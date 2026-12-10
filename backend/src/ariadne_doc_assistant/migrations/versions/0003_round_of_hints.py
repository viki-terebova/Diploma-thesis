"""The round of hints in the job *prepare proposal*.

A hint keeps what the round did with its section and the other open proposal that holds the section. A section
added by the round has the link source `hint`. The job *edit hinted section* and the version reason `hint` are
gone, since hinted sections are added before the first version.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-18
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None

LINK_SOURCES = (["catalog", "marker", "learned", "search", "reviewer"],
                ["catalog", "marker", "learned", "search", "reviewer", "hint"])
JOB_TYPES = (["process_trigger", "resolve_change", "prepare_proposal", "regenerate", "edit_hinted_section",
              "process_again", "write_proposal"],
             ["process_trigger", "resolve_change", "prepare_proposal", "regenerate", "process_again",
              "write_proposal"])
VERSION_REASONS = (["first", "answer", "wrong_text", "hint", "changed_context"],
                   ["first", "answer", "wrong_text", "changed_context"])
HINT_OUTCOMES = ["added", "in_another_proposal", "could_not_be_prepared", "only_shown"]


def _values(values: list[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _replace(table: str, column: str, condition: str) -> None:
    name = f"ck_{table}_{column}"
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, condition)


def _link_sources(values: list[str]) -> str:
    return f"cardinality(link_sources) > 0 AND link_sources <@ ARRAY[{_values(values)}]::text[]"


def upgrade() -> None:
    _replace("section_edit", "link_sources", _link_sources(LINK_SOURCES[1]))
    _replace("job", "type", f"type IN ({_values(JOB_TYPES[1])})")
    _replace("proposal_version", "reason", f"reason IN ({_values(VERSION_REASONS[1])})")
    op.drop_column("hint", "requested")
    op.add_column("hint", sa.Column("outcome", sa.Text(), server_default="only_shown", nullable=False))
    op.alter_column("hint", "outcome", server_default=None)
    op.create_check_constraint(op.f("ck_hint_outcome"), "hint", f"outcome IN ({_values(HINT_OUTCOMES)})")
    op.add_column("hint", sa.Column("other_proposal_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f("fk_hint_other_proposal_id_proposal"), "hint", "proposal", ["other_proposal_id"],
                          ["id"], ondelete="SET NULL")
    op.create_index(op.f("ix_hint_other_proposal_id"), "hint", ["other_proposal_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_hint_other_proposal_id"), table_name="hint")
    op.drop_constraint(op.f("fk_hint_other_proposal_id_proposal"), "hint", type_="foreignkey")
    op.drop_column("hint", "other_proposal_id")
    op.drop_constraint(op.f("ck_hint_outcome"), "hint", type_="check")
    op.drop_column("hint", "outcome")
    op.add_column("hint", sa.Column("requested", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    _replace("proposal_version", "reason", f"reason IN ({_values(VERSION_REASONS[0])})")
    _replace("job", "type", f"type IN ({_values(JOB_TYPES[0])})")
    _replace("section_edit", "link_sources", _link_sources(LINK_SOURCES[0]))
