"""The overview and the unprocessed changes.

The lanes are derived only from stored rows; nothing is stored for this screen. A proposal card carries the
revision, so that an action from the overview can send it. An outdated proposal that was processed
again is done: its document is in progress, failed, or has its new proposal.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import Uuid, and_, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from ariadne_doc_assistant.api.access import Access, access_of
from ariadne_doc_assistant.api.changes import load_process, retryable_change, title
from ariadne_doc_assistant.api.process import Step, analysing
from ariadne_doc_assistant.api.proposals import changes_of, edited_count, last_versions
from ariadne_doc_assistant.storage.enums import (
    ChangeOutcome,
    DocumentOutcome,
    JobState,
    ProposalState,
    ReasonKind,
    TriggerResult,
)
from ariadne_doc_assistant.storage.models import (
    ChangeEvent,
    DocumentResult,
    Job,
    Proposal,
    SourceRepository,
    Trigger,
)
from ariadne_doc_assistant.workflow.retry import resolvable
from ariadne_doc_assistant.workflow.review import processed_again

router = APIRouter(prefix="/api")

DONE_DAYS = 7
LANES = ("received", "analysing", "to_review", "being_written", "needs_action", "done")

_TO_REVIEW = {ProposalState.READY_FOR_REVIEW, ProposalState.NEEDS_CONTEXT}
_BEING_WRITTEN = {ProposalState.APPLYING, ProposalState.WAITING_FOR_DEPLOYMENT}
_DONE = {ProposalState.ACCEPTED, ProposalState.REJECTED, ProposalState.NOT_NEEDED, ProposalState.SUPERSEDED}
_NOTHING_TO_DO = {ChangeOutcome.NO_KEY_CHANGE.value, ChangeOutcome.NO_DOCUMENTATION_CHANGE_NEEDED.value}
_RESOLVED_BY = (TriggerResult.PROCESSED, TriggerResult.ALREADY_PROCESSED, TriggerResult.STARTING_VERSION_RECORDED)


class Card(BaseModel):
    kind: Literal["trigger", "change", "document", "proposal"]
    id: uuid.UUID
    code: str | None = None
    time: datetime
    repository: str | None = None
    target: str | None = None
    document_path: str | None = None
    title: str | None = None
    state: str | None = None
    team: str | None = None
    change_code: str | None = None
    section_count: int | None = None
    activity: Step | None = None
    reason: str | None = None
    reason_kind: Literal["failed", "by_hand"] | None = None
    revision: int | None = None
    retryable: bool = False
    may_act: bool = False


class Lane(BaseModel):
    name: str
    cards: list[Card]


class Overview(BaseModel):
    lanes: list[Lane]


@router.get("/overview", response_model=Overview)
def overview(request: Request, team: str | None = None, repository: str | None = None) -> dict:
    with request.app.state.session_factory() as session:
        lanes = build(session, team=team, repository=repository, access=access_of(request, session))
    return {"lanes": [{"name": name, "cards": lanes[name]} for name in LANES]}


@router.get("/repositories", response_model=list[str])
def repositories(request: Request) -> list[str]:
    """The configured sources, for the filters of the screens."""
    return sorted(s.name for s in request.app.state.config.sources)


@router.get("/unprocessed", response_model=list[Card])
def unprocessed(request: Request, repository: str | None = None) -> list[Card]:
    with request.app.state.session_factory() as session:
        lanes = build(session, team=None, repository=repository, access=access_of(request, session))
    return [c for c in lanes["needs_action"] if c.kind != "proposal"]


def build(session: Session, *, team: str | None, repository: str | None, now: datetime | None = None,
          access: Access | None = None) -> dict[str, list[Card]]:
    since = (now or datetime.now(UTC)) - timedelta(days=DONE_DAYS)
    lanes: dict[str, list[Card]] = {name: [] for name in LANES}
    _triggers(session, lanes, repository)
    _changes(session, lanes, repository, since, access)
    _proposals(session, lanes, team, repository, since, access)
    for cards in lanes.values():
        cards.sort(key=lambda c: (c.time, c.id), reverse=True)
    return lanes


def _triggers(session: Session, lanes: dict[str, list[Card]], repository: str | None) -> None:
    later = aliased(Trigger)
    resolved = exists().where(later.source_repository_id == Trigger.source_repository_id, later.id > Trigger.id,
                              later.result.in_([r.value for r in _RESOLVED_BY]))
    query = (select(Trigger, SourceRepository.name).join(SourceRepository)
             .where(or_(Trigger.result == TriggerResult.WAITING.value,
                        and_(Trigger.result == TriggerResult.FAILED.value, ~resolved))))
    if repository:
        query = query.where(SourceRepository.name == repository)
    for trigger, name in session.execute(query):
        card = Card(kind="trigger", id=trigger.id, code=trigger.code, time=trigger.received_at, repository=name, state=trigger.result)
        if trigger.result == TriggerResult.WAITING.value:
            lanes["received"].append(card)
        else:
            lanes["needs_action"].append(card.model_copy(update={"reason": trigger.reason, "reason_kind": "failed",
                                                                 "retryable": True}))


def _changes(session: Session, lanes: dict[str, list[Card]], repository: str | None, since: datetime,
             access: Access | None) -> None:
    active = select(Job.payload["change_event_id"].astext.cast(Uuid)).where(
        Job.state.in_([JobState.WAITING.value, JobState.TAKEN.value]), Job.payload.has_key("change_event_id"))
    open_documents = select(DocumentResult.change_event_id).where(
        or_(DocumentResult.outcome.is_(None), DocumentResult.outcome == DocumentOutcome.UNPROCESSED.value))
    query = (select(ChangeEvent, SourceRepository.name, resolvable()).join(SourceRepository)
             .where(or_(ChangeEvent.outcome.is_(None),
                        ChangeEvent.outcome.in_([ChangeOutcome.UNPROCESSED.value, ChangeOutcome.DOCUMENTATION_GAP.value]),
                        ChangeEvent.created_at >= since,
                        ChangeEvent.id.in_(active),
                        ChangeEvent.id.in_(open_documents))))
    if repository:
        query = query.where(SourceRepository.name == repository)
    for event, name, has_changes in session.execute(query).all():
        process, _, results, *_ = load_process(session, event, access)
        card = Card(kind="change", id=event.id, code=event.code, time=event.created_at, repository=name,
                    title=title(event.description_masked), state=event.outcome)
        step = analysing(process)
        resolve = process.trunk[3]
        if step is not None:
            lanes["analysing"].append(card.model_copy(update={"activity": step}))
        elif resolve.status in ("failed", "by_hand"):
            lanes["needs_action"].append(card.model_copy(update={
                "reason": resolve.reason, "reason_kind": resolve.status,
                "retryable": retryable_change(event, process, has_changes)}))
        elif event.outcome in _NOTHING_TO_DO and event.created_at >= since:
            lanes["done"].append(card)

        rows = {(r.target, r.document_path): r for r in results}
        for branch in process.branches:
            row = rows.get((branch.target, branch.document_path))
            if row is None or not any(s.status in ("failed", "by_hand") for s in branch.steps[:4]):
                continue
            lanes["needs_action"].append(Card(
                kind="document", id=row.id, time=event.created_at, repository=name, target=row.target,
                document_path=row.document_path, change_code=event.code, state=row.outcome, reason=row.reason,
                reason_kind=ReasonKind.BY_HAND.value if row.reason_kind == ReasonKind.BY_HAND.value else "failed",
                retryable=row.outcome == DocumentOutcome.UNPROCESSED.value))


def _proposals(session: Session, lanes: dict[str, list[Card]], team: str | None, repository: str | None,
               since: datetime, access: Access | None) -> None:
    open_states = [s.value for s in _TO_REVIEW | _BEING_WRITTEN | {ProposalState.APPLY_FAILED, ProposalState.OUTDATED}]
    query = select(Proposal).where(or_(Proposal.state.in_(open_states),
                                       and_(Proposal.state.in_([s.value for s in _DONE]), Proposal.updated_at >= since)))
    if access is not None and (visible := access.condition()) is not None:
        query = query.where(visible)
    if team:
        query = query.where(Proposal.owner_team == team)
    proposals = list(session.scalars(query))
    ids = [p.id for p in proposals]
    changes, versions = changes_of(session, ids), last_versions(session, ids)
    for proposal in proposals:
        events = changes.get(proposal.id, [])
        if repository and all(name != repository for _, name in events):
            continue
        newest = events[-1] if events else None
        card = Card(kind="proposal", id=proposal.id, code=proposal.code, time=proposal.updated_at, target=proposal.target,
                    document_path=proposal.document_path, state=proposal.state, team=proposal.owner_team,
                    repository=newest[1] if newest else None, change_code=newest[0].code if newest else None,
                    section_count=edited_count(session, versions.get(proposal.id)), revision=proposal.revision,
                    may_act=access is None or access.reviews(proposal.owner_team))
        state = ProposalState(proposal.state)
        if state in _TO_REVIEW:
            lanes["to_review"].append(card)
        elif state in _BEING_WRITTEN:
            lanes["being_written"].append(card)
        elif state in _DONE or (state == ProposalState.OUTDATED and processed_again(session, proposal)):
            if proposal.updated_at >= since:
                lanes["done"].append(card)
        else:
            kind = "by_hand" if state == ProposalState.OUTDATED else "failed"
            lanes["needs_action"].append(card.model_copy(update={
                "reason": proposal.failure_reason, "reason_kind": kind,
                "retryable": state == ProposalState.APPLY_FAILED and not proposal.replay}))
