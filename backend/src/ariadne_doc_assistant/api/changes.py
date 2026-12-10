"""Change history, triggers, and retries of change events and documents.

Values are returned only masked, as stored.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, NamedTuple

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.api.access import Access, access_of
from ariadne_doc_assistant.api.errors import ApiError, invalid_request
from ariadne_doc_assistant.api.process import Process, Status, derive_process, overall
from ariadne_doc_assistant.catalog import CATALOG_FILE
from ariadne_doc_assistant.configuration import AriadneConfig, SourceConfig
from ariadne_doc_assistant.keypaths import format_path
from ariadne_doc_assistant.links import commit_link, compare_link, file_link
from ariadne_doc_assistant.storage.enums import ChangeOutcome, TriggerResult
from ariadne_doc_assistant.storage.models import (
    Candidate,
    ChangeEvent,
    DocumentationTarget,
    DocumentResult,
    FileChange,
    Job,
    KeyChange,
    ModelRequest,
    Proposal,
    SectionIndex,
    SourceRepository,
    Trigger,
)
from ariadne_doc_assistant.workflow import retry

router = APIRouter(prefix="/api")


IN_PROGRESS = "in_progress"


class DocumentMark(BaseModel):
    target: str
    document_path: str
    status: Status


class ChangeSummary(BaseModel):
    id: uuid.UUID
    code: str
    repository: str
    version_before: str
    version_after: str
    created_at: datetime
    title: str | None
    outcome: str | None
    outcome_reason: str | None
    reason_kind: str | None
    diverged: bool
    replay: bool
    key_change_count: int
    proposal_count: int
    documents: list[DocumentMark]


class KeyChangeOut(BaseModel):
    file: str
    key: str
    key_path: list
    type: str
    old_value: str | None
    new_value: str | None
    comment: str | None
    masked: bool
    file_link: str | None


class FileChangeOut(BaseModel):
    file: str
    diff: str
    blocks: list[dict[str, Any]]
    snippets: list[dict[str, Any]]
    file_link: str | None


class TriggerOut(BaseModel):
    id: uuid.UUID
    code: str
    repository: str
    version: str
    received_at: datetime
    result: str
    reason: str | None
    change_code: str | None
    commit_link: str | None


class CandidateOut(BaseModel):
    target: str
    document_path: str
    section_id: str
    heading: str | None
    found_by: list[str]
    rank: float | None
    selected: bool | None
    reason: str | None
    document_link: str | None
    catalog_link: str | None


class DocumentResultOut(BaseModel):
    id: uuid.UUID
    target: str
    document_path: str
    outcome: str | None
    reason: str | None
    proposal_code: str | None


class ProposalOut(BaseModel):
    id: uuid.UUID
    code: str
    target: str
    document_path: str
    state: str
    owner_team: str | None
    revision: int
    failure_reason: str | None
    superseded_by: str | None


class JobOut(BaseModel):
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


class ModelRequestOut(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID | None
    purpose: str
    model: str
    settings: dict[str, Any]
    parts: list[str]
    answer: str | None
    validation_error: str | None
    input_tokens: int | None
    cached_input_tokens: int | None
    output_tokens: int | None
    created_at: datetime


class JobAccepted(BaseModel):
    job_id: uuid.UUID
    job_code: str


class ChangeDetail(ChangeSummary):
    commit_link: str | None
    before_link: str | None
    compare_link: str | None
    changed_files: list[str]
    changed_file_links: dict[str, str]
    document_links: dict[str, str]
    file_notes: list[dict]
    description: str | None
    key_changes: list[KeyChangeOut]
    file_changes: list[FileChangeOut]
    triggers: list[TriggerOut]
    candidates: list[CandidateOut]
    document_results: list[DocumentResultOut]
    proposals: list[ProposalOut]
    jobs: list[JobOut]
    model_requests: list[ModelRequestOut]
    process: Process
    retryable: bool


def retryable_change(event: ChangeEvent, process: Process, resolvable: bool) -> bool:
    """Whether a retry would be accepted: unprocessed, no job of step 4 waits or runs, key changes or file changes
    stored."""
    return (event.outcome == ChangeOutcome.UNPROCESSED.value and resolvable
            and process.trunk[3].status in ("failed", "by_hand"))


def title(description: str | None) -> str | None:
    """The first line of the masked description of a change."""
    lines = (description or "").strip().splitlines()
    return lines[0] if lines else None


def _summary(event: ChangeEvent, repository: str, key_changes: int, proposals: int,
             process: Process | None = None) -> dict:
    return dict(
        id=event.id,
        code=event.code,
        repository=repository,
        version_before=event.version_before,
        version_after=event.version_after,
        created_at=event.created_at,
        title=title(event.description_masked),
        outcome=event.outcome,
        outcome_reason=event.outcome_reason,
        reason_kind=event.reason_kind,
        diverged=event.diverged,
        replay=event.replay,
        key_change_count=key_changes,
        proposal_count=proposals,
        documents=[dict(target=b.target, document_path=b.document_path, status=overall(b.steps))
                   for b in (process.branches if process is not None else [])],
    )


class Loaded(NamedTuple):
    process: Process
    jobs: list[Job]
    results: list[DocumentResult]
    proposals: list[Proposal]
    hidden_documents: set[tuple[str, str]]
    hidden_job_ids: set[uuid.UUID]


def load_process(session: Session, event: ChangeEvent, access: Access | None = None) -> Loaded:
    """The line of one change event with the rows it is derived from, without the proposals the
    person may not see, their documents, and their jobs."""
    trigger_ids = list(session.scalars(select(Trigger.id).where(Trigger.change_event_id == event.id)))
    results = list(session.scalars(
        select(DocumentResult).where(DocumentResult.change_event_id == event.id).order_by(DocumentResult.id)
    ))
    proposal_ids = [r.proposal_id for r in results if r.proposal_id is not None]
    proposals = list(session.scalars(select(Proposal).where(Proposal.id.in_(proposal_ids)).order_by(Proposal.id)))
    known = {p.id: p for p in proposals}
    superseding = [p.superseded_by_id for p in proposals if p.superseded_by_id and p.superseded_by_id not in known]
    if superseding:
        known |= {p.id: p for p in session.scalars(select(Proposal).where(Proposal.id.in_(superseding)))}
    jobs = _jobs_of(session, event.id, trigger_ids, proposal_ids)

    hidden = {str(p.id) for p in known.values() if access is not None and not access.sees(p.owner_team)}
    hidden_documents = {(r.target, r.document_path) for r in results if str(r.proposal_id) in hidden}
    hidden_job_ids = {j.id for j in jobs if j.payload.get("proposal_id") in hidden
                      or (j.payload.get("target"), j.payload.get("document_path")) in hidden_documents}
    results = [r for r in results if (r.target, r.document_path) not in hidden_documents]
    proposals = [p for p in proposals if str(p.id) not in hidden]
    known = {i: p for i, p in known.items() if str(i) not in hidden}
    jobs = [j for j in jobs if j.id not in hidden_job_ids]
    return Loaded(derive_process(event, jobs, results, known), jobs, results, proposals, hidden_documents,
                  hidden_job_ids)


def job_out(j: Job) -> dict:
    return dict(id=j.id, code=j.code, type=j.type, state=j.state, attempts=j.attempts, max_attempts=j.max_attempts,
                last_error=j.last_error, created_at=j.created_at, started_at=j.started_at, finished_at=j.finished_at)


def model_request_out(m: ModelRequest) -> dict:
    return dict(id=m.id, job_id=m.job_id, purpose=m.purpose, model=m.model, settings=m.settings,
                parts=list(m.request.get("parts", [])), answer=(m.response or {}).get("text"),
                validation_error=m.validation_error, input_tokens=m.input_tokens,
                cached_input_tokens=m.cached_input_tokens, output_tokens=m.output_tokens, created_at=m.created_at)


def _counted():
    key_changes = (select(func.count()).select_from(KeyChange)
                   .where(KeyChange.change_event_id == ChangeEvent.id).scalar_subquery())
    proposals = (select(func.count(func.distinct(DocumentResult.proposal_id)))
                 .where(DocumentResult.change_event_id == ChangeEvent.id).scalar_subquery())
    return select(ChangeEvent, SourceRepository.name, key_changes, proposals).join(SourceRepository)


def _trigger(t: Trigger, repository: str, source: SourceConfig | None, change_code: str | None) -> dict:
    return dict(id=t.id, code=t.code, repository=repository, version=t.version, received_at=t.received_at,
                result=t.result, reason=t.reason, change_code=change_code,
                commit_link=commit_link(source.commit_url if source else None, t.version))


def _file_pattern(config: AriadneConfig, target: str) -> str | None:
    found = config.target(target)
    return found.file_url if found is not None else None


def _indexed_versions(session: Session, event_id: uuid.UUID) -> dict[tuple[str, str], str]:
    """The indexed version of every document of the change that is in the index."""
    documents = (select(Candidate.target, Candidate.document_path).where(Candidate.change_event_id == event_id)
                 .union(select(DocumentResult.target, DocumentResult.document_path)
                        .where(DocumentResult.change_event_id == event_id))
                 .subquery())
    rows = session.execute(
        select(DocumentationTarget.name, SectionIndex.path, func.max(SectionIndex.file_version))
        .join(DocumentationTarget, DocumentationTarget.id == SectionIndex.target_id)
        .join(documents, (documents.c.target == DocumentationTarget.name) & (documents.c.document_path == SectionIndex.path))
        .group_by(DocumentationTarget.name, SectionIndex.path)
    )
    return {(target, path): version for target, path, version in rows}


def _jobs_of(session: Session, event_id: uuid.UUID, trigger_ids: list[uuid.UUID],
             proposal_ids: list[uuid.UUID]) -> list[Job]:
    """Jobs whose payload refers to the change event, one of its triggers, or one of its proposals."""
    refers = [Job.payload["change_event_id"].astext == str(event_id)]
    if trigger_ids:
        refers.append(Job.payload["trigger_id"].astext.in_([str(i) for i in trigger_ids]))
    if proposal_ids:
        refers.append(Job.payload["proposal_id"].astext.in_([str(i) for i in proposal_ids]))
    return list(session.scalars(select(Job).where(or_(*refers)).order_by(Job.id)))


def _candidates(session: Session, event_id: uuid.UUID, config: AriadneConfig, source: SourceConfig | None,
                version_after: str, versions: dict[tuple[str, str], str]) -> list[dict]:
    heading = (select(SectionIndex.heading)
               .join(DocumentationTarget, DocumentationTarget.id == SectionIndex.target_id)
               .where(DocumentationTarget.name == Candidate.target, SectionIndex.path == Candidate.document_path,
                      SectionIndex.section_id == Candidate.section_id)
               .scalar_subquery())
    rows = session.execute(select(Candidate, heading).where(Candidate.change_event_id == event_id)
                           .order_by(Candidate.id))
    catalog = file_link(source.file_url if source else None, version_after, CATALOG_FILE)
    return [dict(target=c.target, document_path=c.document_path, section_id=c.section_id, heading=h,
                 found_by=list(c.found_by), rank=c.rank, selected=c.selected, reason=c.reason,
                 document_link=file_link(_file_pattern(config, c.target), versions.get((c.target, c.document_path)),
                                         c.document_path),
                 catalog_link=catalog if "catalog" in c.found_by else None)
            for c, h in rows]


@router.get("/changes", response_model=list[ChangeSummary])
def list_changes(request: Request, repository: str | None = None, outcome: str | None = None) -> list[dict]:
    query = _counted()
    if repository:
        query = query.where(SourceRepository.name == repository)
    if outcome == IN_PROGRESS:
        query = query.where(ChangeEvent.outcome.is_(None))
    elif outcome:
        if outcome not in {o.value for o in ChangeOutcome}:
            raise invalid_request(f"unknown outcome {outcome!r}")
        query = query.where(ChangeEvent.outcome == outcome)
    query = query.order_by(ChangeEvent.created_at.desc(), ChangeEvent.id.desc())
    with request.app.state.session_factory() as session:
        access = access_of(request, session)
        return [_summary(*row, process=load_process(session, row[0], access).process)
                for row in session.execute(query)]


@router.get("/changes/counts", response_model=dict[str, int])
def count_changes(request: Request, repository: str | None = None) -> dict[str, int]:
    """The number of changes of every outcome and of those in progress."""
    query = select(ChangeEvent.outcome, func.count()).join(SourceRepository).group_by(ChangeEvent.outcome)
    if repository:
        query = query.where(SourceRepository.name == repository)
    counts = {o.value: 0 for o in ChangeOutcome} | {IN_PROGRESS: 0}
    with request.app.state.session_factory() as session:
        for outcome, number in session.execute(query):
            counts[outcome or IN_PROGRESS] = number
    return counts


@router.get("/changes/{code}", response_model=ChangeDetail)
def change_detail(code: str, request: Request) -> dict:
    with request.app.state.session_factory() as session:
        row = session.execute(_counted().where(ChangeEvent.code == code)).first()
        if row is None:
            raise ApiError(404, "not_found", f"change {code} does not exist")
        event, name = row[0], row[1]
        key_changes = session.scalars(
            select(KeyChange).where(KeyChange.change_event_id == event.id).order_by(KeyChange.position)
        )
        triggers = list(session.scalars(select(Trigger).where(Trigger.change_event_id == event.id).order_by(Trigger.id)))
        process, jobs, results, proposals, hidden_documents, hidden_job_ids = load_process(
            session, event, access_of(request, session))
        requests = [m for m in session.scalars(
            select(ModelRequest).where(ModelRequest.change_event_id == event.id).order_by(ModelRequest.id)
        ) if m.job_id not in hidden_job_ids]
        config: AriadneConfig = request.app.state.config
        source = config.source(name)
        commits = source.commit_url if source else None
        files = source.file_url if source else None
        after = event.version_after
        versions = {doc: version for doc, version in _indexed_versions(session, event.id).items()
                    if doc not in hidden_documents}
        changed_file_links = {path: file_link(files, after, path) for path in event.changed_files}
        codes = {p.id: p.code for p in proposals}
        superseding = dict(session.execute(select(Proposal.id, Proposal.code).where(
            Proposal.id.in_([p.superseded_by_id for p in proposals if p.superseded_by_id]))).tuples().all())
        return dict(
            _summary(*row, process=process),
            retryable=retryable_change(
                event, process, session.scalar(select(retry.resolvable()).where(ChangeEvent.id == event.id))),
            commit_link=commit_link(commits, after),
            before_link=commit_link(commits, event.version_before),
            compare_link=compare_link(source.compare_url if source else None, event.version_before, after),
            changed_files=list(event.changed_files),
            changed_file_links={path: link for path, link in changed_file_links.items() if link},
            document_links={
                f"{target}:{path}": link
                for (target, path), version in versions.items()
                if (link := file_link(_file_pattern(config, target), version, path))
            },
            file_notes=list(event.file_notes),
            description=event.description_masked,
            key_changes=[
                dict(
                    file=k.file,
                    key=format_path(k.key_path),
                    key_path=k.key_path,
                    type=k.type,
                    old_value=k.old_value_masked,
                    new_value=k.new_value_masked,
                    comment=k.comment_masked,
                    masked=k.masked,
                    file_link=file_link(files, after, k.file),
                )
                for k in key_changes
            ],
            file_changes=[
                dict(file=f.file, diff=f.diff_masked, blocks=list(f.blocks_masked), snippets=list(f.snippets_masked),
                     file_link=file_link(files, after, f.file))
                for f in session.scalars(
                    select(FileChange).where(FileChange.change_event_id == event.id).order_by(FileChange.position))
            ],
            triggers=[_trigger(t, name, source, event.code) for t in triggers],
            candidates=[c for c in _candidates(session, event.id, config, source, after, versions)
                        if (c["target"], c["document_path"]) not in hidden_documents],
            document_results=[
                dict(id=r.id, target=r.target, document_path=r.document_path, outcome=r.outcome, reason=r.reason,
                     proposal_code=codes.get(r.proposal_id))
                for r in results
            ],
            proposals=[
                dict(id=p.id, code=p.code, target=p.target, document_path=p.document_path, state=p.state,
                     owner_team=p.owner_team, revision=p.revision, failure_reason=p.failure_reason,
                     superseded_by=superseding.get(p.superseded_by_id))
                for p in proposals
            ],
            jobs=[job_out(j) for j in jobs],
            model_requests=[model_request_out(m) for m in requests],
            process=process,
        )


@router.post("/changes/{code}/retry", status_code=202, response_model=JobAccepted)
def retry_change(code: str, request: Request) -> JobAccepted:
    with request.app.state.session_factory.begin() as session:
        job = retry.retry_change(session, request.app.state.config, code)
        return JobAccepted(job_id=job.id, job_code=job.code)


@router.post("/document-results/{result_id}/retry", status_code=202, response_model=JobAccepted)
def retry_document(result_id: uuid.UUID, request: Request) -> JobAccepted:
    with request.app.state.session_factory.begin() as session:
        job = retry.retry_document(session, request.app.state.config, result_id)
        return JobAccepted(job_id=job.id, job_code=job.code)


@router.get("/triggers", response_model=list[TriggerOut])
def list_triggers(request: Request, repository: str | None = None, result: str | None = None) -> list[dict]:
    query = (select(Trigger, SourceRepository.name, ChangeEvent.code).select_from(Trigger)
             .join(SourceRepository, SourceRepository.id == Trigger.source_repository_id)
             .outerjoin(ChangeEvent, ChangeEvent.id == Trigger.change_event_id))
    if repository:
        query = query.where(SourceRepository.name == repository)
    if result:
        if result not in {r.value for r in TriggerResult}:
            raise invalid_request(f"unknown result {result!r}")
        query = query.where(Trigger.result == result)
    query = query.order_by(Trigger.received_at.desc(), Trigger.id.desc())
    with request.app.state.session_factory() as session:
        config: AriadneConfig = request.app.state.config
        return [_trigger(t, name, config.source(name), change) for t, name, change in session.execute(query)]
