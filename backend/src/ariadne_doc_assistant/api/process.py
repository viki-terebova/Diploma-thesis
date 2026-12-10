"""The process of a change for the change history.

The statuses are derived only from stored rows: the change event, its jobs, its document results, and
the states of its proposals (section 5.4). The jobs of a document are *prepare proposal*, *process again*,
and *resolve change* for a document named by a reviewer; they are shown on its row. Steps 5-8 follow the
step the newest job of the document reached.
"""

from __future__ import annotations

import uuid

from typing import Literal

from pydantic import BaseModel

from ariadne_doc_assistant.storage.enums import (
    ChangeOutcome,
    DocumentOutcome,
    JobState,
    JobType,
    ProposalState,
    ReasonKind,
)
from ariadne_doc_assistant.storage.models import ChangeEvent, DocumentResult, Job, Proposal

Status = Literal["done", "waiting", "failed", "by_hand", "not_yet"]

TRUNK = ["receive", "extract", "mask", "resolve"]
BRANCH = ["load", "generate", "check", "route", "review", "apply"]
_PREPARE = BRANCH[:4]

_WORKER = {"job_queued", "job_running", "job_retry", "new_version", "write"}
_ENDS_TRUNK = {ChangeOutcome.NO_KEY_CHANGE, ChangeOutcome.NO_DOCUMENTATION_CHANGE_NEEDED,
               ChangeOutcome.DOCUMENTATION_GAP}


class Step(BaseModel):
    step: int
    name: str
    status: Status
    waiting_for: str | None = None
    team: str | None = None
    reason: str | None = None
    attempt: int | None = None
    max_attempts: int | None = None
    note: Literal["answer_rejected", "round_of_hints"] | None = None
    answer_attempt: int | None = None
    answer_attempts: int | None = None
    job_ids: list[uuid.UUID] = []


class Branch(BaseModel):
    target: str
    document_path: str
    new_section: bool
    proposal_id: uuid.UUID | None
    proposal_code: str | None = None
    steps: list[Step]
    end: str | None = None
    end_reason: str | None = None
    superseded_by: str | None = None


class Process(BaseModel):
    change_code: str | None = None
    trunk: list[Step]
    end: str | None
    end_reason: str | None
    branches: list[Branch]
    active: bool
    other_job_ids: list[uuid.UUID] = []


_DOCUMENT_JOBS = (JobType.PREPARE_PROPOSAL.value, JobType.PROCESS_AGAIN.value, JobType.RESOLVE_CHANGE.value)


def _of_document(job: Job) -> bool:
    return job.type in _DOCUMENT_JOBS and "document_path" in job.payload


def derive_process(
    event: ChangeEvent, jobs: list[Job], results: list[DocumentResult], proposals: dict[uuid.UUID, Proposal]
) -> Process:
    resolve_jobs = [j for j in jobs if j.type == JobType.RESOLVE_CHANGE.value and not _of_document(j)]
    trunk = [_step(TRUNK, name, "done") for name in TRUNK[:3]]
    trunk.append(_resolve_step(event, _newest(resolve_jobs)))

    end = end_reason = None
    if event.outcome in _ENDS_TRUNK:
        end, end_reason = event.outcome, event.outcome_reason

    branches = [_branch(doc, prepare, results_by_doc.get(doc), proposals)
                for doc, prepare, results_by_doc in _documents(jobs, results)]
    steps = trunk + [s for b in branches for s in b.steps]
    active = any(s.status == "waiting" and s.waiting_for in _WORKER for s in steps)
    process = Process(change_code=event.code, trunk=trunk, end=end, end_reason=end_reason, branches=branches,
                      active=active)
    _attach_jobs(process, jobs)
    return process


def overall(steps: list[Step]) -> Status:
    """One status for a branch or a trunk: what needs a person or the worker comes first."""
    statuses = {s.status for s in steps}
    for status in ("failed", "by_hand", "waiting"):
        if status in statuses:
            return status
    return "done" if "done" in statuses else "not_yet"


def analysing(process: Process) -> Step | None:
    """The step of steps 1-8 that waits for the worker, if any: the trunk first, then the first document."""
    for step in process.trunk + [s for b in process.branches for s in b.steps if s.name in _PREPARE]:
        if step.status == "waiting" and step.waiting_for in _WORKER:
            return step
    return None


