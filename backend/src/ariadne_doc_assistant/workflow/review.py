"""Step 9: the actions of the reviewer on a proposal.

The proposal service of section 6 for these actions: the only place that changes the state of a proposal on
the reviewer's request. Every action locks the proposal, compares the revision the reviewer saw, and checks
that the state allows it; a successful action increases the revision.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.api.errors import ApiError, invalid_request
from ariadne_doc_assistant.configuration import AriadneConfig
from ariadne_doc_assistant.jobs import queue
from ariadne_doc_assistant.storage.enums import (
    DecisionAction,
    DocumentOutcome,
    JobType,
    ProposalState,
    RejectReason,
    VersionReason,
)
from ariadne_doc_assistant.storage.models import (
    ChangeEvent,
    Decision,
    DocumentationTarget,
    DocumentResult,
    Job,
    Proposal,
    ProposalChange,
    ProposalVersion,
    Question,
    SectionEdit,
    SectionIndex,
    SourceRepository,
)
from ariadne_doc_assistant.workflow import retry
from ariadne_doc_assistant.workflow.checks import unsafe_findings
from ariadne_doc_assistant.workflow.process_trigger import serial_key_of_source


def serial_key_of_target(name: str) -> str:
    """Writes into one documentation repository run one at a time."""
    return f"target:{name}"


def serial_key_of_proposal(proposal_id: uuid.UUID) -> str:
    """One action at a time per proposal."""
    return f"proposal:{proposal_id}"


def _conflict(proposal: Proposal, code: str, message: str) -> ApiError:
    return ApiError(409, code, message, state=proposal.state, revision=proposal.revision)


def _proposal(session: Session, proposal_id: uuid.UUID, revision: int, states: set[ProposalState], action: str) -> Proposal:
    proposal = session.get(Proposal, proposal_id, with_for_update=True)
    if proposal is None:
        raise ApiError(404, "not_found", f"proposal {proposal_id} does not exist")
    if proposal.revision != revision:
        raise _conflict(proposal, "revision_changed",
                        f"proposal {proposal.code} changed meanwhile; reload it to see revision {proposal.revision}")
    if proposal.state not in {s.value for s in states}:
        raise _conflict(proposal, "invalid_state", f"a proposal in the state {proposal.state} cannot be {action}")
    return proposal


def _last_version(session: Session, proposal: Proposal) -> ProposalVersion | None:
    return session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == proposal.id)
                           .order_by(ProposalVersion.number.desc()).limit(1)).first()


def _last_edits(session: Session, proposal: Proposal) -> list[SectionEdit]:
    version = _last_version(session, proposal)
    if version is None:
        return []
    return list(session.scalars(select(SectionEdit).where(SectionEdit.version_id == version.id).order_by(SectionEdit.id)))


def answer(session: Session, config: AriadneConfig, proposal_id: uuid.UUID, revision: int,
           answers: list[tuple[uuid.UUID, str]]) -> Job:
    """Store one answer to every question of the last version and request a new version."""
    proposal = _proposal(session, proposal_id, revision, {ProposalState.NEEDS_CONTEXT}, "answered")
    if proposal.replay:
        raise _conflict(proposal, "invalid_state", "a replayed proposal gets no new version")
    version = _last_version(session, proposal)
    questions = {q.id: q for q in session.scalars(select(Question).where(Question.version_id == version.id))}
    given = [question_id for question_id, _ in answers]
    if sorted(given) != sorted(questions):
        raise invalid_request("every question of the last version needs exactly one answer")
    if any(not text.strip() for _, text in answers):
        raise invalid_request("an answer cannot be empty")
    now = datetime.now(timezone.utc)
    for question_id, text in answers:
        questions[question_id].answer, questions[question_id].answered_at = text, now
    proposal.state = ProposalState.DRAFT.value
    proposal.failure_reason = None
    proposal.revision += 1
    return queue.enqueue(session, JobType.REGENERATE,
                         {"proposal_id": proposal.id, "back_to": ProposalState.NEEDS_CONTEXT.value,
                          "reason": VersionReason.ANSWER.value},
                         serial_key=serial_key_of_proposal(proposal.id), max_attempts=config.limits.job_max_attempts)


def new_version(session: Session, config: AriadneConfig, proposal_id: uuid.UUID, revision: int, comment: str) -> Job:
    """Request a new version on *wrong text*; the comment travels with the job."""
    if not comment.strip():
        raise invalid_request("the comment of wrong text cannot be empty")
    proposal = _proposal(session, proposal_id, revision, {ProposalState.READY_FOR_REVIEW},
                         "given a new version")
    if proposal.replay:
        raise _conflict(proposal, "invalid_state", "a replayed proposal gets no new version")
    proposal.state = ProposalState.DRAFT.value
    proposal.failure_reason = None
    proposal.revision += 1
    return queue.enqueue(session, JobType.REGENERATE,
                         {"proposal_id": proposal.id, "back_to": ProposalState.READY_FOR_REVIEW.value,
                          "reason": VersionReason.WRONG_TEXT.value, "comment": comment},
                         serial_key=serial_key_of_proposal(proposal.id), max_attempts=config.limits.job_max_attempts)


def requested_comment(session: Session, proposal: Proposal) -> str | None:
    """The comment of the last request *wrong text* when it failed, so that it can be sent again."""
    if proposal.state != ProposalState.READY_FOR_REVIEW.value or proposal.failure_reason is None:
        return None
    payload = session.scalar(select(Job.payload).where(Job.type == JobType.REGENERATE.value,
                                                       Job.serial_key == serial_key_of_proposal(proposal.id))
                             .order_by(Job.id.desc()).limit(1))
    return payload.get("comment") if payload is not None else None


def _has_proposed_edit(edit: SectionEdit) -> bool:
    """The schema keeps the proposed text empty for a section without an edit and for one left out."""
    return edit.proposed_text is not None


def edit_section(session: Session, proposal_id: uuid.UUID, section_id: str, revision: int, final_text: str | None) -> None:
    """Store the reviewer's text of a section of the last version; None removes it."""
    proposal = _proposal(session, proposal_id, revision, {ProposalState.READY_FOR_REVIEW}, "edited")
    edit = next((e for e in _last_edits(session, proposal) if e.section_id == section_id), None)
    if edit is None:
        raise ApiError(404, "not_found", f"proposal {proposal.code} has no section {section_id}")
    if not _has_proposed_edit(edit):
        raise _conflict(proposal, "not_editable", f"the section {section_id} has no proposed edit")
    if final_text is not None:
        findings = unsafe_findings(final_text)
        if findings:
            raise ApiError(422, "unsafe_text",
                           "the text contains a value that looks like a secret or a link with a disallowed scheme",
                           findings=[{"line": f.line, "kind": f.kind, "detail": f.detail} for f in findings])
    edit.final_text = final_text
    proposal.revision += 1


