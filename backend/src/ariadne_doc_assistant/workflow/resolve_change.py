"""The job *resolve change*: step 4.

Everything is done in the caller's transaction: the index refresh, the candidates, the requests to the
model, the outcome of the change event, and the jobs *prepare proposal*. An unreachable model raises,
so that the job is retried; after the last attempt `fail_change_event` makes the event unprocessed.

The change is its key changes and its file changes; an event with file changes only is resolved too.

A job that names a document runs step 4 again only for that document, after a rejection for the wrong
place: its result is the result of that document, and the outcome of the change event stays.
"""

from __future__ import annotations

import uuid

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.catalog import CatalogError, parse_source_catalog
from ariadne_doc_assistant.configuration import AriadneConfig
from ariadne_doc_assistant.connectors import DocumentationConnector, SourceConnector
from ariadne_doc_assistant.jobs import queue
from ariadne_doc_assistant.model import ModelAdapter, ModelAnswer
from ariadne_doc_assistant.storage.enums import ChangeOutcome, JobType, ModelRequestPurpose, ReasonKind
from ariadne_doc_assistant.storage.models import (
    Candidate,
    ChangeEvent,
    DocumentationTarget,
    DocumentResult,
    FileChange,
    KeyChange,
    ModelRequest,
    SourceRepository,
)
from ariadne_doc_assistant.workflow.candidates import FOUND_BY_ORDER, find_candidates, find_in_document
from ariadne_doc_assistant.workflow.expand_query import expand_query
from ariadne_doc_assistant.workflow.index import refresh_index, replay_versions
from ariadne_doc_assistant.workflow.prepare_proposal import fail_document
from ariadne_doc_assistant.workflow.process_trigger import serial_key_of_source
from ariadne_doc_assistant.workflow.select_sections import AnswerRejected, RequestTooLarge, select_sections

_OPEN = (None, ChangeOutcome.UNPROCESSED.value)


def resolve_change(
    session: Session,
    change_event_id: uuid.UUID,
    config: AriadneConfig,
    sources: SourceConnector,
    docs: DocumentationConnector,
    model: ModelAdapter,
) -> None:
    event = session.get(ChangeEvent, change_event_id, with_for_update=True)
    if event is None or event.outcome not in _OPEN:
        return  # resolved by an earlier run of this job
    changes = list(session.scalars(
        select(KeyChange).where(KeyChange.change_event_id == event.id).order_by(KeyChange.position)
    ))
    files = _file_changes(session, event)
    if not changes and not files:
        return
    repository = session.get(SourceRepository, event.source_repository_id)
    source = config.source(repository.name)
    if source is None:
        return _finish(event, ChangeOutcome.UNPROCESSED, f"{repository.name} is no longer a configured source")

    sources.fetch(source)
    try:
        catalog = parse_source_catalog(sources.read_catalog(source, event.version_after))
    except CatalogError as error:
        return _finish(event, ChangeOutcome.UNPROCESSED, str(error))

    targets = _refresh_indexes(session, event, config, docs)
    expansion = expand_query(
        model, changes, wordings=config.limits.expansion_wordings,
        max_request_tokens=config.model_for("select_sections").max_request_tokens,
        record=_recorder(session, event, ModelRequestPurpose.EXPAND_QUERY), file_changes=files,
    )
    event.expansion_error = expansion.error
    event.wordings = list(expansion.wordings)
    search = find_candidates(session, changes, catalog, targets, config.limits.search_candidates,
                             wordings=expansion.wordings, wording_limit=config.limits.expansion_candidates,
                             file_changes=files)
    session.execute(delete(Candidate).where(Candidate.change_event_id == event.id))
    rows = {}
    for candidate in search.candidates:
        row = Candidate(change_event_id=event.id, target=candidate.target, document_path=candidate.path,
                        section_id=candidate.section_id, rank=candidate.rank, found_by=candidate.found_by,
                        wordings=candidate.wordings)
        session.add(row)
        rows[id(candidate)] = row
    session.flush()

    try:
        selection = select_sections(
            model, search.candidates, changes, repository.name, event.description_masked,
            retries=config.limits.model_answer_retries,
            max_request_tokens=config.model_for("select_sections").max_request_tokens,
            record=_recorder(session, event), file_changes=files,
        )
    except RequestTooLarge as error:
        return _finish(event, ChangeOutcome.UNPROCESSED, f"the request to the model is too large: {error}",
                       ReasonKind.BY_HAND)
    except AnswerRejected as error:
        return _finish(event, ChangeOutcome.UNPROCESSED, str(error))

    affected: list[tuple[str, str]] = []
    for candidate, decision in selection.decisions:
        row = rows[id(candidate)]
        row.selected, row.reason = decision.affected, decision.reason
        if decision.affected and (candidate.target, candidate.path) not in affected:
            affected.append((candidate.target, candidate.path))

    if affected:
        _prepare(session, event, repository.name, config, affected, new_section=False)
        _finish(event, ChangeOutcome.DOCUMENTS_PROCESSED, None)
    elif selection.is_gap and search.linked_documents:
        _prepare(session, event, repository.name, config, sorted(search.linked_documents), new_section=True)
        _finish(event, ChangeOutcome.DOCUMENTS_PROCESSED, selection.gap_reason)
    elif selection.is_gap:
        _finish(event, ChangeOutcome.DOCUMENTATION_GAP, selection.gap_reason)
    else:
        _finish(event, ChangeOutcome.NO_DOCUMENTATION_CHANGE_NEEDED, selection.gap_reason)
    session.flush()


