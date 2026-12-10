"""The worker's loop: take a job, run its handler, record the result.

- A job is taken in its own short transaction, which is committed at once, so that other workers see it
  as taken.
- The handler runs in a second transaction, which also marks the job done. The job is therefore done
  exactly when its work is committed. After a crash in between, the lease expires and the job runs again,
  so every handler must be safe to repeat.
- A handler that must wait raises `Postpone`: its work is rolled back, and the job returns to the queue
  after `postpone_seconds` without counting an attempt.
- When the handler raises, its work is rolled back and the failure is recorded in a third transaction:
  the job is retried after a delay or failed after its attempts. A job that finally fails may update the
  object it worked on, e.g. its trigger.
- While the handler runs, a thread renews the lease in its own short transaction, so that a long model
  call is not taken by another worker.
- The step a handler reports is written the same way, so that it is seen while the job runs. It stays after
  the job ends, and a new attempt starts without it.
- The worker runs one runner per lane, each in its own thread, so that jobs of the lane *git* never wait
  for the model, and the model gets one request at a time.
"""

from __future__ import annotations

import uuid

import logging
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.configuration import AriadneConfig, ConfigError
from ariadne_doc_assistant.jobs import progress, queue
from ariadne_doc_assistant.storage.enums import JobState, JobType, TriggerResult
from ariadne_doc_assistant.storage.models import Job, Trigger
from ariadne_doc_assistant.workflow.prepare_proposal import fail_document
from ariadne_doc_assistant.workflow.regenerate import fail_regeneration
from ariadne_doc_assistant.workflow.resolve_change import fail_change_event
from ariadne_doc_assistant.workflow.write_proposal import fail_write

log = logging.getLogger(__name__)

Handler = Callable[[Session, dict[str, Any], AriadneConfig], None]


def _fail_trigger(session: Session, payload: dict[str, Any], error: str) -> None:
    trigger = session.get(Trigger, queue.reference(payload, "trigger_id"), with_for_update=True)
    if trigger is not None and trigger.result == TriggerResult.WAITING:
        trigger.result = TriggerResult.FAILED.value
        trigger.reason = error


ON_FINAL_FAILURE: dict[JobType, Callable[[Session, dict[str, Any], str], None]] = {
    JobType.PROCESS_TRIGGER: _fail_trigger,
    JobType.RESOLVE_CHANGE: fail_change_event,
    JobType.PREPARE_PROPOSAL: fail_document,
    JobType.PROCESS_AGAIN: fail_document,
    JobType.REGENERATE: fail_regeneration,
    JobType.WRITE_PROPOSAL: fail_write,
}


class Runner:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        config: AriadneConfig,
        handlers: Mapping[JobType, Handler],
        retry_delay_seconds: int = 30,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        types: frozenset[JobType] | None = None,
        renew_seconds: float | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.config = config
        self.handlers = dict(handlers)
        self.retry_delay_seconds = retry_delay_seconds
        self.clock = clock
        self.types = types
        self.renew_seconds = renew_seconds if renew_seconds is not None else config.limits.job_lease_seconds / 3

    def _renew_until(self, job_id: uuid.UUID, stop: threading.Event) -> None:
        lease = self.config.limits.job_lease_seconds
        while not stop.wait(self.renew_seconds):
            try:
                with self.session_factory.begin() as session:
                    queue.renew(session, session.get(Job, job_id), lease_seconds=lease, now=self.clock())
            except queue.JobStateError:
                return
            except Exception as error:  # the next renewal tries again
                log.warning("the lease of job %s was not renewed: %s", job_id, error)

    def _write_step(self, job_id: uuid.UUID, step: str, note: str | None, attempt: int | None,
                    attempts: int | None) -> None:
        try:
            with self.session_factory.begin() as session:
                session.execute(update(Job).where(Job.id == job_id).values(
                    step=step, step_note=note, answer_attempt=attempt, answer_attempts=attempts))
        except Exception as error:  # the step is only shown; the job goes on
            log.warning("the step of job %s was not written: %s", job_id, error)

    @contextmanager
    def _renewing(self, job_id: uuid.UUID) -> Iterator[None]:
        stop = threading.Event()
        thread = threading.Thread(target=self._renew_until, args=(job_id, stop), name=f"renew-job-{job_id}", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    def run_once(self) -> bool:
        """Run at most one job; return whether a job was taken."""
        limits = self.config.limits
        with self.session_factory.begin() as session:
            queue.expire_leases(session, max_returns=limits.job_max_returns, now=self.clock())
            job = queue.claim(session, lease_seconds=limits.job_lease_seconds, types=self.types, now=self.clock())
            if job is None:
                return False
            job_id, code, job_type, payload = job.id, job.code, JobType(job.type), dict(job.payload)

        handler = self.handlers.get(job_type)
        try:
            if handler is None:
                raise LookupError(f"no handler for jobs of type {job_type.value}")
            with self._renewing(job_id), self.session_factory.begin() as session:
                session.info["job_id"] = job_id
                progress.listen(session, lambda *step: self._write_step(job_id, *step))
                handler(session, payload, self.config)
                queue.complete(session, session.get(Job, job_id), now=self.clock())
        except queue.Postpone as reason:
            log.info("job %s (%s) postponed: %s", code, job_type.value, reason)
            with self.session_factory.begin() as session:
                queue.postpone(session, session.get(Job, job_id), delay_seconds=limits.postpone_seconds, now=self.clock())
        except Exception as error:  # every failure is recorded, never lost
            message = f"{type(error).__name__}: {error}"
            log.warning("job %s (%s) failed: %s", code, job_type.value, message)
            with self.session_factory.begin() as session:
                stored = session.get(Job, job_id)
                queue.fail(
                    session,
                    stored,
                    message,
                    retry_delay_seconds=self.retry_delay_seconds,
                    permanent=handler is None or isinstance(error, ConfigError),  # another attempt would fail the same way
                    now=self.clock(),
                )
                if stored.state == JobState.FAILED and job_type in ON_FINAL_FAILURE:
                    ON_FINAL_FAILURE[job_type](session, payload, message)
        return True

    def run_forever(self, idle_seconds: float = 1.0) -> None:  # pragma: no cover - the loop of the process
        while True:
            if not self.run_once():
                time.sleep(idle_seconds)


def lanes(session_factory: sessionmaker[Session], config: AriadneConfig, handlers: Mapping[JobType, Handler]) -> list[Runner]:
    """One runner per lane of the queue."""
    return [Runner(session_factory, config, handlers, types=types) for types in queue.LANES.values()]


def run_lanes(runners: list[Runner], idle_seconds: float = 1.0) -> None:  # pragma: no cover - the loop of the process
    threads = [threading.Thread(target=r.run_forever, args=(idle_seconds,), name=f"lane-{i}", daemon=True)
               for i, r in enumerate(runners)]
    for thread in threads:
        thread.start()
    while all(thread.is_alive() for thread in threads):
        time.sleep(idle_seconds)
    raise RuntimeError("a lane of the worker stopped; see the log")