def _attach_jobs(process: Process, jobs: list[Job]) -> None:
    """Every job on the steps it carries out; the jobs of no step are listed apart."""
    ordered = sorted(jobs, key=lambda j: j.id)

    def ids(type: JobType, **payload) -> list[uuid.UUID]:
        return [j.id for j in ordered
                if j.type == type.value and all(j.payload.get(k) == str(v) for k, v in payload.items())]

    shown: set[uuid.UUID] = set()

    def put(step: Step, job_ids: list[uuid.UUID]) -> None:
        step.job_ids = job_ids
        shown.update(job_ids)

    trigger_jobs = ids(JobType.PROCESS_TRIGGER)
    for step in process.trunk:
        if step.name in ("extract", "mask"):
            put(step, trigger_jobs)
        elif step.name == "resolve":
            put(step, [j.id for j in ordered if j.type == JobType.RESOLVE_CHANGE.value and not _of_document(j)])
    for branch in process.branches:
        prepare = [j.id for j in ordered if _of_document(j) and j.payload.get("target") == branch.target
                   and j.payload.get("document_path") == branch.document_path]
        write = ids(JobType.WRITE_PROPOSAL, proposal_id=branch.proposal_id) if branch.proposal_id is not None else []
        for step in branch.steps:
            if step.name in _PREPARE:
                put(step, prepare)
            elif step.name == "apply":
                put(step, write)
    process.other_job_ids = [j.id for j in ordered if j.id not in shown]


def _step(names: list[str], name: str, status: Status, **details) -> Step:
    offset = 1 if names is TRUNK else 5
    return Step(step=names.index(name) + offset, name=name, status=status, **details)


def _newest(jobs: list[Job]) -> Job | None:
    return max(jobs, key=lambda j: j.id, default=None)


def _job_status(job: Job | None) -> tuple[Status, dict]:
    """The status of a step that only its job can tell."""
    if job is None:
        return "not_yet", {}
    attempts = {"attempt": job.attempts, "max_attempts": job.max_attempts}
    if job.state == JobState.TAKEN.value:
        return "waiting", {"waiting_for": "job_running", **attempts}
    if job.state == JobState.WAITING.value:
        if job.attempts > 0 and job.last_error:
            return "waiting", {"waiting_for": "job_retry", "reason": job.last_error, **attempts}
        return "waiting", {"waiting_for": "job_queued", **attempts}
    if job.state == JobState.FAILED.value:
        return "failed", {"reason": job.last_error, **attempts}
    if job.state == JobState.CANCELLED.value:
        return "failed", {"reason": job.last_error or "the job was cancelled", **attempts}
    return "done", {}


def _unprocessed(kind: str | None) -> Status:
    return "by_hand" if kind == ReasonKind.BY_HAND.value else "failed"


def _is_running(job: Job | None) -> bool:
    return job is not None and job.state in (JobState.WAITING.value, JobState.TAKEN.value)


def _resolve_step(event: ChangeEvent, job: Job | None) -> Step:
    if event.outcome is None or (event.outcome == ChangeOutcome.UNPROCESSED.value and _is_running(job)):
        status, details = _job_status(job)
        return _step(TRUNK, "resolve", status, **details)
    if event.outcome == ChangeOutcome.UNPROCESSED.value:
        return _step(TRUNK, "resolve", _unprocessed(event.reason_kind), reason=event.outcome_reason)
    if event.outcome == ChangeOutcome.DOCUMENTATION_GAP.value:
        return _step(TRUNK, "resolve", "by_hand", reason=event.outcome_reason)
    return _step(TRUNK, "resolve", "done")


def _documents(jobs: list[Job], results: list[DocumentResult]):
    """Every document of the change once, in the order its first job or result appeared."""
    order: list[tuple[str, str]] = []
    prepare: dict[tuple[str, str], list[Job]] = {}
    for job in sorted((j for j in jobs if _of_document(j)), key=lambda j: j.id):
        doc = (job.payload["target"], job.payload["document_path"])
        if doc not in prepare:
            order.append(doc)
        prepare.setdefault(doc, []).append(job)
    by_doc = {}
    for row in results:
        doc = (row.target, row.document_path)
        by_doc[doc] = row
        if doc not in order:
            order.append(doc)
    return [(doc, prepare.get(doc, []), by_doc) for doc in order]


