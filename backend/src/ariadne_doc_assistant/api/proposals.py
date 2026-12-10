"""Reading proposals and the actions of the reviewer.

Values are returned only masked, as stored.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.api.access import Access, access_of
from ariadne_doc_assistant.api.auth import signed_in
from ariadne_doc_assistant.api.changes import (
    JobAccepted,
    JobOut,
    ModelRequestOut,
    job_out,
    load_process,
    model_request_out,
)
from ariadne_doc_assistant.api.errors import ApiError, invalid_request
from ariadne_doc_assistant.api.process import Process
from ariadne_doc_assistant.configuration import AriadneConfig
from ariadne_doc_assistant.keypaths import format_path
from ariadne_doc_assistant.links import commit_link, file_link
from ariadne_doc_assistant.storage.enums import ProposalState, ReasonKind
from ariadne_doc_assistant.workflow import review
from ariadne_doc_assistant.storage.models import (
    AppUser,
    ChangeEvent,
    CheckWarning,
    Decision,
    DocumentationTarget,
    Hint,
    KeyChange,
    Marking,
    ModelRequest,
    Proposal,
    ProposalChange,
    ProposalVersion,
    Question,
    Revision,
    SectionEdit,
    SectionIndex,
    SourceRepository,
    ValueSource,
)

router = APIRouter(prefix="/api")


class ChangeRef(BaseModel):
    id: uuid.UUID
    code: str
    repository: str


class ProposalSummary(BaseModel):
    id: uuid.UUID
    code: str
    target: str
    document_path: str
    owner_team: str | None
    state: str
    failure_reason: str | None
    replay: bool
    edited_section_count: int
    changes: list[ChangeRef]
    created_at: datetime
    updated_at: datetime


class VersionOut(BaseModel):
    number: int
    reason: str
    reason_comment: str | None
    created_at: datetime


class KeyChangeRef(BaseModel):
    id: uuid.UUID
    change_code: str | None
    file: str
    key: str
    type: str
    old_value: str | None
    new_value: str | None


class MarkingOut(BaseModel):
    kind: str
    text: str
    justification: str


class ValueSourceOut(BaseModel):
    value: str
    input: str


class WarningOut(BaseModel):
    check: int
    detail: str


class SectionOut(BaseModel):
    section_id: str
    heading: str | None
    new_heading: str | None
    link_sources: list[str]
    old_text: str | None
    proposed_text: str | None
    final_text: str | None
    no_edit_needed: bool
    no_edit_reason: str | None
    excluded_reason: str | None
    key_changes: list[KeyChangeRef]
    problems: list[str]
    markings: list[MarkingOut]
    value_sources: list[ValueSourceOut]
    warnings: list[WarningOut]


class HintOut(BaseModel):
    id: uuid.UUID
    section_id: str
    reason: str
    outcome: str
    other_proposal: str | None


class QuestionOut(BaseModel):
    id: uuid.UUID
    text: str
    answer: str | None


class ChangeOut(BaseModel):
    id: uuid.UUID
    code: str
    repository: str
    version_before: str
    version_after: str
    commit_link: str | None
    description: str | None


class WrittenOut(BaseModel):
    commit: str
    commit_link: str | None
    written_at: datetime


class DecisionOut(BaseModel):
    action: str
    reason: str | None
    comment: str | None
    place: str | None
    decided_at: datetime
    decided_by: str | None
    automatic: bool


class ProposalDetail(ProposalSummary):
    changes: list[ChangeOut]  # type: ignore[assignment]
    revision: int
    may_act: bool
    failure_kind: Literal["failed", "by_hand"] | None
    requested_comment: str | None
    reprocessed: bool
    document_link: str | None
    version: VersionOut | None
    versions: list[VersionOut]
    sections: list[SectionOut]
    hints: list[HintOut]
    questions: list[QuestionOut]
    superseded_by: str | None
    supersedes: list[str]
    written: WrittenOut | None
    process: Process | None
    jobs: list[JobOut]
    model_requests: list[ModelRequestOut]
    decisions: list[DecisionOut]


def _decider(request: Request) -> uuid.UUID | None:
    user = signed_in(request)
    return user.user_id if user else None


def changes_of(session: Session, proposal_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[tuple[ChangeEvent, str]]]:
    rows = session.execute(
        select(ProposalChange.proposal_id, ChangeEvent, SourceRepository.name)
        .join(ChangeEvent, ChangeEvent.id == ProposalChange.change_event_id)
        .join(SourceRepository, SourceRepository.id == ChangeEvent.source_repository_id)
        .where(ProposalChange.proposal_id.in_(proposal_ids))
        .order_by(ChangeEvent.id)
    )
    found: dict[uuid.UUID, list[tuple[ChangeEvent, str]]] = {}
    for proposal_id, event, name in rows:
        found.setdefault(proposal_id, []).append((event, name))
    return found


def last_versions(session: Session, proposal_ids: list[uuid.UUID]) -> dict[uuid.UUID, ProposalVersion]:
    newest = (select(ProposalVersion.proposal_id, func.max(ProposalVersion.number).label("number"))
              .where(ProposalVersion.proposal_id.in_(proposal_ids)).group_by(ProposalVersion.proposal_id).subquery())
    rows = session.scalars(select(ProposalVersion).join(
        newest, (newest.c.proposal_id == ProposalVersion.proposal_id) & (newest.c.number == ProposalVersion.number)))
    return {v.proposal_id: v for v in rows}


def edited_count(session: Session, version: ProposalVersion | None) -> int:
    if version is None:
        return 0
    return session.scalar(
        select(func.count()).select_from(SectionEdit).where(
            SectionEdit.version_id == version.id, SectionEdit.no_edit_needed.is_(False),
            SectionEdit.excluded_reason.is_(None))
    ) or 0


def _summary(session: Session, proposal: Proposal, changes: list[tuple[ChangeEvent, str]],
             version: ProposalVersion | None) -> dict:
    return dict(
        id=proposal.id, code=proposal.code, target=proposal.target, document_path=proposal.document_path,
        owner_team=proposal.owner_team, state=proposal.state, failure_reason=proposal.failure_reason,
        replay=proposal.replay, edited_section_count=edited_count(session, version),
        changes=[dict(id=e.id, code=e.code, repository=name) for e, name in changes],
        created_at=proposal.created_at, updated_at=proposal.updated_at,
    )


@router.get("/teams", response_model=list[str])
def list_teams(request: Request) -> list[str]:
    config: AriadneConfig = request.app.state.config
    with request.app.state.session_factory() as session:
        if (seen := access_of(request, session).seen) is not None:
            return sorted(seen)
        owners = set(session.scalars(select(Proposal.owner_team).where(Proposal.owner_team.is_not(None)).distinct()))
    return sorted(owners | {config.default_team})


@router.get("/documents", response_model=list[str])
def list_documents(request: Request) -> list[str]:
    """The documents a reviewer can name for the wrong place, as `target:path`."""
    config: AriadneConfig = request.app.state.config
    targets = [t.name for t in config.documentation_targets]
    with request.app.state.session_factory() as session:
        rows = session.execute(
            select(DocumentationTarget.name, SectionIndex.path).distinct()
            .join(SectionIndex, SectionIndex.target_id == DocumentationTarget.id)
            .where(DocumentationTarget.name.in_(targets))
            .order_by(DocumentationTarget.name, SectionIndex.path)
        )
        return [f"{target}:{path}" for target, path in rows]


@router.get("/proposals", response_model=list[ProposalSummary])
def list_proposals(request: Request, team: str | None = None, state: list[str] | None = Query(default=None)) -> list[dict]:
    query = select(Proposal)
    if team:
        query = query.where(Proposal.owner_team == team)
    if state:
        unknown = [s for s in state if s not in {p.value for p in ProposalState}]
        if unknown:
            raise invalid_request(f"unknown state {unknown[0]!r}")
        query = query.where(Proposal.state.in_(state))
    query = query.order_by(Proposal.updated_at.desc(), Proposal.id.desc())
    with request.app.state.session_factory() as session:
        if (visible := access_of(request, session).condition()) is not None:
            query = query.where(visible)
        proposals = list(session.scalars(query))
        ids = [p.id for p in proposals]
        changes, versions = changes_of(session, ids), last_versions(session, ids)
        return [_summary(session, p, changes.get(p.id, []), versions.get(p.id)) for p in proposals]


@router.get("/proposals/counts", response_model=dict[str, int])
def count_proposals(request: Request, team: str | None = None) -> dict[str, int]:
    """The number of proposals in every state, for one team or all."""
    query = select(Proposal.state, func.count()).group_by(Proposal.state)
    if team:
        query = query.where(Proposal.owner_team == team)
    counts = {s.value: 0 for s in ProposalState}
    with request.app.state.session_factory() as session:
        if (visible := access_of(request, session).condition()) is not None:
            query = query.where(visible)
        for state, number in session.execute(query):
            counts[state] = number
    return counts


@router.get("/proposals/{code}", response_model=ProposalDetail)
def proposal_detail(code: str, request: Request) -> dict:
    return _detail(request, code, None)


@router.get("/proposals/{code}/versions/{number}", response_model=ProposalDetail)
def proposal_version(code: str, number: int, request: Request) -> dict:
    return _detail(request, code, number)


def _with_code(session: Session, access: Access, code: str) -> Proposal:
    """The proposal of the code; a proposal the person may not see is not found, so that its existence is not
    revealed."""
    proposal = session.scalar(select(Proposal).where(Proposal.code == code))
    if proposal is None or not access.sees(proposal.owner_team):
        raise ApiError(404, "not_found", f"proposal {code} does not exist")
    return proposal


def _to_act_on(request: Request, session: Session, code: str) -> uuid.UUID:
    access = access_of(request, session)
    proposal = _with_code(session, access, code)
    if not access.reviews(proposal.owner_team):
        raise ApiError(403, "forbidden", f"you may only view proposal {code}")
    return proposal.id


def _detail(request: Request, code: str, number: int | None) -> dict:
    config: AriadneConfig = request.app.state.config
    with request.app.state.session_factory() as session:
        access = access_of(request, session)
        proposal = _with_code(session, access, code)
        versions = list(session.scalars(
            select(ProposalVersion).where(ProposalVersion.proposal_id == proposal.id).order_by(ProposalVersion.number)))
        if number is None:
            version = versions[-1] if versions else None
        else:
            version = next((v for v in versions if v.number == number), None)
            if version is None:
                raise ApiError(404, "not_found", f"proposal {code} has no version {number}")
        changes = changes_of(session, [proposal.id]).get(proposal.id, [])
        sections = _sections(session, version)
        return dict(
            _summary(session, proposal, changes, versions[-1] if versions else None),
            revision=proposal.revision,
            may_act=access.reviews(proposal.owner_team),
            failure_kind=_failure_kind(session, proposal),
            requested_comment=review.requested_comment(session, proposal),
            reprocessed=proposal.state == ProposalState.OUTDATED.value and review.processed_again(session, proposal),
            document_link=_document_link(session, config, proposal) if version is not None else None,
            version=_version(version) if version is not None else None,
            versions=[_version(v) for v in versions],
            sections=sections,
            hints=[dict(id=h.id, section_id=h.section_id, reason=h.reason, outcome=h.outcome,
                        other_proposal=session.scalar(select(Proposal.code).where(Proposal.id == h.other_proposal_id))
                        if h.other_proposal_id else None)
                   for h in _rows(session, Hint, Hint.version_id, version)],
            questions=[dict(id=q.id, text=q.text, answer=q.answer)
                       for q in _rows(session, Question, Question.version_id, version)],
            changes=[_change(config, e, name) for e, name in changes],
            superseded_by=session.scalar(select(Proposal.code).where(Proposal.id == proposal.superseded_by_id))
            if proposal.superseded_by_id else None,
            supersedes=list(session.scalars(
                select(Proposal.code).where(Proposal.superseded_by_id == proposal.id).order_by(Proposal.id))),
            written=_written(session, config, proposal),
            decisions=[dict(action=d.action, reason=d.reason, comment=d.comment, place=d.place, decided_at=d.decided_at,
                            decided_by=name, automatic=d.automatic)
                       for d, name in session.execute(
                           select(Decision, AppUser.display_name).outerjoin(AppUser, AppUser.id == Decision.decided_by)
                           .where(Decision.proposal_id == proposal.id).order_by(Decision.id))],
            **_line(session, proposal, changes, access),
        )


def _line(session: Session, proposal: Proposal, changes: list[tuple[ChangeEvent, str]], access: Access) -> dict:
    """The line of the newest change event of the proposal, and the jobs of its own row."""
    if not changes:
        return dict(process=None, jobs=[], model_requests=[])
    process, jobs, *_ = load_process(session, changes[-1][0], access)
    own = {i for b in process.branches if b.proposal_id == proposal.id for s in b.steps for i in s.job_ids}
    requests = session.scalars(select(ModelRequest).where(ModelRequest.job_id.in_(own)).order_by(ModelRequest.id))
    return dict(process=process, jobs=[job_out(j) for j in jobs if j.id in own],
                model_requests=[model_request_out(m) for m in requests])


def _written(session: Session, config: AriadneConfig, proposal: Proposal) -> dict | None:
    revision = session.scalar(select(Revision).where(Revision.proposal_id == proposal.id))
    if revision is None:
        return None
    target = config.target(proposal.target)
    return dict(commit=revision.commit, written_at=revision.written_at,
                commit_link=commit_link(target.commit_url if target else None, revision.commit))


class SectionTextIn(BaseModel):
    revision: int
    final_text: str | None


class RevisionIn(BaseModel):
    revision: int


class AnswerIn(BaseModel):
    question_id: uuid.UUID
    text: str


class AnswersIn(BaseModel):
    revision: int
    answers: list[AnswerIn]


class NewVersionIn(BaseModel):
    revision: int
    comment: str


class RejectIn(BaseModel):
    revision: int
    reason: str
    comment: str | None = None
    place: str | None = None


@router.put("/proposals/{code}/sections/{section_id:path}", response_model=ProposalDetail)
def edit_section(code: str, section_id: str, body: SectionTextIn, request: Request) -> dict:
    with request.app.state.session_factory.begin() as session:
        review.edit_section(session, _to_act_on(request, session, code), section_id, body.revision, body.final_text)
    return _detail(request, code, None)


@router.post("/proposals/{code}/accept", status_code=202, response_model=JobAccepted)
def accept_proposal(code: str, body: RevisionIn, request: Request) -> JobAccepted:
    with request.app.state.session_factory.begin() as session:
        job = review.accept(session, request.app.state.config, _to_act_on(request, session, code), body.revision,
                           decided_by=_decider(request))
        return JobAccepted(job_id=job.id, job_code=job.code)


@router.post("/proposals/{code}/answers", status_code=202, response_model=JobAccepted)
def answer_proposal(code: str, body: AnswersIn, request: Request) -> JobAccepted:
    with request.app.state.session_factory.begin() as session:
        job = review.answer(session, request.app.state.config, _to_act_on(request, session, code), body.revision,
                            [(a.question_id, a.text) for a in body.answers])
        return JobAccepted(job_id=job.id, job_code=job.code)


@router.post("/proposals/{code}/new-version", status_code=202, response_model=JobAccepted)
def request_new_version(code: str, body: NewVersionIn, request: Request) -> JobAccepted:
    with request.app.state.session_factory.begin() as session:
        job = review.new_version(session, request.app.state.config, _to_act_on(request, session, code), body.revision,
                                 body.comment)
        return JobAccepted(job_id=job.id, job_code=job.code)


@router.post("/proposals/{code}/reject", response_model=ProposalDetail)
def reject_proposal(code: str, body: RejectIn, request: Request) -> dict:
    with request.app.state.session_factory.begin() as session:
        review.reject(session, request.app.state.config, _to_act_on(request, session, code), body.revision, body.reason,
                      body.comment, body.place, decided_by=_decider(request))
    return _detail(request, code, None)


@router.post("/proposals/{code}/reprocess", status_code=202, response_model=JobAccepted)
def reprocess_proposal(code: str, body: RevisionIn, request: Request) -> JobAccepted:
    with request.app.state.session_factory.begin() as session:
        job = review.reprocess(session, request.app.state.config, _to_act_on(request, session, code), body.revision)
        return JobAccepted(job_id=job.id, job_code=job.code)


@router.post("/proposals/{code}/retry", status_code=202, response_model=JobAccepted)
def retry_proposal(code: str, body: RevisionIn, request: Request) -> JobAccepted:
    with request.app.state.session_factory.begin() as session:
        job = review.retry_failed(session, request.app.state.config, _to_act_on(request, session, code), body.revision)
        return JobAccepted(job_id=job.id, job_code=job.code)


@router.post("/proposals/{code}/cancel", response_model=ProposalDetail)
def cancel_proposal(code: str, body: RevisionIn, request: Request) -> dict:
    with request.app.state.session_factory.begin() as session:
        review.cancel(session, _to_act_on(request, session, code), body.revision, decided_by=_decider(request))
    return _detail(request, code, None)


def _failure_kind(session: Session, proposal: Proposal) -> str | None:
    """Whether another attempt can help, as in the overview."""
    if proposal.state == ProposalState.APPLY_FAILED.value:
        return ReasonKind.FAILED.value
    if proposal.state == ProposalState.OUTDATED.value:
        return ReasonKind.BY_HAND.value
    document = review.failed_document(session, proposal) if proposal.state == ProposalState.DRAFT.value else None
    if document is None:
        return None
    return ReasonKind.BY_HAND.value if document.reason_kind == ReasonKind.BY_HAND.value else ReasonKind.FAILED.value


def _version(v: ProposalVersion) -> dict:
    return dict(number=v.number, reason=v.reason, reason_comment=v.reason_comment, created_at=v.created_at)


def _rows(session: Session, model, column, version: ProposalVersion | None) -> list:
    if version is None:
        return []
    return list(session.scalars(select(model).where(column == version.id).order_by(model.id)))


def _change(config: AriadneConfig, event: ChangeEvent, repository: str) -> dict:
    source = config.source(repository)
    return dict(id=event.id, code=event.code, repository=repository, version_before=event.version_before,
                version_after=event.version_after, description=event.description_masked,
                commit_link=commit_link(source.commit_url if source else None, event.version_after))


def _document_link(session: Session, config: AriadneConfig, proposal: Proposal) -> str | None:
    version = session.scalar(
        select(func.max(SectionIndex.file_version))
        .join(DocumentationTarget, DocumentationTarget.id == SectionIndex.target_id)
        .where(DocumentationTarget.name == proposal.target, SectionIndex.path == proposal.document_path)
    )
    target = config.target(proposal.target)
    return file_link(target.file_url if target else None, version, proposal.document_path)


def _sections(session: Session, version: ProposalVersion | None) -> list[dict]:
    edits = _rows(session, SectionEdit, SectionEdit.version_id, version)
    ids = [e.id for e in edits]
    key_ids = sorted({k for e in edits for k in e.key_change_ids})
    keys = {k.id: k for k in session.scalars(select(KeyChange).where(KeyChange.id.in_(key_ids)))} if key_ids else {}
    events = dict(session.execute(select(ChangeEvent.id, ChangeEvent.code).where(
        ChangeEvent.id.in_({k.change_event_id for k in keys.values()}))).tuples().all()) if keys else {}

    def of(model) -> dict[uuid.UUID, list]:
        grouped: dict[uuid.UUID, list] = {}
        if ids:
            for row in session.scalars(select(model).where(model.section_edit_id.in_(ids)).order_by(model.id)):
                grouped.setdefault(row.section_edit_id, []).append(row)
        return grouped

    markings, sources, warnings = of(Marking), of(ValueSource), of(CheckWarning)
    return [
        dict(
            section_id=e.section_id, heading=e.heading, new_heading=e.new_heading, link_sources=list(e.link_sources),
            old_text=e.old_text, proposed_text=e.proposed_text, final_text=e.final_text,
            no_edit_needed=e.no_edit_needed, no_edit_reason=e.no_edit_reason, excluded_reason=e.excluded_reason,
            key_changes=[
                dict(id=k.id, change_code=events.get(k.change_event_id), file=k.file, key=format_path(k.key_path),
                     type=k.type,
                     old_value=k.old_value_masked, new_value=k.new_value_masked)
                for k in (keys[i] for i in e.key_change_ids if i in keys)
            ],
            problems=list(e.problems),
            markings=[dict(kind=m.kind, text=m.text, justification=m.justification) for m in markings.get(e.id, [])],
            value_sources=[dict(value=v.value, input=v.input) for v in sources.get(e.id, [])],
            warnings=[dict(check=w.check, detail=w.detail) for w in warnings.get(e.id, [])],
        )
        for e in edits
    ]
