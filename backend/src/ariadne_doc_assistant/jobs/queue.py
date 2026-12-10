"""Job queue in PostgreSQL.

- A job is claimed with `FOR UPDATE SKIP LOCKED`, so two workers never run the same job at the same time.
- Jobs with the same `serial_key` run one at a time, in the order they were created: a job is ready
  only when no job of its key is taken and no older job of its key is still waiting.
- A taken job has a lease. A worker that crashes stops renewing it; the job then returns to the queue,
  and after too many returns it is failed. Jobs therefore run at least once, and every job must be
  safe to repeat.
- The job types are split into lanes by the resource they use: *model* and *git*. A worker takes the
  jobs of each lane separately, so a long model call never holds up a trigger or a write.

The functions only change rows and flush; the caller commits. Each claim should be committed right away,
so that the lock is released and other workers see the job as taken. Times are passed in (`now`), so that
the behaviour does not depend on the clock of the database.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, exists, select
from sqlalchemy.orm import Session, aliased

from ariadne_doc_assistant.storage.enums import JobState, JobType
from ariadne_doc_assistant.storage.models import Job

LEASE_EXPIRED_ERROR = "The lease expired {returns} times without renewal; the worker probably crashed."

LANES: dict[str, frozenset[JobType]] = {
    "model": frozenset({
        JobType.RESOLVE_CHANGE,
        JobType.PREPARE_PROPOSAL,
        JobType.REGENERATE,
        JobType.PROCESS_AGAIN,
    }),
    "git": frozenset({JobType.PROCESS_TRIGGER, JobType.WRITE_PROPOSAL}),
}

REVIEWER_JOBS = frozenset({JobType.REGENERATE, JobType.PROCESS_AGAIN})


class Postpone(Exception):
    """Raised by a handler that must wait, e.g. for a write of a shared section."""


class JobStateError(Exception):
    """The job is not in a state that allows the operation."""


def _now(now: datetime | None) -> datetime:
    return now if now is not None else datetime.now(UTC)


def _require(job: Job, *states: JobState) -> None:
    if job.state not in states:
        allowed = ", ".join(s.value for s in states)
        raise JobStateError(f"Job {job.code} is {job.state}; expected {allowed}")


def reference(payload: dict[str, Any], key: str) -> uuid.UUID | None:
    """The identifier a payload refers to under `key`, or None."""
    value = payload.get(key)
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _stored(payload: dict[str, Any]) -> dict[str, Any]:
    return {key: str(value) if isinstance(value, uuid.UUID) else value for key, value in payload.items()}


def job_with_code(session: Session, code: str) -> uuid.UUID:
    """The identifier of the job with the readable code, e.g. ARI-J000007."""
    job_id = session.scalar(select(Job.id).where(Job.code == code))
    if job_id is None:
        raise JobStateError(f"Job {code} does not exist")
    return job_id


def _load(session: Session, job_id: uuid.UUID) -> Job:
    job = session.get(Job, job_id, with_for_update=True)
    if job is None:
        raise JobStateError(f"Job {job_id} does not exist")
    return job


def enqueue(
    session: Session,
    type: JobType,
    payload: dict[str, Any],
    *,
    serial_key: str | None = None,
    max_attempts: int = 3,
    run_after: datetime | None = None,
    now: datetime | None = None,
) -> Job:
    """Create a waiting job. The payload holds references only, never raw values."""
    job = Job(
        type=type.value,
        payload=_stored(payload),
        serial_key=serial_key,
        max_attempts=max_attempts,
        state=JobState.WAITING.value,
        run_after=run_after or _now(now),
    )
    session.add(job)
    session.flush()
    return job


def claim(
    session: Session,
    *,
    lease_seconds: int,
    types: frozenset[JobType] | None = None,
    now: datetime | None = None,
) -> Job | None:
    """Take a ready job of the given types (any type without them), or return None.

    Jobs a reviewer waits for come first, then the oldest; the order of one serial_key holds across all types.
    """
    now = _now(now)
    other = aliased(Job)
    same_key = and_(Job.serial_key.is_not(None), other.serial_key == Job.serial_key)
    blocked = exists().where(
        same_key,
        (other.state == JobState.TAKEN.value)
        | ((other.state == JobState.WAITING.value) & (other.id < Job.id)),
    )
    reviewer_first = case((Job.type.in_([t.value for t in REVIEWER_JOBS]), 0), else_=1)
    query = select(Job).where(Job.state == JobState.WAITING.value, Job.run_after <= now, ~blocked)
    if types is not None:
        query = query.where(Job.type.in_([t.value for t in types]))
    query = (
        query.order_by(reviewer_first, Job.run_after, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True, of=Job)
    )
    job = session.scalars(query).first()
    if job is None:
        return None
    job.state = JobState.TAKEN.value
    job.started_at = now
    job.lease_until = now + timedelta(seconds=lease_seconds)
    job.step = job.step_note = job.answer_attempt = job.answer_attempts = None
    session.flush()
    return job


def renew(session: Session, job: Job, *, lease_seconds: int, now: datetime | None = None) -> None:
    """Extend the lease of a taken job; a worker calls it while it works.

    FOR NO KEY UPDATE does not wait for the handler's rows that refer to the job.
    """
    session.refresh(job, with_for_update={"key_share": True})
    _require(job, JobState.TAKEN)
    job.lease_until = _now(now) + timedelta(seconds=lease_seconds)
    session.flush()


def complete(session: Session, job: Job, *, now: datetime | None = None) -> None:
    session.refresh(job, with_for_update=True)
    _require(job, JobState.TAKEN)
    job.state = JobState.DONE.value
    job.finished_at = _now(now)
    job.lease_until = None
    session.flush()


def fail(
    session: Session,
    job: Job,
    error: str,
    *,
    retry_delay_seconds: int,
    permanent: bool = False,
    now: datetime | None = None,
) -> None:
    """A technical failure: retry after a delay, or fail the job after max_attempts.

    A permanent failure, which another attempt cannot change, fails the job at once.
    """
    now = _now(now)
    session.refresh(job, with_for_update=True)
    _require(job, JobState.TAKEN)
    job.attempts += 1
    job.last_error = error
    job.lease_until = None
    if permanent or job.attempts >= job.max_attempts:
        job.state = JobState.FAILED.value
        job.finished_at = now
    else:
        job.state = JobState.WAITING.value
        job.run_after = now + timedelta(seconds=retry_delay_seconds)
    session.flush()


def postpone(session: Session, job: Job, *, delay_seconds: int, now: datetime | None = None) -> None:
    """Return a taken job to the queue for later, without counting an attempt."""
    session.refresh(job, with_for_update=True)
    _require(job, JobState.TAKEN)
    job.state = JobState.WAITING.value
    job.run_after = _now(now) + timedelta(seconds=delay_seconds)
    job.lease_until = None
    session.flush()


def expire_leases(session: Session, *, max_returns: int, now: datetime | None = None) -> list[uuid.UUID]:
    """Return taken jobs whose lease has passed; fail those returned more than max_returns times."""
    now = _now(now)
    query = (
        select(Job)
        .where(Job.state == JobState.TAKEN.value, Job.lease_until < now)
        .order_by(Job.id)
        .with_for_update(skip_locked=True)
    )
    expired = list(session.scalars(query))
    for job in expired:
        job.returns += 1
        job.lease_until = None
        if job.returns > max_returns:
            job.state = JobState.FAILED.value
            job.finished_at = now
            job.last_error = LEASE_EXPIRED_ERROR.format(returns=job.returns)
        else:
            job.state = JobState.WAITING.value
            job.run_after = now
    session.flush()
    return [job.id for job in expired]


def requeue(session: Session, job_id: uuid.UUID, *, now: datetime | None = None) -> Job:
    """Operator command: put a failed job back into the queue with fresh counters."""
    job = _load(session, job_id)
    _require(job, JobState.FAILED)
    job.state = JobState.WAITING.value
    job.attempts = 0
    job.returns = 0
    job.run_after = _now(now)
    job.finished_at = None
    job.last_error = None
    session.flush()
    return job


def cancel(session: Session, job_id: uuid.UUID, *, now: datetime | None = None) -> Job:
    """Operator command: cancel a waiting or failed job. A taken job cannot be cancelled."""
    job = _load(session, job_id)
    _require(job, JobState.WAITING, JobState.FAILED)
    job.state = JobState.CANCELLED.value
    job.finished_at = _now(now)
    session.flush()
    return job