def _branch(doc: tuple[str, str], prepare: list[Job], row: DocumentResult | None,
            proposals: dict[uuid.UUID, Proposal]) -> Branch:
    job = _newest(prepare)
    new_section = bool(job.payload.get("new_section")) if job is not None else False
    proposal = proposals.get(row.proposal_id) if row is not None and row.proposal_id is not None else None
    branch = Branch(target=doc[0], document_path=doc[1], new_section=new_section,
                    proposal_id=proposal.id if proposal is not None else None,
                    proposal_code=proposal.code if proposal is not None else None, steps=[])

    outcome = row.outcome if row is not None else None
    if outcome is None or (outcome == DocumentOutcome.UNPROCESSED.value and _is_running(job)):
        status, details = _job_status(job)
        branch.steps = _at_step(job, status, **details) + _not_yet("review", "apply")
    elif outcome == DocumentOutcome.UNPROCESSED.value:
        branch.steps = _at_step(job, _unprocessed(row.reason_kind), reason=row.reason) + _not_yet("review", "apply")
    elif outcome == DocumentOutcome.NO_EDIT_NEEDED.value:
        branch.steps = _done("load", "generate")
        branch.end, branch.end_reason = outcome, row.reason
    elif proposal is not None:
        _from_proposal(branch, proposal, proposals)
    else:
        branch.steps = _prepared("done") + _not_yet("review", "apply")
    return branch


def _prepared(status: Status, **details) -> list[Step]:
    return [_step(BRANCH, name, status, **details) for name in _PREPARE]


def _at_step(job: Job | None, status: Status, **details) -> list[Step]:
    """Steps 5-8 around the step the job reached; a job that ended without a step shows its status on all four."""
    place = job.step if job is not None else None
    if place is None and _is_running(job):
        place = "load"
    if place is None:
        return _prepared(status, **details)
    at = _PREPARE.index(place)
    notes = {"note": job.step_note, "answer_attempt": job.answer_attempt, "answer_attempts": job.answer_attempts}
    return (_done(*_PREPARE[:at]) + [_step(BRANCH, place, status, **details, **notes)]
            + _not_yet(*_PREPARE[at + 1:]))


def _done(*names: str) -> list[Step]:
    return [_step(BRANCH, name, "done") for name in names]


def _not_yet(*names: str) -> list[Step]:
    return [_step(BRANCH, name, "not_yet") for name in names]


def _from_proposal(branch: Branch, proposal: Proposal, proposals: dict[uuid.UUID, Proposal]) -> None:
    state = ProposalState(proposal.state)
    team, failure = proposal.owner_team, proposal.failure_reason
    prepared = _prepared("done")

    def review(status: Status, **details) -> Step:
        return _step(BRANCH, "review", status, **details)

    def apply(status: Status, **details) -> Step:
        return _step(BRANCH, "apply", status, **details)

    if state == ProposalState.READY_FOR_REVIEW:
        branch.steps = prepared + [review("waiting", waiting_for="review", team=team), apply("not_yet")]
    elif state == ProposalState.NEEDS_CONTEXT:
        branch.steps = prepared + [review("waiting", waiting_for="answer", team=team), apply("not_yet")]
    elif state == ProposalState.DRAFT and failure:
        branch.steps = prepared + [review("failed", reason=failure), apply("not_yet")]
    elif state == ProposalState.DRAFT:
        branch.steps = prepared + [review("waiting", waiting_for="new_version", team=team), apply("not_yet")]
    elif state == ProposalState.WAITING_FOR_DEPLOYMENT:
        branch.steps = prepared + [review("done"), apply("waiting", waiting_for="deployment")]
    elif state == ProposalState.APPLYING:
        branch.steps = prepared + [review("done"), apply("waiting", waiting_for="write")]
    elif state == ProposalState.APPLY_FAILED:
        branch.steps = prepared + [review("done"), apply("failed", reason=failure)]
    elif state == ProposalState.ACCEPTED:
        branch.steps = prepared + [review("done"), apply("done")]
        branch.end = state.value
    else:
        branch.steps = {
            ProposalState.REJECTED: prepared + [review("done")],
            ProposalState.OUTDATED: prepared + [review("done"), apply("by_hand", reason=failure)],
            ProposalState.SUPERSEDED: prepared,
            ProposalState.NOT_NEEDED: _done("load", "generate"),
        }[state]
        branch.end, branch.end_reason = state.value, failure
        superseding = proposals.get(proposal.superseded_by_id) if proposal.superseded_by_id else None
        branch.superseded_by = superseding.code if superseding is not None else None
