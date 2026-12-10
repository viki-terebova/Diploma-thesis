"""The jobs *prepare proposal* and *process again*: steps 5-8 for one document.

Everything is done in the caller's transaction. An unreachable model or Git server raises, so that the job
is retried; after the last attempt `fail_document` makes the document unprocessed. A rejected answer, a
request that is too large, or a document that cannot be prepared leaves the `draft` with the reason.

The payload of *process again* names the outdated proposal (`proposal_id`), whose sections and change events
the new `draft` takes over. A document named by a reviewer (`named_in`, the rejected proposal) marks
the new section of a gap as named by the reviewer.

The round of hints: once the first answer passes the checks, the sections it hints at are sent with the
original ones in one more request, and its answer replaces the first. A hinted section held by another open
proposal is not sent; one that cannot be loaded, e.g. because of a secret, is not sent either. If the second
request fails, the first answer stands. A hinted section the second answer edits is reserved.

Each step is reported to the runner as it starts, so that the job shows where it is.
"""

from __future__ import annotations

import uuid

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ariadne_doc_assistant.catalog import CatalogError, SourceCatalog, parse_documentation_catalog, parse_source_catalog
from ariadne_doc_assistant.configuration import AriadneConfig, TargetConfig
from ariadne_doc_assistant.connectors import DocumentationConnector, SourceConnector
from ariadne_doc_assistant.jobs import progress, queue
from ariadne_doc_assistant.model import ModelAdapter, ModelAnswer
from ariadne_doc_assistant.storage.enums import (
    OPEN_PROPOSAL_STATES,
    DocumentOutcome,
    HintOutcome,
    LinkSource,
    MarkingKind,
    ModelRequestPurpose,
    ProposalState,
    ReasonKind,
    VersionReason,
)
from ariadne_doc_assistant.storage.models import (
    ChangeEvent,
    CheckWarning,
    DocumentResult,
    FileChange,
    Hint,
    KeyChange,
    Marking,
    ModelRequest,
    Proposal,
    ProposalSection,
    ProposalVersion,
    Question,
    SectionEdit,
    SourceRepository,
    ValueSource,
)
from ariadne_doc_assistant.workflow.auto_accept import accept_if_clean
from ariadne_doc_assistant.workflow.checks import Context, SectionFindings, blocking, needs_no_edit, review
from ariadne_doc_assistant.workflow.generate import NEW, ChangeInput, Generation, build_request, generate
from ariadne_doc_assistant.workflow.index import replay_versions
from ariadne_doc_assistant.workflow.load import DocumentUnusable, Material, load
from ariadne_doc_assistant.workflow.reserve import Reservation, reserve
from ariadne_doc_assistant.workflow.select_sections import AnswerRejected, RequestTooLarge

_FINISHED = {DocumentOutcome.PROPOSAL.value, DocumentOutcome.NO_EDIT_NEEDED.value}
_HOLDING = [s.value for s in OPEN_PROPOSAL_STATES] + [ProposalState.APPLYING.value]


@dataclass(frozen=True)
class HintRecord:
    section_id: str
    reason: str
    outcome: HintOutcome
    other_proposal_id: uuid.UUID | None = None


