"""Job queue.

Requirements checked here:
- a job is claimed with FOR UPDATE SKIP LOCKED, so two workers never run the same job at the same time;
- jobs with the same serial_key run one at a time and in the order they were created, even when
  the first of them is postponed;
- jobs with different keys, or without a key, run in parallel;
- a taken job has a lease; an expired lease returns it to the queue, and too many returns fail it;
- a technical failure is retried after a delay up to max_attempts, then the job is failed;
- postponing does not count as an attempt;
- the operator can requeue a failed job or cancel a waiting or failed one;
- renewing a lease does not wait for a transaction that holds a key-share lock on the job;
- the job types are split into the lanes *model* and *git*, and a lane takes only its types;
- jobs a reviewer waits for are taken before automatic jobs, otherwise the oldest first, and the
  priority never breaks the order of a serial_key, also across the lanes.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.jobs import queue
from ariadne_doc_assistant.jobs.queue import JobStateError
from ariadne_doc_assistant.storage.enums import JobState, JobType
from ariadne_doc_assistant.storage.models import Job

T0 = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
LEASE = 600


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def add(session: Session, serial_key: str | None = None, **kwargs) -> Job:
    kwargs.setdefault("now", T0)
    return queue.enqueue(session, JobType.PROCESS_TRIGGER, {"trigger_id": 1}, serial_key=serial_key, **kwargs)


# --- creating and claiming ---------------------------------------------------------


def test_enqueue_creates_a_waiting_job(session: Session) -> None:
    job = queue.enqueue(
        session, JobType.RESOLVE_CHANGE, {"change_event_id": 7}, serial_key="source:payment-config",
        max_attempts=5, now=T0,
    )
    stored = session.get(Job, job.id)
    assert stored.state == JobState.WAITING
    assert stored.type == JobType.RESOLVE_CHANGE
    assert stored.payload == {"change_event_id": 7}
    assert stored.serial_key == "source:payment-config"
    assert stored.max_attempts == 5
    assert stored.attempts == 0 and stored.returns == 0
    assert stored.run_after == T0


def test_claim_takes_the_oldest_ready_job_and_sets_a_lease(session: Session) -> None:
    first = add(session)
    add(session)
    job = queue.claim(session, lease_seconds=LEASE, now=at(1))
    assert job.id == first.id
    assert job.state == JobState.TAKEN
    assert job.started_at == at(1)
    assert job.lease_until == at(1 + LEASE)


def test_claim_returns_none_when_nothing_is_ready(session: Session) -> None:
    assert queue.claim(session, lease_seconds=LEASE, now=T0) is None
    add(session, run_after=at(60))
    assert queue.claim(session, lease_seconds=LEASE, now=at(59)) is None
    assert queue.claim(session, lease_seconds=LEASE, now=at(60)) is not None


def test_a_taken_job_is_not_claimed_again(session: Session) -> None:
    add(session)
    assert queue.claim(session, lease_seconds=LEASE, now=T0) is not None
    assert queue.claim(session, lease_seconds=LEASE, now=at(1)) is None


# --- serial keys ---------------------------------------------------


def test_jobs_with_the_same_serial_key_run_one_at_a_time_in_order(session: Session) -> None:
    first = add(session, "source:a")
    second = add(session, "source:a")
    assert queue.claim(session, lease_seconds=LEASE, now=T0).id == first.id
    assert queue.claim(session, lease_seconds=LEASE, now=at(1)) is None  # second waits for the first
    queue.complete(session, first, now=at(2))
    assert queue.claim(session, lease_seconds=LEASE, now=at(3)).id == second.id


def test_a_postponed_job_keeps_its_place_in_the_order(session: Session) -> None:
    first = add(session, "source:a")
    second = add(session, "source:a")
    queue.claim(session, lease_seconds=LEASE, now=T0)
    queue.postpone(session, first, delay_seconds=30, now=at(1))
    # The second must not overtake the postponed first one (an older change first).
    assert queue.claim(session, lease_seconds=LEASE, now=at(2)) is None
    assert queue.claim(session, lease_seconds=LEASE, now=at(31)).id == first.id
    queue.complete(session, first, now=at(32))
    assert queue.claim(session, lease_seconds=LEASE, now=at(33)).id == second.id


def test_jobs_with_different_keys_or_without_a_key_run_in_parallel(session: Session) -> None:
    a = add(session, "source:a")
    b = add(session, "source:b")
    c = add(session, None)
    d = add(session, None)
    claimed = {queue.claim(session, lease_seconds=LEASE, now=T0).id for _ in range(4)}
    assert claimed == {a.id, b.id, c.id, d.id}


def test_a_failed_job_does_not_block_the_next_job_of_its_key(session: Session) -> None:
    first = add(session, "source:a", max_attempts=1)
    second = add(session, "source:a")
    queue.claim(session, lease_seconds=LEASE, now=T0)
    queue.fail(session, first, "Git server unreachable", retry_delay_seconds=10, now=at(1))
    assert session.get(Job, first.id).state == JobState.FAILED
    assert queue.claim(session, lease_seconds=LEASE, now=at(2)).id == second.id


# --- failures, postponing, completion -------------------------------------------------


def test_failure_is_retried_after_a_delay_up_to_max_attempts(session: Session) -> None:
    job = add(session, max_attempts=2)
    queue.claim(session, lease_seconds=LEASE, now=T0)
    queue.fail(session, job, "provider unreachable", retry_delay_seconds=10, now=at(1))
    job = session.get(Job, job.id)
    assert job.state == JobState.WAITING
    assert job.attempts == 1
    assert job.run_after == at(11)
    assert job.lease_until is None
    assert job.last_error == "provider unreachable"
    assert queue.claim(session, lease_seconds=LEASE, now=at(10)) is None
    assert queue.claim(session, lease_seconds=LEASE, now=at(11)).id == job.id

    queue.fail(session, job, "provider unreachable again", retry_delay_seconds=10, now=at(12))
    job = session.get(Job, job.id)
    assert job.state == JobState.FAILED
    assert job.attempts == 2
    assert job.finished_at == at(12)
    assert job.last_error == "provider unreachable again"


def test_a_permanent_failure_fails_the_job_at_once(session: Session) -> None:
    job = add(session, "source:a", max_attempts=5)
    following = add(session, "source:a")
    queue.claim(session, lease_seconds=LEASE, now=T0)
    queue.fail(session, job, "no handler", retry_delay_seconds=10, permanent=True, now=at(1))
    stored = session.get(Job, job.id)
    assert (stored.state, stored.attempts, stored.finished_at, stored.last_error) == (JobState.FAILED, 1, at(1), "no handler")
    assert queue.claim(session, lease_seconds=LEASE, now=at(2)).id == following.id


def test_postponing_does_not_count_as_an_attempt(session: Session) -> None:
    job = add(session, max_attempts=1)
    for i in range(3):
        queue.claim(session, lease_seconds=LEASE, now=at(100 * i))
        queue.postpone(session, job, delay_seconds=30, now=at(100 * i + 1))
    job = session.get(Job, job.id)
    assert job.state == JobState.WAITING
    assert job.attempts == 0
    assert job.run_after == at(231)


def test_complete_marks_the_job_done(session: Session) -> None:
    job = add(session)
    queue.claim(session, lease_seconds=LEASE, now=T0)
    queue.complete(session, job, now=at(5))
    job = session.get(Job, job.id)
    assert job.state == JobState.DONE
    assert job.finished_at == at(5)
    assert job.lease_until is None


@pytest.mark.parametrize("action", ["complete", "fail", "postpone", "renew"])
def test_only_a_taken_job_can_be_completed_failed_postponed_or_renewed(session: Session, action: str) -> None:
    job = add(session)  # waiting, not taken
    calls = {
        "complete": lambda: queue.complete(session, job, now=T0),
        "fail": lambda: queue.fail(session, job, "x", retry_delay_seconds=1, now=T0),
        "postpone": lambda: queue.postpone(session, job, delay_seconds=1, now=T0),
        "renew": lambda: queue.renew(session, job, lease_seconds=LEASE, now=T0),
    }
    with pytest.raises(JobStateError):
        calls[action]()


# --- leases ----------------------------------------------------------------------


def test_renew_extends_the_lease(session: Session) -> None:
    job = add(session)
    queue.claim(session, lease_seconds=LEASE, now=T0)
    queue.renew(session, job, lease_seconds=LEASE, now=at(500))
    assert session.get(Job, job.id).lease_until == at(500 + LEASE)
    assert queue.expire_leases(session, max_returns=3, now=at(LEASE + 1)) == []


def test_an_expired_lease_returns_the_job_and_too_many_returns_fail_it(session: Session) -> None:
    job = add(session, "source:a")
    now = 0.0
    for expected_returns in (1, 2):
        queue.claim(session, lease_seconds=LEASE, now=at(now))
        now += LEASE + 1
        assert queue.expire_leases(session, max_returns=2, now=at(now)) == [job.id]
        stored = session.get(Job, job.id)
        assert stored.state == JobState.WAITING
        assert stored.returns == expected_returns
        assert stored.attempts == 0  # a crash is not a failure of the job
        assert stored.lease_until is None
    queue.claim(session, lease_seconds=LEASE, now=at(now))
    now += LEASE + 1
    assert queue.expire_leases(session, max_returns=2, now=at(now)) == [job.id]
    stored = session.get(Job, job.id)
    assert stored.state == JobState.FAILED
    assert stored.returns == 3
    assert "lease" in stored.last_error


def test_a_lease_that_has_not_expired_is_kept(session: Session) -> None:
    job = add(session)
    queue.claim(session, lease_seconds=LEASE, now=T0)
    assert queue.expire_leases(session, max_returns=3, now=at(LEASE)) == []
    assert session.get(Job, job.id).state == JobState.TAKEN


# --- operator commands ----------------------------------------------------------


def test_requeue_a_failed_job(session: Session) -> None:
    job = add(session, max_attempts=1)
    queue.claim(session, lease_seconds=LEASE, now=T0)
    queue.fail(session, job, "broken", retry_delay_seconds=1, now=at(1))
    queue.requeue(session, job.id, now=at(100))
    job = session.get(Job, job.id)
    assert job.state == JobState.WAITING
    assert job.attempts == 0 and job.returns == 0
    assert job.run_after == at(100)
    assert job.finished_at is None
    assert job.last_error is None  # a new run starts without the old error; the reason stays with the change event


def test_cancel_a_waiting_or_failed_job_but_not_a_taken_one(session: Session) -> None:
    waiting = add(session)
    queue.cancel(session, waiting.id, now=T0)
    assert session.get(Job, waiting.id).state == JobState.CANCELLED

    taken = add(session)
    queue.claim(session, lease_seconds=LEASE, now=T0)
    with pytest.raises(JobStateError):
        queue.cancel(session, taken.id, now=T0)


@pytest.mark.parametrize("state", [JobState.WAITING, JobState.TAKEN, JobState.DONE])
def test_requeue_only_a_failed_job(session: Session, state: JobState) -> None:
    job = add(session)
    if state != JobState.WAITING:
        queue.claim(session, lease_seconds=LEASE, now=T0)
    if state == JobState.DONE:
        queue.complete(session, job, now=at(1))
    with pytest.raises(JobStateError):
        queue.requeue(session, job.id, now=at(2))


# --- two workers at the same time (SKIP LOCKED) ------------------------------------------


@pytest.fixture
def committed(migrated_engine: Engine) -> Iterator[sessionmaker[Session]]:
    """Sessions that really commit, for tests with two concurrent transactions."""
    factory = sessionmaker(bind=migrated_engine, expire_on_commit=False)
    yield factory
    with migrated_engine.begin() as connection:
        connection.execute(text("TRUNCATE job RESTART IDENTITY CASCADE"))


def test_two_workers_never_take_the_same_job(committed: sessionmaker[Session]) -> None:
    with committed() as setup:
        first = add(setup)
        second = add(setup)
        setup.commit()

    worker_a, worker_b = committed(), committed()
    try:
        job_a = queue.claim(worker_a, lease_seconds=LEASE, now=T0)  # locked, not yet committed
        job_b = queue.claim(worker_b, lease_seconds=LEASE, now=T0)
        assert {job_a.id, job_b.id} == {first.id, second.id}
        worker_a.commit()
        worker_b.commit()
    finally:
        worker_a.close()
        worker_b.close()


def test_a_second_worker_does_not_start_the_next_job_of_the_same_key(committed: sessionmaker[Session]) -> None:
    with committed() as setup:
        first = add(setup, "source:a")
        add(setup, "source:a")
        setup.commit()

    worker_a, worker_b = committed(), committed()
    try:
        assert queue.claim(worker_a, lease_seconds=LEASE, now=T0).id == first.id  # not yet committed
        assert queue.claim(worker_b, lease_seconds=LEASE, now=T0) is None
        worker_a.commit()
        worker_b.rollback()
        assert queue.claim(worker_b, lease_seconds=LEASE, now=T0) is None  # first is taken now
    finally:
        worker_a.close()
        worker_b.close()


def test_renew_does_not_wait_for_a_transaction_that_key_shares_the_job(committed: sessionmaker[Session]) -> None:
    with committed() as setup:
        job = add(setup)
        queue.claim(setup, lease_seconds=LEASE, now=T0)
        setup.commit()

    handler, renewal = committed(), committed()
    try:
        handler.execute(text("SELECT id FROM job WHERE id = :id FOR KEY SHARE"), {"id": job.id})
        renewal.execute(text("SET LOCAL lock_timeout = '2s'"))
        queue.renew(renewal, renewal.get(Job, job.id), lease_seconds=LEASE, now=at(100))
        renewal.commit()
    finally:
        handler.rollback()
        handler.close()
        renewal.close()
    with committed() as check:
        assert check.get(Job, job.id).lease_until == at(100 + LEASE)


# --- lanes and priority ----------------------------------------------------------


def add_type(session: Session, type: JobType, serial_key: str | None = None, seconds: float = 0) -> Job:
    return queue.enqueue(session, type, {}, serial_key=serial_key, now=at(seconds))


def test_the_lanes_split_the_job_types_by_the_resource_they_use() -> None:
    assert queue.LANES == {
        "model": frozenset({JobType.RESOLVE_CHANGE, JobType.PREPARE_PROPOSAL, JobType.REGENERATE,
                            JobType.PROCESS_AGAIN}),
        "git": frozenset({JobType.PROCESS_TRIGGER, JobType.WRITE_PROPOSAL}),
    }
    assert set().union(*queue.LANES.values()) == set(JobType)


def test_the_jobs_a_reviewer_waits_for() -> None:
    assert queue.REVIEWER_JOBS == frozenset({JobType.REGENERATE, JobType.PROCESS_AGAIN})


def test_a_lane_takes_only_jobs_of_its_types(session: Session) -> None:
    trigger = add_type(session, JobType.PROCESS_TRIGGER, seconds=-20)
    prepare = add_type(session, JobType.PREPARE_PROPOSAL, seconds=-10)
    write = add_type(session, JobType.WRITE_PROPOSAL, seconds=-5)
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["model"], now=T0).id == prepare.id
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["model"], now=T0) is None
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["git"], now=T0).id == trigger.id
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["git"], now=T0).id == write.id


def test_without_types_a_claim_takes_a_job_of_any_lane(session: Session) -> None:
    prepare = add_type(session, JobType.PREPARE_PROPOSAL, seconds=-10)
    trigger = add_type(session, JobType.PROCESS_TRIGGER, seconds=-5)
    assert queue.claim(session, lease_seconds=LEASE, now=T0).id == prepare.id
    assert queue.claim(session, lease_seconds=LEASE, now=T0).id == trigger.id


@pytest.mark.parametrize("reviewer_type", [JobType.REGENERATE, JobType.PROCESS_AGAIN])
def test_a_job_a_reviewer_waits_for_is_taken_before_older_automatic_jobs(session: Session, reviewer_type: JobType) -> None:
    add_type(session, JobType.RESOLVE_CHANGE, "source:a", seconds=-30)
    add_type(session, JobType.PREPARE_PROPOSAL, "source:b", seconds=-20)
    reviewer = add_type(session, reviewer_type, "proposal:7", seconds=-1)
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["model"], now=T0).id == reviewer.id


def test_among_jobs_of_the_same_priority_the_oldest_is_taken_first(session: Session) -> None:
    later = add_type(session, JobType.REGENERATE, "proposal:8", seconds=-5)
    first = add_type(session, JobType.PROCESS_AGAIN, "proposal:7", seconds=-10)
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["model"], now=T0).id == first.id
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["model"], now=T0).id == later.id


def test_priority_never_breaks_the_order_of_a_serial_key(session: Session) -> None:
    older = add_type(session, JobType.PREPARE_PROPOSAL, "proposal:7", seconds=-10)
    add_type(session, JobType.REGENERATE, "proposal:7", seconds=-5)
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["model"], now=T0).id == older.id
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["model"], now=T0) is None


def test_a_reviewer_job_that_is_not_ready_lets_an_automatic_job_run(session: Session) -> None:
    add_type(session, JobType.REGENERATE, "proposal:7", seconds=60)  # postponed into the future
    automatic = add_type(session, JobType.PREPARE_PROPOSAL, "source:a", seconds=-10)
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["model"], now=T0).id == automatic.id


def test_the_order_of_a_source_holds_across_the_lanes(session: Session) -> None:
    prepare = add_type(session, JobType.PREPARE_PROPOSAL, "source:a", seconds=-10)
    add_type(session, JobType.PROCESS_TRIGGER, "source:a", seconds=-5)
    other = add_type(session, JobType.PROCESS_TRIGGER, "source:b", seconds=-1)
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["model"], now=T0).id == prepare.id
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["git"], now=T0).id == other.id
    assert queue.claim(session, lease_seconds=LEASE, types=queue.LANES["git"], now=T0) is None
