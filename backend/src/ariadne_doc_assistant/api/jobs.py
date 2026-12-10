"""The jobs of the queue. Read-only in the core."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import ColumnElement, Uuid, func, or_, select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.api.access import access_of
from ariadne_doc_assistant.api.errors import invalid_request
from ariadne_doc_assistant.jobs.queue import reference
from ariadne_doc_assistant.storage.enums import JobState, JobType
from ariadne_doc_assistant.storage.models import ChangeEvent, Job, Proposal, Trigger

router = APIRouter(prefix="/api")

LIMIT = 500

STEPS: dict[str, list[int]] = {
    JobType.PROCESS_TRIGGER: [1, 2, 3],
    JobType.RESOLVE_CHANGE: [4],
    JobType.PREPARE_PROPOSAL: [5, 6, 7, 8],
    JobType.REGENERATE: [6, 7, 8],
    JobType.PROCESS_AGAIN: [5, 6, 7, 8],
    JobType.WRITE_PROPOSAL: [10],
}


class JobRow(BaseModel):
    id: uuid.UUID
    code: str
    type: str
    state: str
    attempts: int
    max_attempts: int
    last_error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    steps: list[int]
    trigger_code: str | None
    change_code: str | None
    proposal_code: str | None


def _visible(request: Request, session: Session) -> ColumnElement[bool] | None:
    """The jobs of a proposal follow its rights; other jobs are visible to all."""
    allowed = access_of(request, session).condition()
    if allowed is None:
        return None
    return or_(~Job.payload.has_key("proposal_id"),
               Job.payload["proposal_id"].astext.cast(Uuid).in_(select(Proposal.id).where(allowed)))


def _codes(session: Session, model, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    return dict(session.execute(select(model.id, model.code).where(model.id.in_(ids))).tuples().all())


@router.get("/jobs", response_model=list[JobRow])
def list_jobs(request: Request, state: str | None = None) -> list[dict]:
    query = select(Job)
    if state:
        if state not in {s.value for s in JobState}:
            raise invalid_request(f"unknown state {state!r}")
        query = query.where(Job.state == state)
    with request.app.state.session_factory() as session:
        if (visible := _visible(request, session)) is not None:
            query = query.where(visible)
        jobs = list(session.scalars(query.order_by(Job.id.desc()).limit(LIMIT)))
        refs = [(reference(j.payload, "trigger_id"), reference(j.payload, "change_event_id"),
                 reference(j.payload, "proposal_id")) for j in jobs]
        trigger_ids = {t for t, _, _ in refs if t is not None}
        triggers = {row.id: (row.code, row.change_event_id) for row in session.execute(
            select(Trigger.id, Trigger.code, Trigger.change_event_id).where(Trigger.id.in_(trigger_ids)))} \
            if trigger_ids else {}
        event_ids = {e for _, e, _ in refs if e is not None} | {e for _, e in triggers.values() if e is not None}
        events = _codes(session, ChangeEvent, event_ids)
        proposals = _codes(session, Proposal, {p for _, _, p in refs if p is not None})
        rows = []
        for j, (trigger, event, proposal) in zip(jobs, refs):
            trigger_code, trigger_event = triggers.get(trigger, (None, None))
            rows.append(dict(
                id=j.id, code=j.code, type=j.type, state=j.state, attempts=j.attempts, max_attempts=j.max_attempts,
                last_error=j.last_error, created_at=j.created_at, started_at=j.started_at,
                finished_at=j.finished_at, steps=STEPS.get(j.type, []),
                trigger_code=trigger_code,
                change_code=events.get(event or trigger_event),
                proposal_code=proposals.get(proposal),
            ))
        return rows


@router.get("/jobs/counts", response_model=dict[str, int])
def count_jobs(request: Request) -> dict[str, int]:
    counts = {s.value: 0 for s in JobState}
    query = select(Job.state, func.count()).group_by(Job.state)
    with request.app.state.session_factory() as session:
        if (visible := _visible(request, session)) is not None:
            query = query.where(visible)
        for state, number in session.execute(query):
            counts[state] = number
    return counts
