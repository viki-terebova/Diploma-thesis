"""The job *regenerate*: a new version of a proposal on the reviewer's request.

Steps 6 and 7 again for the sections and change events the proposal already has, from the current text of the
document, with the previous version and the answers of the reviewer as the last part of the request; on *wrong
text*, with the reviewer's edits and comment instead of the answers. A rejected
answer, a request that is too large, or a document that cannot be prepared returns the proposal to the state of
the payload (`back_to`) with the reason; the previous version and the answers stay. An unreachable model raises,
so that the job is retried; after the last attempt `fail_regeneration` does the same. Each step is reported
to the runner as it starts.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ariadne_doc_assistant.catalog import CatalogError, parse_documentation_catalog
from ariadne_doc_assistant.configuration import AriadneConfig
from ariadne_doc_assistant.connectors import DocumentationConnector, SourceConnector
from ariadne_doc_assistant.jobs import progress, queue
from ariadne_doc_assistant.model import ModelAdapter
from ariadne_doc_assistant.storage.enums import LinkSource, ProposalState, VersionReason
from ariadne_doc_assistant.storage.models import ChangeEvent, ModelRequest, Proposal, ProposalVersion, Question, SectionEdit
from ariadne_doc_assistant.workflow.checks import Context, blocking, needs_no_edit, review
from ariadne_doc_assistant.workflow.generate import NEW, Previous, build_request, generate
from ariadne_doc_assistant.workflow.load import DocumentUnusable, load
from ariadne_doc_assistant.workflow.prepare_proposal import catalog_of, changes_of, recorder, store
from ariadne_doc_assistant.workflow.reserve import reservation_of
from ariadne_doc_assistant.workflow.select_sections import AnswerRejected, RequestTooLarge


def regenerate(
    session: Session,
    payload: dict[str, Any],
    config: AriadneConfig,
    sources: SourceConnector,
    docs: DocumentationConnector,
    model: ModelAdapter,
) -> None:
    proposal = _draft(session, payload)
    if proposal is None:
        return
    target_config = config.target(proposal.target)
    if target_config is None:
        return _back(proposal, payload, f"{proposal.target} is no longer a configured documentation target")

    last = session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == proposal.id)
                           .order_by(ProposalVersion.number.desc()).limit(1)).one()
    edits = list(session.scalars(select(SectionEdit).where(SectionEdit.version_id == last.id).order_by(SectionEdit.id)))
    gap = next((e for e in edits if _is_new_section(e)), None)
    new_section = gap is not None
    progress.report(session, "load")
    reservation = reservation_of(session, proposal, new_section=new_section)
    target, path = proposal.target, proposal.document_path
    try:
        material = load(docs, target_config, path, reservation.sections, new_section=new_section)
    except DocumentUnusable as error:
        return _back(proposal, payload, str(error))
    try:
        documentation = parse_documentation_catalog(docs.read_catalog(target_config, material.version))
    except CatalogError as error:
        return _back(proposal, payload, str(error))
    changes = changes_of(session, reservation)
    newest = session.get(ChangeEvent, reservation.event_ids[-1])
    catalog = catalog_of(session, newest, config, sources)
    previous = _previous(session, last, edits, payload.get("comment"))
    context = Context(material=material, changes=changes, changelog=documentation.is_changelog(path),
                      inputs="\n\n".join(build_request(material, target, path, changes, catalog, new_section,
                                                       previous)[1:]))

    requests: list[ModelRequest] = []
    try:
        generation = generate(
            model, material, target, path, changes, catalog, new_section,
            retries=config.limits.model_answer_retries,
            max_request_tokens=config.model_for("generate", payload.get("model")).max_request_tokens,
            record=recorder(session, newest.id, requests), check=lambda answer: blocking(answer, context),
            previous=previous, report=lambda *step: progress.report(session, *step),
        )
    except RequestTooLarge as error:
        return _back(proposal, payload, f"the request to the model is too large: {error}")
    except AnswerRejected as error:
        return _back(proposal, payload, str(error))

    source = LinkSource(gap.link_sources[0]) if gap is not None and gap.link_sources else LinkSource.CATALOG
    version = store(session, reservation, material, generation, review(generation, context), source,
                    VersionReason(payload["reason"]), payload.get("comment"))
    session.execute(update(ModelRequest).where(ModelRequest.id.in_([r.id for r in requests]))
                    .values(proposal_version_id=version.id))
    if needs_no_edit(generation, material):
        proposal.state = ProposalState.NOT_NEEDED.value
    else:
        progress.report(session, "route")
        proposal.state = (ProposalState.NEEDS_CONTEXT if generation.questions else ProposalState.READY_FOR_REVIEW).value
    session.flush()


def fail_regeneration(session: Session, payload: dict[str, Any], error: str) -> None:
    """After the last attempt of the job, the proposal returns to the state before the request."""
    proposal = _draft(session, payload)
    if proposal is not None:
        _back(proposal, payload, error)
        session.flush()


def _draft(session: Session, payload: dict[str, Any]) -> Proposal | None:
    proposal_id = queue.reference(payload, "proposal_id")
    proposal = session.get(Proposal, proposal_id, with_for_update=True) if proposal_id is not None else None
    if proposal is None or proposal.state != ProposalState.DRAFT.value:
        return None  # superseded, outdated, or finished meanwhile
    return proposal


def _back(proposal: Proposal, payload: dict[str, Any], reason: str) -> None:
    proposal.state = ProposalState(payload["back_to"]).value
    proposal.failure_reason = reason


def _is_new_section(edit: SectionEdit) -> bool:
    return edit.old_text is None and edit.section_fingerprint is None and edit.excluded_reason is None


def _previous(session: Session, version: ProposalVersion, edits: list[SectionEdit], comment: str | None) -> Previous:
    kept = [(NEW if _is_new_section(e) else e.section_id, e) for e in edits if e.excluded_reason is None]
    texts = {key: None if e.no_edit_needed else e.final_text if e.final_text is not None else e.proposed_text
             for key, e in kept}
    edited = frozenset(key for key, e in kept if not e.no_edit_needed and e.final_text is not None)
    questions = session.scalars(select(Question).where(Question.version_id == version.id).order_by(Question.id))
    return Previous(texts=texts, answers=[(q.text, q.answer) for q in questions if q.answer is not None],
                    edited=edited, comment=comment)
