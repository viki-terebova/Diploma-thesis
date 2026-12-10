"""Job runner of the worker.

Requirements checked here:
- the runner takes a job, runs the handler of its type, and marks it done in the same transaction as
  the handler's work, so that the job is done exactly when its work is committed;
- when the handler raises, its work is rolled back, and the failure is recorded: the job is retried
  after a delay, or failed after its attempts;
- when a job of *process trigger* finally fails, its trigger becomes *failed* with the reason;
- when a job of *resolve change* finally fails, its change event becomes *unprocessed* with the reason;
- when a job of *write proposal* finally fails, its proposal becomes *apply_failed* with the reason;
- when a job of *prepare proposal* finally fails, the result of its document becomes *unprocessed* with the
  reason;
- when a job of *regenerate* finally fails, its proposal returns to the state before the request with the
  reason;
- a handler that must wait for a write postpones its job: its work is rolled back, and the job returns
  to the queue after `postpone_seconds` without counting an attempt;
- the handler can see the id of its job, so that requests to the model are stored with it;
- a job without a handler, or one whose configuration is wrong (e.g. a model that is not allowed), fails at once with a reason;
- expired leases are returned before a job is taken;
- with no job ready, the runner reports that it did nothing;
- a runner of a lane takes only the jobs of its lane, and the worker has one runner per lane;
- the lease is renewed while the handler runs, by default every third of its length, also when the
  handler has stored a model request that refers to the job; the renewal stops when the job ends;
- the step reported by the handler, with its note and the attempt of the answer, is stored at once in a
  transaction of its own, so that it is visible while the job runs; it stays after the job ends, and a new
  attempt starts without a step;
- a step reported outside the runner is ignored.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.configuration import AriadneConfig, ConfigError, Limits, ModelConfig, SourceConfig
from ariadne_doc_assistant.jobs import progress, queue
from ariadne_doc_assistant.jobs.runner import Runner, lanes
from ariadne_doc_assistant.storage.enums import ChangeOutcome, JobState, JobType, TriggerResult
from ariadne_doc_assistant.jobs.queue import Postpone
from ariadne_doc_assistant.storage.models import ChangeEvent, DocumentResult, Job, ModelRequest, SourceRepository, Trigger

T0 = datetime(2026, 11, 9, 10, 0, tzinfo=UTC)


@pytest.fixture
def config(tmp_path) -> AriadneConfig:
    return AriadneConfig(
        clones_dir=tmp_path,
        sources=[SourceConfig(name="s", url="x", branch="main", watched_files=["a.yaml"])],
        default_team="t",
        models=[ModelConfig(name="m")],
        limits=Limits(job_lease_seconds=60, job_max_returns=1, postpone_seconds=45),
    )


def make_runner(db, config, handlers, now=T0) -> Runner:
    return Runner(db, config, handlers=handlers, retry_delay_seconds=10, clock=lambda: now)


def add_job(db, type=JobType.PROCESS_TRIGGER, payload=None, max_attempts=3) -> int:
    with db.begin() as session:
        return queue.enqueue(session, type, payload or {}, max_attempts=max_attempts, now=T0 - timedelta(seconds=1)).id


def job(db, job_id) -> Job:
    with db() as session:
        return session.get(Job, job_id)


def add_trigger(db) -> int:
    with db.begin() as session:
        source = SourceRepository(name="s", tracked_branch="main")
        session.add(source)
        session.flush()
        trigger = Trigger(source_repository_id=source.id, version="a" * 40)
        session.add(trigger)
        session.flush()
        return trigger.id


def test_a_job_runs_and_is_done_with_its_work(db: sessionmaker[Session], config) -> None:
    trigger_id = add_trigger(db)
    job_id = add_job(db, payload={"trigger_id": trigger_id})
    seen = []

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        seen.append(payload)
        session.get(Trigger, payload["trigger_id"]).reason = "handled"

    assert make_runner(db, config, {JobType.PROCESS_TRIGGER: handler}).run_once() is True
    assert seen == [{"trigger_id": str(trigger_id)}]
    assert job(db, job_id).state == JobState.DONE
    with db() as session:
        assert session.get(Trigger, trigger_id).reason == "handled"


def test_a_failing_handler_is_rolled_back_and_retried(db: sessionmaker[Session], config) -> None:
    trigger_id = add_trigger(db)
    job_id = add_job(db, payload={"trigger_id": trigger_id})

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        session.get(Trigger, payload["trigger_id"]).reason = "half-done"
        raise RuntimeError("Git server unreachable")

    assert make_runner(db, config, {JobType.PROCESS_TRIGGER: handler}).run_once() is True
    stored = job(db, job_id)
    assert stored.state == JobState.WAITING
    assert stored.attempts == 1
    assert "Git server unreachable" in stored.last_error
    assert stored.run_after == T0 + timedelta(seconds=10)
    with db() as session:
        trigger = session.get(Trigger, trigger_id)
        assert trigger.reason is None  # the handler's work was rolled back
        assert trigger.result == TriggerResult.WAITING


def test_a_finally_failed_process_trigger_job_fails_its_trigger(db: sessionmaker[Session], config) -> None:
    trigger_id = add_trigger(db)
    job_id = add_job(db, payload={"trigger_id": trigger_id}, max_attempts=1)

    def handler(session, payload, cfg):
        raise RuntimeError("Git server unreachable")

    make_runner(db, config, {JobType.PROCESS_TRIGGER: handler}).run_once()
    assert job(db, job_id).state == JobState.FAILED
    with db() as session:
        trigger = session.get(Trigger, trigger_id)
        assert trigger.result == TriggerResult.FAILED
        assert "Git server unreachable" in trigger.reason


def test_a_configuration_error_fails_the_job_at_once(db: sessionmaker[Session], config) -> None:
    job_id = add_job(db, type=JobType.PREPARE_PROPOSAL, max_attempts=3)

    def handler(session, payload, cfg):
        raise ConfigError("the model big-model is not in the configuration")

    make_runner(db, config, {JobType.PREPARE_PROPOSAL: handler}).run_once()
    stored = job(db, job_id)
    assert (stored.state, stored.attempts) == (JobState.FAILED, 1)
    assert "big-model" in stored.last_error


def test_a_job_without_a_handler_fails_at_once_with_a_reason(db: sessionmaker[Session], config) -> None:
    # A missing handler is not a passing failure: retrying would only delay the next jobs of its key.
    job_id = add_job(db, type=JobType.WRITE_PROPOSAL, max_attempts=3)
    make_runner(db, config, {}).run_once()
    stored = job(db, job_id)
    assert stored.state == JobState.FAILED
    assert "write_proposal" in stored.last_error
    assert stored.finished_at is not None


def test_expired_leases_are_returned_before_a_job_is_taken(db: sessionmaker[Session], config) -> None:
    job_id = add_job(db)
    with db.begin() as session:
        queue.claim(session, lease_seconds=60, now=T0)  # a worker took it and crashed
    ran = []
    runner = make_runner(db, config, {JobType.PROCESS_TRIGGER: lambda s, p, c: ran.append(p)}, now=T0 + timedelta(seconds=61))
    assert runner.run_once() is True
    assert ran == [{}]
    stored = job(db, job_id)
    assert (stored.state, stored.returns) == (JobState.DONE, 1)


def test_nothing_to_do(db: sessionmaker[Session], config) -> None:
    assert make_runner(db, config, {}).run_once() is False
    with db() as session:
        assert session.scalar(select(func.count()).select_from(Job)) == 0


def test_the_handler_sees_the_id_of_its_job(db: sessionmaker[Session], config) -> None:
    job_id = add_job(db)
    seen = []

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        seen.append(session.info.get("job_id"))

    make_runner(db, config, {JobType.PROCESS_TRIGGER: handler}).run_once()
    assert seen == [job_id]


def test_a_finally_failed_resolve_change_job_makes_its_event_unprocessed(db: sessionmaker[Session], config) -> None:
    with db.begin() as session:
        source = SourceRepository(name="s", tracked_branch="main")
        session.add(source)
        session.flush()
        event = ChangeEvent(source_repository_id=source.id, version_before="a" * 40, version_after="b" * 40,
                            changed_files=[], diverged=False, replay=False)
        session.add(event)
        session.flush()
        event_id = event.id
    add_job(db, JobType.RESOLVE_CHANGE, {"change_event_id": event_id}, max_attempts=1)

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        raise ConnectionError("the model server cannot be reached")

    make_runner(db, config, {JobType.RESOLVE_CHANGE: handler}).run_once()
    with db() as session:
        event = session.get(ChangeEvent, event_id)
        assert event.outcome == ChangeOutcome.UNPROCESSED
        assert "cannot be reached" in event.outcome_reason


def add_event(db) -> int:
    with db.begin() as session:
        source = SourceRepository(name="s", tracked_branch="main")
        session.add(source)
        session.flush()
        event = ChangeEvent(source_repository_id=source.id, version_before="a" * 40, version_after="b" * 40,
                            changed_files=[], diverged=False, replay=False)
        session.add(event)
        session.flush()
        return event.id


def test_a_finally_failed_prepare_proposal_job_makes_its_document_unprocessed(db: sessionmaker[Session], config) -> None:
    event_id = add_event(db)
    payload = {"change_event_id": event_id, "target": "customer-docs", "document_path": "guide/a.md", "new_section": False}
    add_job(db, JobType.PREPARE_PROPOSAL, payload, max_attempts=1)

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        session.add(DocumentResult(change_event_id=payload["change_event_id"], target="customer-docs",
                                   document_path="guide/a.md"))
        raise ConnectionError("the model server cannot be reached")

    make_runner(db, config, {JobType.PREPARE_PROPOSAL: handler}).run_once()
    with db() as session:
        [result] = session.scalars(select(DocumentResult)).all()
        assert (result.change_event_id, result.target, result.document_path) == (event_id, "customer-docs", "guide/a.md")
        assert result.outcome == "unprocessed"
        assert "cannot be reached" in result.reason


def test_a_finally_failed_write_proposal_job_makes_its_proposal_apply_failed(db: sessionmaker[Session], config) -> None:
    from ariadne_doc_assistant.storage.models import Proposal
    with db.begin() as session:
        proposal = Proposal(target="customer-docs", document_path="guide/a.md", state="applying", revision=4)
        session.add(proposal)
        session.flush()
        proposal_id = proposal.id
    add_job(db, JobType.WRITE_PROPOSAL, {"proposal_id": proposal_id}, max_attempts=1)

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        raise ConnectionError("the Git server cannot be reached")

    make_runner(db, config, {JobType.WRITE_PROPOSAL: handler}).run_once()
    with db() as session:
        stored = session.get(Proposal, proposal_id)
        assert (stored.state, stored.revision) == ("apply_failed", 5)
        assert "cannot be reached" in stored.failure_reason


def test_a_finally_failed_regenerate_job_returns_its_proposal(db: sessionmaker[Session], config) -> None:
    from ariadne_doc_assistant.storage.models import Proposal
    with db.begin() as session:
        proposal = Proposal(target="customer-docs", document_path="guide/a.md", state="draft")
        session.add(proposal)
        session.flush()
        proposal_id = proposal.id
    payload = {"proposal_id": proposal_id, "back_to": "needs_context", "reason": "answer"}
    add_job(db, JobType.REGENERATE, payload, max_attempts=1)

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        raise ConnectionError("the model server cannot be reached")

    make_runner(db, config, {JobType.REGENERATE: handler}).run_once()
    with db() as session:
        stored = session.get(Proposal, proposal_id)
        assert stored.state == "needs_context"
        assert "cannot be reached" in stored.failure_reason


def test_a_finally_failed_prepare_proposal_job_keeps_the_draft_of_an_earlier_attempt(db: sessionmaker[Session], config) -> None:
    from ariadne_doc_assistant.storage.models import Proposal
    event_id = add_event(db)
    with db.begin() as session:
        proposal = Proposal(target="customer-docs", document_path="guide/a.md", failure_reason="the answer failed validation")
        session.add(proposal)
        session.flush()
        session.add(DocumentResult(change_event_id=event_id, target="customer-docs", document_path="guide/a.md",
                                   outcome="unprocessed", reason="the answer failed validation", proposal_id=proposal.id))
        proposal_id = proposal.id
    payload = {"change_event_id": event_id, "target": "customer-docs", "document_path": "guide/a.md", "new_section": False}
    add_job(db, JobType.PREPARE_PROPOSAL, payload, max_attempts=1)

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        raise ConnectionError("Git server unreachable")

    make_runner(db, config, {JobType.PREPARE_PROPOSAL: handler}).run_once()
    with db() as session:
        [result] = session.scalars(select(DocumentResult)).all()
        assert (result.outcome, result.proposal_id) == ("unprocessed", proposal_id)
        assert "Git server unreachable" in result.reason


def test_a_postponed_job_waits_without_counting_an_attempt(db: sessionmaker[Session], config) -> None:
    trigger_id = add_trigger(db)
    job_id = add_job(db, JobType.PREPARE_PROPOSAL, {"trigger_id": trigger_id})

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        session.get(Trigger, payload["trigger_id"]).reason = "half-done"
        raise Postpone("a shared section is being written")

    assert make_runner(db, config, {JobType.PREPARE_PROPOSAL: handler}).run_once() is True
    stored = job(db, job_id)
    assert stored.state == JobState.WAITING
    assert stored.attempts == 0
    assert stored.run_after == T0 + timedelta(seconds=45)
    with db() as session:
        assert session.get(Trigger, trigger_id).reason is None


# --- lanes and the renewal of the lease ------------------------------------


def ticking() -> Callable[[], datetime]:
    ticks = itertools.count()
    return lambda: T0 + timedelta(seconds=next(ticks))


def wait_until(condition: Callable[[], bool], seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def test_a_runner_of_a_lane_leaves_the_jobs_of_the_other_lane(db: sessionmaker[Session], config) -> None:
    job_id = add_job(db, JobType.PREPARE_PROPOSAL)
    ran = []
    runner = Runner(db, config, handlers={JobType.PREPARE_PROPOSAL: lambda s, p, c: ran.append(p)},
                    types=queue.LANES["git"], clock=lambda: T0)
    assert runner.run_once() is False
    assert ran == []
    assert job(db, job_id).state == JobState.WAITING


def test_the_lanes_of_the_worker_are_one_runner_per_lane(db: sessionmaker[Session], config) -> None:
    runners = lanes(db, config, handlers={})
    assert sorted(r.types for r in runners) == sorted(queue.LANES.values())


def test_the_lease_is_renewed_before_it_runs_out_by_default(db: sessionmaker[Session], config) -> None:
    assert 0 < Runner(db, config, handlers={}).renew_seconds < config.limits.job_lease_seconds


def test_the_lease_is_renewed_while_the_handler_runs(db: sessionmaker[Session], config) -> None:
    job_id = add_job(db, JobType.PREPARE_PROPOSAL)
    seen = {}

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        own = session.info["job_id"]
        session.add(ModelRequest(job_id=own, purpose="generate", model="m", settings={}, request={}))
        session.flush()  # the stored request refers to the job, as in step 6
        first = job(db, own).lease_until
        seen["renewed"] = wait_until(lambda: job(db, own).lease_until > first)

    runner = Runner(db, config, handlers={JobType.PREPARE_PROPOSAL: handler}, clock=ticking(), renew_seconds=0.05)
    assert runner.run_once() is True
    assert seen["renewed"] is True
    assert job(db, job_id).state == JobState.DONE


@pytest.mark.parametrize("outcome", ["done", "failed", "postponed"])
def test_the_renewal_stops_when_the_job_ends(db: sessionmaker[Session], config, outcome: str) -> None:
    job_id = add_job(db, JobType.PREPARE_PROPOSAL)
    threads = threading.active_count()

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        time.sleep(0.15)
        if outcome == "failed":
            raise RuntimeError("model unreachable")
        if outcome == "postponed":
            raise Postpone("a shared section is being written")

    runner = Runner(db, config, handlers={JobType.PREPARE_PROPOSAL: handler}, clock=ticking(), renew_seconds=0.05)
    runner.run_once()
    assert threading.active_count() == threads
    time.sleep(0.2)
    stored = job(db, job_id)
    assert stored.lease_until is None
    assert stored.state == {"done": JobState.DONE, "failed": JobState.WAITING, "postponed": JobState.WAITING}[outcome]


# --- the running step ------------------------------------------------------------


def step_of(db, job_id) -> tuple:
    stored = job(db, job_id)
    return stored.step, stored.step_note, stored.answer_attempt, stored.answer_attempts


def test_the_step_reported_by_the_handler_is_visible_while_the_job_runs(db: sessionmaker[Session], config) -> None:
    job_id = add_job(db, JobType.PREPARE_PROPOSAL)
    seen = []

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        progress.report(session, "load")
        seen.append(step_of(db, job_id))
        progress.report(session, "generate", note="answer_rejected", attempt=2, attempts=3)
        seen.append(step_of(db, job_id))

    make_runner(db, config, {JobType.PREPARE_PROPOSAL: handler}).run_once()
    assert seen == [("load", None, None, None), ("generate", "answer_rejected", 2, 3)]


@pytest.mark.parametrize("fails", [False, True])
def test_the_step_stays_after_the_job_ends(db: sessionmaker[Session], config, fails: bool) -> None:
    job_id = add_job(db, JobType.PREPARE_PROPOSAL, max_attempts=1)

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        progress.report(session, "check")
        if fails:
            raise RuntimeError("model unreachable")

    make_runner(db, config, {JobType.PREPARE_PROPOSAL: handler}).run_once()
    assert job(db, job_id).state == (JobState.FAILED if fails else JobState.DONE)
    assert step_of(db, job_id)[0] == "check"


def test_a_new_attempt_starts_without_a_step(db: sessionmaker[Session], config) -> None:
    job_id = add_job(db, JobType.PREPARE_PROPOSAL, max_attempts=2)
    seen = []

    def handler(session: Session, payload: dict, cfg: AriadneConfig) -> None:
        seen.append(step_of(db, job_id))
        progress.report(session, "generate", note="round_of_hints")
        if len(seen) == 1:
            raise RuntimeError("model unreachable")

    make_runner(db, config, {JobType.PREPARE_PROPOSAL: handler}).run_once()
    assert make_runner(db, config, {JobType.PREPARE_PROPOSAL: handler}, now=T0 + timedelta(minutes=5)).run_once()
    assert seen == [(None, None, None, None)] * 2


def test_a_step_reported_outside_the_runner_is_ignored(db: sessionmaker[Session]) -> None:
    with db.begin() as session:
        progress.report(session, "load")
