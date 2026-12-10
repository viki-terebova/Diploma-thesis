"""Refresh of the search index of a documentation target, point 1 of step 4.

Requirements checked here, on a real repository and a real PostgreSQL:
- the first refresh indexes every section of every Markdown document and records the head as `index_version`;
- a later refresh re-indexes only the changed documents; rows of unchanged documents are kept as they are;
- a deleted document loses its rows; an added one gets them;
- when the indexed version is not an ancestor of the head (a rewritten branch), the whole target is indexed again;
- nothing changes when the head is the indexed version;
- the rows of other targets are never touched;
- the full-text vector covers the heading and the text, with the `simple` configuration (no stemming).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.configuration import TargetConfig
from ariadne_doc_assistant.connectors.git_documentation import GitDocumentationConnector
from ariadne_doc_assistant.storage.models import DocumentationTarget, SectionIndex
from ariadne_doc_assistant.workflow.index import refresh_index
from tests.gitrepo import GitRepo

PAYMENTS = "# Payments\n\nHow payments work.\n\n## Payment time limit\n\nUnpaid orders are cancelled after 30 seconds.\n"
REFUNDS = "# Refunds\n\nRefunds take 5 days.\n"


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    return GitRepo(tmp_path / "docs-origin")


@pytest.fixture
def docs(repo: GitRepo, tmp_path: Path) -> GitDocumentationConnector:
    return GitDocumentationConnector(tmp_path / "clones")


@pytest.fixture
def documentation(repo: GitRepo) -> TargetConfig:
    return TargetConfig(name="customer-docs", url=repo.url, branch="main")


@pytest.fixture
def target(session: Session) -> DocumentationTarget:
    row = DocumentationTarget(name="customer-docs", branch="main")
    session.add(row)
    session.flush()
    return row


def rows(session: Session, target: DocumentationTarget) -> dict[tuple[str, str], SectionIndex]:
    found = session.scalars(select(SectionIndex).where(SectionIndex.target_id == target.id))
    return {(r.path, r.section_id): r for r in found}


def test_first_refresh_indexes_every_section(session: Session, repo: GitRepo, docs, target, documentation) -> None:
    head = repo.commit("A", {"guide/payments.md": PAYMENTS, "guide/refunds.md": REFUNDS, "notes.txt": "x"})
    refresh_index(session, target, docs, documentation)
    indexed = rows(session, target)
    assert set(indexed) == {
        ("guide/payments.md", "#Payments"),
        ("guide/payments.md", "#Payment time limit"),
        ("guide/refunds.md", "#Refunds"),
    }
    limit = indexed[("guide/payments.md", "#Payment time limit")]
    assert (limit.heading, limit.level, limit.file_version) == ("Payment time limit", 2, head)
    assert limit.text == "\nUnpaid orders are cancelled after 30 seconds.\n"
    assert target.index_version == head


def test_later_refresh_reindexes_only_changed_documents(session: Session, repo: GitRepo, docs, target, documentation) -> None:
    repo.commit("A", {"guide/payments.md": PAYMENTS, "guide/refunds.md": REFUNDS})
    refresh_index(session, target, docs, documentation)
    refunds_before = rows(session, target)[("guide/refunds.md", "#Refunds")]
    refunds_id, refunds_version = refunds_before.id, refunds_before.file_version

    head = repo.commit("B", {"guide/payments.md": PAYMENTS.replace("30 seconds", "60 seconds")})
    refresh_index(session, target, docs, documentation)
    indexed = rows(session, target)
    assert indexed[("guide/payments.md", "#Payment time limit")].text.strip() == "Unpaid orders are cancelled after 60 seconds."
    assert indexed[("guide/payments.md", "#Payment time limit")].file_version == head
    assert indexed[("guide/refunds.md", "#Refunds")].id == refunds_id  # untouched
    assert indexed[("guide/refunds.md", "#Refunds")].file_version == refunds_version
    assert target.index_version == head


def test_deleted_and_added_documents(session: Session, repo: GitRepo, docs, target, documentation) -> None:
    repo.commit("A", {"guide/payments.md": PAYMENTS, "guide/refunds.md": REFUNDS})
    refresh_index(session, target, docs, documentation)
    repo.commit("B", {"guide/refunds.md": None, "guide/limits.md": "# Limits\nMax 3 retries.\n"})
    refresh_index(session, target, docs, documentation)
    paths = {path for path, _ in rows(session, target)}
    assert paths == {"guide/payments.md", "guide/limits.md"}


def test_a_section_removed_from_a_document_loses_its_row(session: Session, repo: GitRepo, docs, target, documentation) -> None:
    repo.commit("A", {"guide/payments.md": PAYMENTS})
    refresh_index(session, target, docs, documentation)
    repo.commit("B", {"guide/payments.md": "# Payments\n\nHow payments work.\n"})
    refresh_index(session, target, docs, documentation)
    assert set(rows(session, target)) == {("guide/payments.md", "#Payments")}


def test_rewritten_branch_indexes_everything_again(session: Session, repo: GitRepo, docs, target, documentation) -> None:
    a = repo.commit("A", {"guide/payments.md": PAYMENTS})
    repo.commit("B", {"guide/refunds.md": REFUNDS})
    refresh_index(session, target, docs, documentation)
    repo.reset_hard(a)  # B disappears from the branch, so the diff from B would be wrong
    head = repo.commit("C", {"guide/limits.md": "# Limits\nMax 3 retries.\n"})
    refresh_index(session, target, docs, documentation)
    indexed = rows(session, target)
    assert {path for path, _ in indexed} == {"guide/payments.md", "guide/limits.md"}
    assert {r.file_version for r in indexed.values()} == {head}
    assert target.index_version == head


def test_nothing_changes_when_the_head_is_the_indexed_version(session: Session, repo: GitRepo, docs, target, documentation) -> None:
    repo.commit("A", {"guide/payments.md": PAYMENTS})
    refresh_index(session, target, docs, documentation)
    before = {key: row.id for key, row in rows(session, target).items()}
    refresh_index(session, target, docs, documentation)
    assert {key: row.id for key, row in rows(session, target).items()} == before


def test_excluded_documents_lose_their_rows_even_when_the_head_did_not_move(
    session: Session, repo: GitRepo, docs, target, documentation,
) -> None:
    repo.commit("A", {"guide/payments.md": PAYMENTS, "CHANGELOG.md": "# v1\n\nFixed things.\n"})
    refresh_index(session, target, docs, documentation)
    assert ("CHANGELOG.md", "#v1") in rows(session, target)
    excluding = documentation.model_copy(update={"exclude": ["CHANGELOG.md"]})
    refresh_index(session, target, docs, excluding)
    assert {path for path, _ in rows(session, target)} == {"guide/payments.md"}
    repo.commit("B", {"CHANGELOG.md": "# v2\n\nMore fixes.\n"})
    refresh_index(session, target, docs, excluding)
    assert {path for path, _ in rows(session, target)} == {"guide/payments.md"}


def test_rows_of_other_targets_are_not_touched(session: Session, repo: GitRepo, docs, target, documentation) -> None:
    other = DocumentationTarget(name="internal-docs", branch="main", index_version="0" * 40)
    session.add(other)
    session.flush()
    session.add(SectionIndex(target_id=other.id, path="guide/payments.md", section_id="#Payments", heading="Payments",
                             level=1, text="Other target.", file_version="0" * 40))
    session.flush()
    repo.commit("A", {"guide/payments.md": PAYMENTS})
    refresh_index(session, target, docs, documentation)
    repo.commit("B", {"guide/payments.md": None})
    refresh_index(session, target, docs, documentation)
    assert set(rows(session, other)) == {("guide/payments.md", "#Payments")}
    assert rows(session, target) == {}


def test_search_vector_covers_heading_and_text_without_stemming(session: Session, repo: GitRepo, docs, target, documentation) -> None:
    repo.commit("A", {"guide/payments.md": PAYMENTS})
    refresh_index(session, target, docs, documentation)

    def found(term: str) -> set[str]:
        query = func.plainto_tsquery("simple", term)
        return set(session.scalars(
            select(SectionIndex.section_id).where(SectionIndex.target_id == target.id,
                                                  SectionIndex.search_vector.op("@@")(query))
        ))

    assert found("cancelled") == {"#Payment time limit"}
    assert found("cancel") == set()  # no stemming
    assert found("time limit") == {"#Payment time limit"}  # from the heading
    assert found("30") == {"#Payment time limit"}


def test_refresh_to_a_given_version(session: Session, repo: GitRepo, docs, target, documentation) -> None:
    """A replayed change is searched in the documentation as it was."""
    a = repo.commit("A", {"guide/payments.md": PAYMENTS})
    repo.commit("B", {"guide/payments.md": "# Payments\n\nRewritten.\n", "guide/refunds.md": REFUNDS})
    assert refresh_index(session, target, docs, documentation, version=a[:10]) == a
    assert set(rows(session, target)) == {("guide/payments.md", "#Payments"), ("guide/payments.md", "#Payment time limit")}
    assert target.index_version == a
    head = repo.head()
    assert refresh_index(session, target, docs, documentation) == head
    assert ("guide/refunds.md", "#Refunds") in rows(session, target)