def accept(session: Session, config: AriadneConfig, proposal_id: uuid.UUID, revision: int,
           decided_by: uuid.UUID | None = None) -> Job:
    """Accept the whole proposal and create the job that writes it; returns the job id."""
    proposal = _proposal(session, proposal_id, revision, {ProposalState.READY_FOR_REVIEW}, "accepted")
    if proposal.replay:
        raise _conflict(proposal, "invalid_state", "a replayed proposal cannot be accepted")
    return approve(session, config, proposal, decided_by=decided_by)


def approve(session: Session, config: AriadneConfig, proposal: Proposal, *, decided_by: uuid.UUID | None = None,
            setting_change_id: uuid.UUID | None = None) -> Job:
    """Accept a locked proposal ready for review; with a change of the setting the decision is automatic."""
    for edit in _last_edits(session, proposal):
        if _has_proposed_edit(edit) and edit.final_text is None:
            edit.final_text = edit.proposed_text
    proposal.state = ProposalState.APPLYING.value
    proposal.revision += 1
    session.add(Decision(proposal_id=proposal.id, action=DecisionAction.ACCEPT.value, decided_by=decided_by,
                         automatic=setting_change_id is not None, setting_change_id=setting_change_id))
    return queue.enqueue(session, JobType.WRITE_PROPOSAL, {"proposal_id": proposal.id},
                         serial_key=serial_key_of_target(proposal.target), max_attempts=config.limits.job_max_attempts)


def _events(session: Session, proposal: Proposal) -> list[ChangeEvent]:
    """The change events of the proposal, oldest first."""
    return list(session.scalars(
        select(ChangeEvent).join(ProposalChange, ProposalChange.change_event_id == ChangeEvent.id)
        .where(ProposalChange.proposal_id == proposal.id).order_by(ChangeEvent.id)
    ))