def resolve_document(
    session: Session,
    payload: dict[str, Any],
    config: AriadneConfig,
    docs: DocumentationConnector,
    model: ModelAdapter,
) -> None:
    """Step 4 again for one change event, limited to the document a reviewer named."""
    event = session.get(ChangeEvent, queue.reference(payload, "change_event_id"))
    target, path = payload.get("target"), payload.get("document_path")
    if event is None or target is None or path is None:
        return
    result = session.scalars(
        select(DocumentResult).where(DocumentResult.change_event_id == event.id, DocumentResult.target == target,
                                     DocumentResult.document_path == path).with_for_update()
    ).one_or_none()
    if result is not None and (result.outcome is not None or result.proposal_id is not None):
        return  # resolved by an earlier run of this job
    if config.target(target) is None:
        return fail_document(session, payload, f"{target} is no longer a configured documentation target")
    changes = list(session.scalars(
        select(KeyChange).where(KeyChange.change_event_id == event.id).order_by(KeyChange.position)
    ))
    files = _file_changes(session, event)
    repository = session.get(SourceRepository, event.source_repository_id)

    _refresh_indexes(session, event, config, docs, only=target)
    candidates = find_in_document(session, changes, (target, path), config.limits.search_candidates,
                                  wordings=event.wordings, wording_limit=config.limits.expansion_candidates,
                                  file_changes=files)
    known = {row.section_id: row for row in session.scalars(
        select(Candidate).where(Candidate.change_event_id == event.id, Candidate.target == target,
                                Candidate.document_path == path))}
    rows = {}
    for candidate in candidates:
        row = known.get(candidate.section_id)
        if row is None:
            row = Candidate(change_event_id=event.id, target=target, document_path=path,
                            section_id=candidate.section_id, rank=candidate.rank, found_by=candidate.found_by,
                            wordings=candidate.wordings)
            session.add(row)
        else:
            ways = set(row.found_by) | set(candidate.found_by)
            row.found_by = [w for w in FOUND_BY_ORDER if w in ways]
            row.wordings = list(dict.fromkeys(row.wordings + candidate.wordings))
        rows[id(candidate)] = row
    session.flush()

    try:
        selection = select_sections(
            model, candidates, changes, repository.name, event.description_masked,
            retries=config.limits.model_answer_retries,
            max_request_tokens=config.model_for("select_sections").max_request_tokens,
            record=_recorder(session, event), named=f"{target}:{path}", file_changes=files,
        )
    except RequestTooLarge as error:
        return fail_document(session, payload, f"the request to the model is too large: {error}", ReasonKind.BY_HAND)
    except AnswerRejected as error:
        return fail_document(session, payload, str(error))

    affected = False
    for candidate, decision in selection.decisions:
        row = rows[id(candidate)]
        row.selected, row.reason = decision.affected, decision.reason
        affected = affected or decision.affected
    if not affected and not selection.is_gap:
        return fail_document(session, payload, selection.gap_reason, ReasonKind.BY_HAND)
    queue.enqueue(
        session,
        JobType.PREPARE_PROPOSAL,
        {"change_event_id": event.id, "target": target, "document_path": path, "new_section": not affected,
         "named_in": payload.get("named_in")},
        serial_key=serial_key_of_source(repository.name),
        max_attempts=config.limits.job_max_attempts,
    )
    session.flush()