def prepare_proposal(
    session: Session,
    payload: dict[str, Any],
    config: AriadneConfig,
    sources: SourceConnector,
    docs: DocumentationConnector,
    model: ModelAdapter,
) -> None:
    event = session.get(ChangeEvent, queue.reference(payload, "change_event_id"))
    target, path, new_section = payload["target"], payload["document_path"], bool(payload.get("new_section"))
    if event is None:
        return
    existing = _result(session, event.id, target, path)
    if existing is not None and existing.outcome in _FINISHED:
        return  # finished by an earlier run of this job
    target_config = config.target(target)
    if target_config is None:
        return fail_document(session, payload, f"{target} is no longer a configured documentation target")

    # step 5: reserve and load
    progress.report(session, "load")
    outdated_id = queue.reference(payload, "proposal_id")
    again = session.get(Proposal, outdated_id, with_for_update=True) if outdated_id is not None else None
    reservation = reserve(session, event, target, path, new_section=new_section, again=again)
    proposal = reservation.proposal
    try:
        version = documentation_version(session, event, target)
        material = load(docs, target_config, path, reservation.sections, new_section=new_section, version=version)
    except DocumentUnusable as error:
        return _failed(session, event, target, path, proposal, str(error), ReasonKind.BY_HAND)
    try:
        documentation = parse_documentation_catalog(docs.read_catalog(target_config, material.version))
    except CatalogError as error:
        return _failed(session, event, target, path, proposal, str(error))
    changes = changes_of(session, reservation)
    catalog = catalog_of(session, event, config, sources)
    requests: list[ModelRequest] = []

    def generate_for(material: Material, note: str | None = None) -> tuple[Generation, Context]:
        context = Context(material=material, changes=changes, changelog=documentation.is_changelog(path),
                          inputs="\n\n".join(build_request(material, target, path, changes, catalog, new_section)[1:]))
        generation = generate(
            model, material, target, path, changes, catalog, new_section,
            retries=config.limits.model_answer_retries,
            max_request_tokens=config.model_for("generate", payload.get("model")).max_request_tokens,
            record=recorder(session, event.id, requests), check=lambda answer: blocking(answer, context),
            report=lambda *step: progress.report(session, *step), note=note,
        )
        return generation, context

    # steps 6 and 7: generate; blocking checks reject the answer inside the retries
    try:
        generation, context = generate_for(material)
    except RequestTooLarge as error:
        return _failed(session, event, target, path, proposal, f"the request to the model is too large: {error}",
                       ReasonKind.BY_HAND)
    except AnswerRejected as error:
        return _failed(session, event, target, path, proposal, str(error))

    # the round of hints
    hints = [HintRecord(section_id, reason, HintOutcome.ONLY_SHOWN) for section_id, reason in _unique(generation.hints)]
    if not new_section and hints:
        hints = [_held(session, event, proposal, hint) for hint in hints]
        hinted = [h.section_id for h in hints if h.outcome == HintOutcome.ONLY_SHOWN]
        if hinted:
            material, generation, context, hints = _round(
                session, proposal, docs, target_config, path, version, reservation, (material, generation, context),
                hints, hinted, generate_for)

    new_section_source = LinkSource.REVIEWER if payload.get("named_in") is not None else LinkSource.CATALOG
    version = store(session, reservation, material, generation, review(generation, context), new_section_source,
                    VersionReason.FIRST, hints=hints)
    session.execute(update(ModelRequest).where(ModelRequest.id.in_([r.id for r in requests]))
                    .values(proposal_version_id=version.id))
    proposal.failure_reason = None
    result = _result(session, event.id, target, path)

    if needs_no_edit(generation, material):
        proposal.state = ProposalState.NOT_NEEDED.value
        reasons = [s.no_edit_reason for s in generation.sections if s.no_edit_reason]
        result.outcome, result.reason_kind = DocumentOutcome.NO_EDIT_NEEDED.value, None
        result.reason = " ".join(reasons) or "the new text equals the old text"
        session.flush()
        return

    # step 8: route to the owner team, and accept a clean proposal if the team allows it
    progress.report(session, "route")
    if proposal.state != ProposalState.DRAFT.value:
        return  # superseded meanwhile; the result is discarded
    proposal.owner_team = documentation.owner_of(path) or config.default_team
    proposal.state = (ProposalState.NEEDS_CONTEXT if generation.questions else ProposalState.READY_FOR_REVIEW).value
    result.outcome, result.reason, result.reason_kind = DocumentOutcome.PROPOSAL.value, None, None
    session.flush()
    accept_if_clean(session, config, proposal, version)
    session.flush()


def _unique(hints: list[tuple[str, str]]) -> list[tuple[str, str]]:
    seen: set[str] = set()
    unique = []
    for section_id, reason in hints:
        if section_id not in seen:
            seen.add(section_id)
            unique.append((section_id, reason))
    return unique


def _held(session: Session, event: ChangeEvent, proposal: Proposal, hint: HintRecord) -> HintRecord:
    """A hinted section that another open proposal of the document holds is not added."""
    if event.replay:
        return hint
    other = session.scalars(
        select(Proposal.id).join(ProposalSection, ProposalSection.proposal_id == Proposal.id)
        .where(Proposal.target == proposal.target, Proposal.document_path == proposal.document_path,
               Proposal.id != proposal.id, Proposal.replay.is_(False), Proposal.state.in_(_HOLDING),
               ProposalSection.section_id == hint.section_id)
        .order_by(Proposal.id).limit(1)
    ).first()
    if other is None:
        return hint
    return HintRecord(hint.section_id, hint.reason, HintOutcome.IN_ANOTHER_PROPOSAL, other)