def _result(session: Session, event_id: uuid.UUID, target: str, path: str) -> DocumentResult | None:
    return session.scalars(
        select(DocumentResult).where(DocumentResult.change_event_id == event_id, DocumentResult.target == target,
                                     DocumentResult.document_path == path).with_for_update()
    ).one_or_none()


def _source_key(session: Session, event: ChangeEvent) -> str:
    return serial_key_of_source(session.get(SourceRepository, event.source_repository_id).name)


def _place(session: Session, config: AriadneConfig, proposal: Proposal, place: str | None) -> tuple[str, str]:
    """The document a reviewer named for the wrong place: `target:path` of an indexed document."""
    target, _, path = (place or "").partition(":")
    if not target or not path:
        raise ApiError(400, "invalid_request", "name the right document as target:path")
    if config.target(target) is None:
        raise ApiError(400, "invalid_request", f"{target} is not a configured documentation target")
    if (target, path) == (proposal.target, proposal.document_path):
        raise ApiError(400, "invalid_request", f"proposal {proposal.code} is already for {place}; name another document")
    indexed = session.scalar(
        select(SectionIndex.id).join(DocumentationTarget, DocumentationTarget.id == SectionIndex.target_id)
        .where(DocumentationTarget.name == target, SectionIndex.path == path).limit(1)
    )
    if indexed is None:
        raise ApiError(400, "invalid_request", f"{path} is not a document of {target} in the index")
    return target, path


def reject(session: Session, config: AriadneConfig, proposal_id: uuid.UUID, revision: int, reason: str,
           comment: str | None, place: str | None = None, decided_by: uuid.UUID | None = None) -> None:
    """Close the proposal with the reviewer's reason. For the wrong place, step 4 runs again for every
    change event of the proposal, limited to the document the reviewer named."""
    if reason not in (RejectReason.WRONG_PLACE.value, RejectReason.NO_DOCUMENTATION_NEEDED.value):
        raise ApiError(400, "invalid_request", f"{reason!r} is not a reason the reviewer can choose")
    if place is not None and reason != RejectReason.WRONG_PLACE.value:
        raise ApiError(400, "invalid_request", "a place is named only for the reason wrong place")
    proposal = _proposal(session, proposal_id, revision,
                         {ProposalState.READY_FOR_REVIEW, ProposalState.NEEDS_CONTEXT}, "rejected")
    events: list[ChangeEvent] = []
    if reason == RejectReason.WRONG_PLACE.value:
        target, path = _place(session, config, proposal, place)
        events = _events(session, proposal)
        for event in events:
            if _result(session, event.id, target, path) is not None:
                raise ApiError(400, "invalid_request", f"change {event.code} was already processed for {place}")
    proposal.state = ProposalState.REJECTED.value
    proposal.revision += 1
    session.add(Decision(proposal_id=proposal.id, action=DecisionAction.REJECT.value, reason=reason, comment=comment,
                         place=place, decided_by=decided_by))
    for event in events:
        session.add(DocumentResult(change_event_id=event.id, target=target, document_path=path))
        queue.enqueue(session, JobType.RESOLVE_CHANGE,
                      {"change_event_id": event.id, "target": target, "document_path": path, "named_in": proposal.id},
                      serial_key=_source_key(session, event), max_attempts=config.limits.job_max_attempts)


# --- an outdated proposal ---


def processed_again(session: Session, proposal: Proposal) -> bool:
    """Whether an outdated proposal was processed again: its job waits or runs, it failed, or the new proposal
    exists."""
    if proposal.superseded_by_id is not None:
        return True
    return session.scalar(
        select(DocumentResult.id).where(DocumentResult.proposal_id == proposal.id,
                                        DocumentResult.outcome.is_distinct_from(DocumentOutcome.PROPOSAL.value))
        .limit(1)
    ) is not None


