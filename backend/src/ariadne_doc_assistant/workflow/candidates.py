"""Candidate sections, points 2 and 3 of step 4.

For every key change, full-text search over the index of the configured documentation targets returns
at most K sections. Documents linked by the catalog to a changed key are searched the same way inside
the document, on top of K. The wordings of the model are searched over all targets. The candidates
of all key changes and wordings are merged. A document named by a reviewer (*wrong place*) is
searched alone, in the same way, with the wordings kept from the first search. A file change of a
file without key changes is searched by its changed names, each split into its words, at most K sections.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import ColumnElement, and_, func, or_, select, tuple_
from sqlalchemy.orm import Session

from ariadne_doc_assistant.catalog import SourceCatalog
from ariadne_doc_assistant.keypaths import format_path
from ariadne_doc_assistant.masking import MASK
from ariadne_doc_assistant.storage.enums import FoundBy, KeyChangeType
from ariadne_doc_assistant.storage.models import DocumentationTarget, FileChange, KeyChange, SectionIndex

SHORT_VALUE = 3
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
FOUND_BY_ORDER = [FoundBy.CATALOG.value, FoundBy.REVIEWER.value, FoundBy.SEARCH.value, FoundBy.EXPANSION.value]


@dataclass
class CandidateSection:
    target: str
    path: str
    section_id: str
    heading: str | None
    text: str
    rank: float
    found_by: list[str]
    wordings: list[str] = field(default_factory=list)  # the wordings of the model that found it


@dataclass
class CandidateSearch:
    candidates: list[CandidateSection]
    linked_documents: set[tuple[str, str]] = field(default_factory=set)  # (target, path) linked by the catalog


def search_terms(change: KeyChange) -> list[tuple[str, ...]]:
    """The terms for one key change; a section matches a tuple when it contains all its terms, in order each."""
    parts = [text for text in (_part_text(part) for part in change.key_path) if text is not None]
    last = parts[-1] if parts else None
    kind = change.type
    terms: list[tuple[str, ...]] = []
    if kind == KeyChangeType.ADDED:
        parent = [text for text in (_part_text(part) for part in change.key_path[:-1]) if text is not None]
        terms += [(text,) for text in parent]
        value = _value_text(change.new_value_masked)
    else:
        terms += [(format_path(change.key_path),)]
        if last is not None:
            terms.append((last,))
        value = _value_text(change.old_value_masked) if kind in (KeyChangeType.MODIFIED, KeyChangeType.REMOVED) else None
    if value is not None:
        if len(value) >= SHORT_VALUE:
            terms.append((value,))
        elif last is not None:
            terms.append((value, last))
    return list(dict.fromkeys(terms))


def file_terms(change: FileChange) -> list[tuple[str, ...]]:
    """The stored names of a file change, each split into its words."""
    return [(_words(name),) for name in change.names_masked or []]


def _words(name: str) -> str:
    return _CAMEL.sub(" ", name).replace("_", " ").strip()


def _file_queries(changes: Iterable[KeyChange], file_changes: Iterable[FileChange]) -> list[ColumnElement]:
    with_keys = {change.file for change in changes}
    queries = []
    for change in file_changes:
        if change.file not in with_keys:
            query = _tsquery(file_terms(change))
            if query is not None:
                queries.append(query)
    return queries


def find_candidates(
    session: Session,
    changes: Iterable[KeyChange],
    catalog: SourceCatalog,
    targets: list[str],
    limit: int,
    wordings: Iterable[str] = (),
    wording_limit: int | None = None,
    file_changes: Iterable[FileChange] = (),
) -> CandidateSearch:
    """Each wording of the model is searched over all targets with its own limit; a section matches
    when it contains all words of the wording. A file change without key changes is searched by its names."""
    changes = list(changes)
    merged: dict[tuple[str, str, str], CandidateSection] = {}
    linked: set[tuple[str, str]] = set()
    for query in _file_queries(changes, file_changes):
        for section in _search(session, query, targets, limit):
            _merge(merged, section, FoundBy.SEARCH.value)
    for change in changes:
        query = _tsquery(search_terms(change))
        if query is None:
            continue
        for section in _search(session, query, targets, limit):
            _merge(merged, section, FoundBy.SEARCH.value)
        for document in _linked_documents(change, catalog, targets):
            linked.add(document)
            for section in _search(session, query, targets, limit, document=document):
                _merge(merged, section, FoundBy.CATALOG.value)
    for wording in wordings:
        query = func.plainto_tsquery("simple", wording)
        for section in _search(session, query, targets, wording_limit if wording_limit is not None else limit):
            section.wordings = [wording]
            _merge(merged, section, FoundBy.EXPANSION.value)
    ordered = sorted(merged.values(), key=lambda c: (-c.rank, c.target, c.path, c.section_id))
    return CandidateSearch(candidates=ordered, linked_documents=linked)


def find_in_document(
    session: Session,
    changes: Iterable[KeyChange],
    document: tuple[str, str],
    limit: int,
    wordings: Iterable[str] = (),
    wording_limit: int | None = None,
    file_changes: Iterable[FileChange] = (),
) -> list[CandidateSection]:
    """The candidates of one document named by a reviewer, searched like a linked document, also with
    the wordings of the model and the names of the file changes."""
    changes = list(changes)
    merged: dict[tuple[str, str, str], CandidateSection] = {}
    for query in _file_queries(changes, file_changes):
        for section in _search(session, query, [document[0]], limit, document=document):
            _merge(merged, section, FoundBy.REVIEWER.value)
    for change in changes:
        query = _tsquery(search_terms(change))
        if query is None:
            continue
        for section in _search(session, query, [document[0]], limit, document=document):
            _merge(merged, section, FoundBy.REVIEWER.value)
    for wording in wordings:
        query = func.plainto_tsquery("simple", wording)
        for section in _search(session, query, [document[0]], wording_limit if wording_limit is not None else limit,
                               document=document):
            section.wordings = [wording]
            _merge(merged, section, FoundBy.REVIEWER.value, FoundBy.EXPANSION.value)
    return sorted(merged.values(), key=lambda c: (-c.rank, c.target, c.path, c.section_id))


def _part_text(part) -> str | None:
    if isinstance(part, str):
        return part
    if isinstance(part, dict):
        return str(next(iter(part.values())))
    return None  # a position in a list says nothing about the documentation


def _value_text(value: str | None) -> str | None:
    if value is None or MASK in value:
        return None
    try:
        parsed = json.loads(value)
    except ValueError:
        return None
    if isinstance(parsed, bool):
        return "true" if parsed else "false"
    if isinstance(parsed, (int, float)):
        return json.dumps(parsed)
    if isinstance(parsed, str) and parsed.strip():
        return parsed.strip()
    return None


def _tsquery(terms: list[tuple[str, ...]]) -> ColumnElement | None:
    query = None
    for group in terms:
        part = None
        for term in group:
            phrase = func.phraseto_tsquery("simple", term)
            part = phrase if part is None else part.op("&&")(phrase)
        query = part if query is None else query.op("||")(part)
    return query


def _search(session: Session, query: ColumnElement, targets: list[str], limit: int, document=None):
    rank = func.ts_rank_cd(SectionIndex.search_vector, query).label("rank")
    statement = (
        select(DocumentationTarget.name, SectionIndex, rank)
        .join(DocumentationTarget, DocumentationTarget.id == SectionIndex.target_id)
        .where(DocumentationTarget.name.in_(targets), SectionIndex.search_vector.op("@@")(query))
    )
    if document is not None:
        statement = statement.where(tuple_(DocumentationTarget.name, SectionIndex.path) == document)
    statement = statement.order_by(rank.desc(), DocumentationTarget.name, SectionIndex.path, SectionIndex.section_id)
    for target, row, score in session.execute(statement.limit(limit)):
        yield CandidateSection(target, row.path, row.section_id, row.heading, row.text, float(score), [])


def _linked_documents(change: KeyChange, catalog: SourceCatalog, targets: list[str]) -> set[tuple[str, str]]:
    documents = set()
    for product in catalog.products:
        for functionality in product.functionalities:
            if any(ref.key_path == change.key_path and ref.file in (None, change.file) for ref in functionality.keys):
                documents |= {(d.target, d.path) for d in functionality.documents if d.target in targets}
    return documents


def _merge(merged: dict, section: CandidateSection, *found_by: str) -> None:
    key = (section.target, section.path, section.section_id)
    known = merged.setdefault(key, section)
    known.rank = max(known.rank, section.rank)
    ways = set(known.found_by) | set(found_by)
    known.found_by = [w for w in FOUND_BY_ORDER if w in ways]
    if known is not section:
        known.wordings = list(dict.fromkeys(known.wordings + section.wordings))