def _with_outcome(hints: list[HintRecord], sections: set[str], outcome: HintOutcome) -> list[HintRecord]:
    return [HintRecord(h.section_id, h.reason, outcome) if h.section_id in sections else h for h in hints]


def _round(session: Session, proposal: Proposal, docs: DocumentationConnector, target_config: TargetConfig,
           path: str, version: str | None, reservation: Reservation, first: tuple[Material, Generation, Context],
           hints: list[HintRecord], hinted: list[str],
           generate_for: Callable[[Material, str | None], tuple[Generation, Context]],
           ) -> tuple[Material, Generation, Context, list[HintRecord]]:
    reserved = {**reservation.sections, **{section_id: [LinkSource.HINT.value] for section_id in hinted}}
    try:
        loaded = load(docs, target_config, path, reserved, new_section=False, version=version)
    except DocumentUnusable:
        return *first, _with_outcome(hints, set(hinted), HintOutcome.COULD_NOT_BE_PREPARED)
    unusable = {s.section_id for s in loaded.sections if s.section_id in hinted and s.excluded_reason is not None}
    usable = set(hinted) - unusable
    hints = _with_outcome(hints, unusable, HintOutcome.COULD_NOT_BE_PREPARED)
    if not usable:
        return *first, hints
    material = Material(loaded.version, [s for s in loaded.sections if s.section_id not in unusable], loaded.outline,
                        loaded.document_fingerprint)
    try:
        generation, context = generate_for(material, "round_of_hints")
    except (RequestTooLarge, AnswerRejected):
        return *first, _with_outcome(hints, usable, HintOutcome.COULD_NOT_BE_PREPARED)

    edited = {s.section_id for s in generation.sections if s.section_id in usable and not s.no_edit_needed}
    session.add_all(ProposalSection(proposal_id=proposal.id, section_id=section_id)
                    for section_id in hinted if section_id in edited)
    session.flush()
    hints = _with_outcome(hints, usable, HintOutcome.ADDED)
    known = {h.section_id for h in hints}
    hints += [HintRecord(section_id, reason, HintOutcome.ONLY_SHOWN)
              for section_id, reason in _unique(generation.hints) if section_id not in known]
    return material, generation, context, hints


def documentation_version(session: Session, event: ChangeEvent, target: str) -> str | None:
    """The version of the target a replayed change is prepared on; None for the head of its branch."""
    versions = replay_versions(session, event)
    if versions is None:
        return None
    if target not in versions:
        raise DocumentUnusable(f"the replayed change has no version of {target}")
    return versions[target]


def fail_document(session: Session, payload: dict[str, Any], error: str,
                  kind: ReasonKind = ReasonKind.FAILED) -> None:
    """After the last attempt of the job, the document is unprocessed with the reason, and so is its draft
    ."""
    event_id, target, path = queue.reference(payload, "change_event_id"), payload.get("target"), payload.get("document_path")
    if event_id is None or target is None or path is None:
        return
    result = _result(session, event_id, target, path)
    if result is None:
        result = DocumentResult(change_event_id=event_id, target=target, document_path=path)
        session.add(result)
    result.outcome, result.reason, result.reason_kind = DocumentOutcome.UNPROCESSED.value, error, kind.value
    draft = session.get(Proposal, result.proposal_id, with_for_update=True) if result.proposal_id else None
    if draft is not None and draft.state == ProposalState.DRAFT.value:
        draft.failure_reason = error
    session.flush()


def _result(session: Session, event_id: uuid.UUID, target: str, path: str) -> DocumentResult | None:
    return session.scalars(
        select(DocumentResult).where(DocumentResult.change_event_id == event_id, DocumentResult.target == target,
                                     DocumentResult.document_path == path).with_for_update()
    ).one_or_none()


def _failed(session: Session, event: ChangeEvent, target: str, path: str, proposal: Proposal, reason: str,
            kind: ReasonKind = ReasonKind.FAILED) -> None:
    proposal.failure_reason = reason
    fail_document(session, {"change_event_id": event.id, "target": target, "document_path": path}, reason, kind)


def recorder(session: Session, event_id: uuid.UUID, requests: list[ModelRequest]) -> Callable[[list[str], ModelAnswer, str | None], None]:
    """Stores every request to the model of step 6; the caller links them to the version afterwards."""

    def record(parts: list[str], answer: ModelAnswer, error: str | None) -> None:
        row = ModelRequest(
            job_id=session.info.get("job_id"), change_event_id=event_id, purpose=ModelRequestPurpose.GENERATE.value,
            model=answer.model, settings=answer.settings, request={"parts": parts}, response={"text": answer.text},
            validation_error=error, input_tokens=answer.input_tokens, cached_input_tokens=answer.cached_input_tokens,
            output_tokens=answer.output_tokens,
        )
        session.add(row)
        session.flush()
        requests.append(row)

    return record