def reprocess(session: Session, config: AriadneConfig, proposal_id: uuid.UUID, revision: int) -> Job:
    """Prepare a new proposal from the current text of the document of an outdated proposal."""
    proposal = _proposal(session, proposal_id, revision, {ProposalState.OUTDATED}, "processed again")
    retry.refuse_if_running(retry.active_job(session, JobType.PROCESS_AGAIN, proposal_id=proposal.id),
                            f"proposal {proposal.code}", state=proposal.state, revision=proposal.revision)
    events = _events(session, proposal)
    if not events:
        raise _conflict(proposal, "invalid_state", f"proposal {proposal.code} has no change event to process again")
    if processed_again(session, proposal):
        raise _conflict(proposal, "invalid_state", f"proposal {proposal.code} was already processed again")
    event = events[-1]
    result = _result(session, event.id, proposal.target, proposal.document_path)
    if result is None:
        result = DocumentResult(change_event_id=event.id, target=proposal.target, document_path=proposal.document_path,
                                proposal_id=proposal.id)
        session.add(result)
    previous = retry.last_document_job(session, result)
    payload = {"proposal_id": proposal.id, "change_event_id": event.id, "target": proposal.target,
               "document_path": proposal.document_path,
               "new_section": bool(previous.payload.get("new_section")) if previous is not None else False}
    if previous is not None and previous.payload.get("named_in") is not None:
        payload["named_in"] = previous.payload["named_in"]
    result.outcome, result.reason, result.reason_kind = None, None, None
    proposal.revision += 1
    return queue.enqueue(session, JobType.PROCESS_AGAIN, payload, serial_key=_source_key(session, event),
                         max_attempts=config.limits.job_max_attempts)


# --- a failed write or a failed first generation ---


def _failed(session: Session, proposal_id: uuid.UUID, revision: int, action: str) -> tuple[Proposal, DocumentResult | None]:
    """The proposal in `apply_failed`, or a `draft` whose document is unprocessed, with that document."""
    proposal = _proposal(session, proposal_id, revision, {ProposalState.APPLY_FAILED, ProposalState.DRAFT}, action)
    if proposal.state == ProposalState.DRAFT.value:
        document = failed_document(session, proposal, lock=True)
        if document is None:
            raise _conflict(proposal, "invalid_state", f"a draft that is being prepared cannot be {action}")
        retry.refuse_if_running(retry.document_job(session, document), f"proposal {proposal.code}",
                                state=proposal.state, revision=proposal.revision)
        return proposal, document
    retry.refuse_if_running(retry.active_job(session, JobType.WRITE_PROPOSAL, proposal_id=proposal.id),
                            f"proposal {proposal.code}", state=proposal.state, revision=proposal.revision)
    return proposal, None


def failed_document(session: Session, proposal: Proposal, lock: bool = False) -> DocumentResult | None:
    """The unprocessed document whose draft this proposal is."""
    query = (select(DocumentResult).where(DocumentResult.proposal_id == proposal.id,
                                          DocumentResult.outcome == DocumentOutcome.UNPROCESSED.value)
             .order_by(DocumentResult.id.desc()).limit(1))
    return session.scalars(query.with_for_update() if lock else query).first()


def retry_failed(session: Session, config: AriadneConfig, proposal_id: uuid.UUID, revision: int) -> Job:
    """Write a failed write again, or prepare a failed draft again; a replay is never written."""
    proposal, document = _failed(session, proposal_id, revision, "retried")
    if document is not None:
        return retry.prepare_again(session, config, document)
    if proposal.replay:
        raise _conflict(proposal, "invalid_state", "a replayed proposal is never written")
    proposal.state = ProposalState.APPLYING.value
    proposal.failure_reason = None
    proposal.revision += 1
    return queue.enqueue(session, JobType.WRITE_PROPOSAL, {"proposal_id": proposal.id},
                         serial_key=serial_key_of_target(proposal.target), max_attempts=config.limits.job_max_attempts)


def cancel(session: Session, proposal_id: uuid.UUID, revision: int, decided_by: uuid.UUID | None = None) -> None:
    """Close a failed proposal: *could not be written* or *could not be prepared*."""
    proposal, document = _failed(session, proposal_id, revision, "cancelled")
    reason = RejectReason.COULD_NOT_BE_WRITTEN if document is None else RejectReason.COULD_NOT_BE_PREPARED
    proposal.state = ProposalState.REJECTED.value
    proposal.revision += 1
    session.add(Decision(proposal_id=proposal.id, action=DecisionAction.REJECT.value, reason=reason.value,
                         decided_by=decided_by))
    if document is not None:
        document.outcome, document.reason, document.reason_kind = DocumentOutcome.PROPOSAL.value, None, None