def fail_change_event(session: Session, payload: dict[str, Any], error: str) -> None:
    """After the last attempt of the job, the event is unprocessed with the reason; for a job that
    names a document, that document is."""
    if payload.get("document_path") is not None:
        return fail_document(session, payload, error)
    event = session.get(ChangeEvent, queue.reference(payload, "change_event_id"), with_for_update=True)
    if event is not None and event.outcome is None:
        _finish(event, ChangeOutcome.UNPROCESSED, error)


def _file_changes(session: Session, event: ChangeEvent) -> list[FileChange]:
    return list(session.scalars(
        select(FileChange).where(FileChange.change_event_id == event.id).order_by(FileChange.position)
    ))


def _recorder(session: Session, event: ChangeEvent,
              purpose: ModelRequestPurpose = ModelRequestPurpose.SELECT_SECTIONS):
    def record(parts: list[str], answer: ModelAnswer, error: str | None) -> None:
        session.add(ModelRequest(
            job_id=session.info.get("job_id"),
            change_event_id=event.id,
            purpose=purpose.value,
            model=answer.model,
            settings=answer.settings,
            request={"parts": parts},
            response={"text": answer.text},
            validation_error=error,
            input_tokens=answer.input_tokens,
            cached_input_tokens=answer.cached_input_tokens,
            output_tokens=answer.output_tokens,
        ))
        session.flush()

    return record


def _refresh_indexes(session: Session, event: ChangeEvent, config: AriadneConfig, docs: DocumentationConnector,
                     only: str | None = None) -> list[str]:
    """Refresh the index of every target to search; a replayed change uses the versions of its trigger."""
    versions = replay_versions(session, event)
    names = []
    for documentation in config.documentation_targets:
        if (versions is not None and documentation.name not in versions) or only not in (None, documentation.name):
            continue
        row = session.scalars(
            select(DocumentationTarget).where(DocumentationTarget.name == documentation.name)
        ).one_or_none()
        if row is None:
            row = DocumentationTarget(name=documentation.name, branch=documentation.branch)
            session.add(row)
            session.flush()
        refresh_index(session, row, docs, documentation, version=None if versions is None else versions[documentation.name])
        names.append(documentation.name)
    return names


def _prepare(session: Session, event: ChangeEvent, source: str, config: AriadneConfig,
             documents: list[tuple[str, str]], new_section: bool) -> None:
    for target, path in documents:
        queue.enqueue(
            session,
            JobType.PREPARE_PROPOSAL,
            {"change_event_id": event.id, "target": target, "document_path": path, "new_section": new_section},
            serial_key=serial_key_of_source(source),
            max_attempts=config.limits.job_max_attempts,
        )


def _finish(event: ChangeEvent, outcome: ChangeOutcome, reason: str | None,
            kind: ReasonKind = ReasonKind.FAILED) -> None:
    event.outcome = outcome.value
    event.outcome_reason = reason
    event.reason_kind = kind.value if outcome == ChangeOutcome.UNPROCESSED else None