def changes_of(session: Session, reservation: Reservation) -> list[ChangeInput]:
    changes = []
    for event_id in reservation.event_ids:
        event = session.get(ChangeEvent, event_id)
        repository = session.get(SourceRepository, event.source_repository_id)
        keys = list(session.scalars(
            select(KeyChange).where(KeyChange.change_event_id == event_id).order_by(KeyChange.position)
        ))
        files = list(session.scalars(
            select(FileChange).where(FileChange.change_event_id == event_id).order_by(FileChange.position)
        ))
        changes.append(ChangeInput(repository.name, event.description_masked, keys, files))
    return changes


def catalog_of(session: Session, event: ChangeEvent, config: AriadneConfig, sources: SourceConnector) -> SourceCatalog | None:
    repository = session.get(SourceRepository, event.source_repository_id)
    source = config.source(repository.name)
    if source is None:
        return None
    sources.fetch(source)
    try:
        return parse_source_catalog(sources.read_catalog(source, event.version_after))
    except CatalogError:
        return None  # the catalog was valid when the change was stored; a later problem only drops it


def store(session: Session, reservation: Reservation, material: Material, generation: Generation,
          findings: dict[str, SectionFindings], new_section_source: LinkSource, reason: VersionReason,
          comment: str | None = None, hints: list[HintRecord] | None = None) -> ProposalVersion:
    """Stores a new version; without `hints`, the hints of the answer are only shown."""
    proposal = reservation.proposal
    number = (session.scalar(
        select(func.max(ProposalVersion.number)).where(ProposalVersion.proposal_id == proposal.id)
    ) or 0) + 1
    version = ProposalVersion(proposal_id=proposal.id, number=number, reason=reason.value, reason_comment=comment,
                              document_fingerprint=material.document_fingerprint)
    session.add(version)
    session.flush()

    sections = {s.section_id: s for s in material.sections}
    for answer in generation.sections:
        if answer.section_id == NEW:
            edit = SectionEdit(version_id=version.id, section_id=f"#{answer.new_heading.strip()}", heading=None,
                               link_sources=[new_section_source.value], old_text=None, section_fingerprint=None)
        else:
            loaded = sections[answer.section_id]
            edit = SectionEdit(version_id=version.id, section_id=loaded.section_id, heading=loaded.heading,
                               link_sources=loaded.link_sources, old_text=loaded.text,
                               section_fingerprint=loaded.fingerprint)
        edit.proposed_text = answer.new_text
        edit.new_heading = answer.new_heading
        edit.no_edit_needed = answer.no_edit_needed
        edit.no_edit_reason = answer.no_edit_reason
        edit.key_change_ids = answer.key_change_ids
        edit.problems = answer.problems
        session.add(edit)
        session.flush()
        session.add_all(Marking(section_edit_id=edit.id, kind=kind, text=text, justification=why)
                        for kind, text, why in answer.markings)
        session.add_all(ValueSource(section_edit_id=edit.id, value=value, input=source)
                        for value, source in answer.value_sources)
        found = findings.get(answer.section_id, SectionFindings())
        session.add_all(CheckWarning(section_edit_id=edit.id, check=check, detail=detail) for check, detail in found.warnings)
        session.add_all(Marking(section_edit_id=edit.id, kind=MarkingKind.ADDED_BY_CHECK.value, text=text, justification=why)
                        for text, why in found.markings)

    for left_out in (s for s in material.sections if s.excluded_reason is not None):
        session.add(SectionEdit(version_id=version.id, section_id=left_out.section_id, heading=left_out.heading,
                                link_sources=left_out.link_sources, old_text=left_out.text or None,
                                section_fingerprint=left_out.fingerprint, excluded_reason=left_out.excluded_reason))
    if hints is None:
        hints = [HintRecord(section_id, why, HintOutcome.ONLY_SHOWN) for section_id, why in _unique(generation.hints)]
    session.add_all(Hint(version_id=version.id, section_id=h.section_id, reason=h.reason, outcome=h.outcome.value,
                         other_proposal_id=h.other_proposal_id) for h in hints)
    session.add_all(Question(version_id=version.id, text=text) for text in generation.questions)
    session.flush()
    return version
