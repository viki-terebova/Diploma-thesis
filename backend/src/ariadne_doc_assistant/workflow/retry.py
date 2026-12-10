"""Another attempt at a failed trigger, change event, or document.

Each retry puts the item back into the state it had before its job ran and creates the same job again, with
the serial key and the attempts of the first one; the item is then waiting or in progress, not unprocessed.
It runs on the stored data only and never reads the source again. An item whose job still waits or
runs gets no second job. The job of a document is *prepare proposal*, *process again*, or *resolve
change* for a document named by a reviewer.
"""

from __future__ import annotations

import uuid

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.api.errors import ApiError
from ariadne_doc_assistant.configuration import AriadneConfig
from ariadne_doc_assistant.jobs import queue
from ariadne_doc_assistant.storage.enums import ChangeOutcome, DocumentOutcome, JobState, JobType, ProposalState, TriggerResult
from ariadne_doc_assistant.storage.models import (
    ChangeEvent,
    DocumentResult,
    FileChange,
    Job,
    KeyChange,
    Proposal,
    SourceRepository,
    Trigger,
)
from ariadne_doc_assistant.workflow.process_trigger import serial_key_of_source


def active_job(session: Session, type: JobType, **payload: object) -> Job | None:
    """A waiting or taken job of the type whose payload refers to the same item."""
    query = select(Job).where(Job.type == type.value, Job.state.in_([JobState.WAITING.value, JobState.TAKEN.value]))
    for key, value in payload.items():
        query = query.where(Job.payload[key].astext == str(value))
    return session.scalars(query.order_by(Job.id).limit(1)).first()


def refuse_if_running(job: Job | None, item: str, **extra: object) -> None:
    if job is not None:
        raise ApiError(409, "job_active", f"{item} already has job {job.code}, which waits or runs",
                       job_code=job.code, **extra)


def _source_key(session: Session, repository_id: uuid.UUID) -> str:
    return serial_key_of_source(session.get(SourceRepository, repository_id).name)


def retry_trigger(session: Session, config: AriadneConfig, code: str) -> Job:
    trigger = session.scalars(select(Trigger).where(Trigger.code == code).with_for_update()).one_or_none()
    if trigger is None:
        raise ApiError(404, "not_found", f"trigger {code} does not exist")
    if trigger.result != TriggerResult.FAILED.value:
        raise ApiError(409, "invalid_state", f"a trigger that is {trigger.result} cannot be retried", state=trigger.result)
    refuse_if_running(active_job(session, JobType.PROCESS_TRIGGER, trigger_id=trigger.id), f"trigger {code}",
                      state=trigger.result)
    trigger.result, trigger.reason = TriggerResult.WAITING.value, None
    return queue.enqueue(session, JobType.PROCESS_TRIGGER, {"trigger_id": trigger.id},
                         serial_key=_source_key(session, trigger.source_repository_id),
                         max_attempts=config.limits.job_max_attempts)


def resolvable():
    """Whether a change event has key changes or file changes for step 4."""
    return or_(exists().where(KeyChange.change_event_id == ChangeEvent.id),
               exists().where(FileChange.change_event_id == ChangeEvent.id))


def retry_change(session: Session, config: AriadneConfig, code: str) -> Job:
    """Step 4 again on the stored event."""
    event = session.scalars(select(ChangeEvent).where(ChangeEvent.code == code).with_for_update()).one_or_none()
    if event is None:
        raise ApiError(404, "not_found", f"change {code} does not exist")
    if event.outcome != ChangeOutcome.UNPROCESSED.value:
        raise ApiError(409, "invalid_state", f"a change that is {event.outcome or 'in progress'} cannot be retried",
                       state=event.outcome)
    if not session.scalar(select(resolvable()).where(ChangeEvent.id == event.id)):
        raise ApiError(409, "invalid_state",
                       f"change {code} has no key change and no file change to resolve; the next trigger after a fix "
                       "covers it",
                       state=event.outcome)
    refuse_if_running(active_job(session, JobType.RESOLVE_CHANGE, change_event_id=event.id), f"change {code}",
                      state=event.outcome)
    event.outcome, event.outcome_reason, event.reason_kind = None, None, None
    return queue.enqueue(session, JobType.RESOLVE_CHANGE, {"change_event_id": event.id},
                         serial_key=_source_key(session, event.source_repository_id),
                         max_attempts=config.limits.job_max_attempts)


DOCUMENT_JOBS = (JobType.PREPARE_PROPOSAL, JobType.PROCESS_AGAIN, JobType.RESOLVE_CHANGE)


def _document_jobs(result: DocumentResult):
    return (select(Job).where(Job.type.in_([t.value for t in DOCUMENT_JOBS]),
                              Job.payload["change_event_id"].astext == str(result.change_event_id),
                              Job.payload["target"].astext == result.target,
                              Job.payload["document_path"].astext == result.document_path)
            .order_by(Job.id.desc()).limit(1))


def document_job(session: Session, result: DocumentResult) -> Job | None:
    """The waiting or taken job of the document, if any."""
    return session.scalars(_document_jobs(result).where(
        Job.state.in_([JobState.WAITING.value, JobState.TAKEN.value]))).first()


def last_document_job(session: Session, result: DocumentResult) -> Job | None:
    """The newest job of the document in any state."""
    return session.scalars(_document_jobs(result)).first()


def retry_document(session: Session, config: AriadneConfig, result_id: uuid.UUID) -> Job:
    result = session.get(DocumentResult, result_id, with_for_update=True)
    if result is None:
        raise ApiError(404, "not_found", f"document result {result_id} does not exist")
    if result.outcome != DocumentOutcome.UNPROCESSED.value:
        raise ApiError(409, "invalid_state", f"a document that is {result.outcome or 'in progress'} cannot be retried",
                       state=result.outcome)
    refuse_if_running(document_job(session, result), f"{result.target}:{result.document_path}", state=result.outcome)
    return prepare_again(session, config, result)


def prepare_again(session: Session, config: AriadneConfig, result: DocumentResult) -> Job:
    """The last job of the document again; *prepare proposal* reuses the `draft` of the document."""
    event = session.get(ChangeEvent, result.change_event_id)
    previous = last_document_job(session, result)
    if previous is not None:
        type, payload = JobType(previous.type), dict(previous.payload)
    else:
        type, payload = JobType.PREPARE_PROPOSAL, {
            "change_event_id": event.id, "target": result.target, "document_path": result.document_path,
            "new_section": False,
        }
    result.outcome, result.reason, result.reason_kind = None, None, None
    draft = session.get(Proposal, result.proposal_id, with_for_update=True) if result.proposal_id else None
    if draft is not None and draft.state == ProposalState.DRAFT.value:
        draft.failure_reason = None
        draft.revision += 1
    return queue.enqueue(session, type, payload, serial_key=_source_key(session, event.source_repository_id),
                         max_attempts=config.limits.job_max_attempts)
