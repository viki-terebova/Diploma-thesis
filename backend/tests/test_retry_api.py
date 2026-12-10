"""Retry and cancel of what failed.

Requirements checked here:
- `POST /api/triggers/{code}/retry`: only a *failed* trigger; it waits again and a job *process trigger* is
  created with the serial key of its source; 202 with the job;
- `POST /api/changes/{code}/retry`: only an *unprocessed* change event that has key changes; step 4 runs again
  on the stored event in a job *resolve change*; the event is in progress again; 202;
- `POST /api/document-results/{id}/retry`: only an *unprocessed* document; a job *prepare proposal* again with
  the payload of its last job, so that it reuses the `draft` of the document; the draft is no longer failed;
  202;
- `POST /api/proposals/{code}/retry`: `apply_failed` -> `applying` with a job *write proposal* with the serial key
  of the target; a failed `draft` is prepared again as its document; 202; a replayed proposal is never written;
- `POST /api/proposals/{code}/cancel`: `apply_failed` -> `rejected` with *could not be written*, a failed `draft`
  -> `rejected` with *could not be prepared*, stored as a decision; 200 with the detail; the document of a
  cancelled draft no longer needs action;
- the proposal actions need the revision the reviewer saw (409 `revision_changed` with state and revision);
- a state that does not allow the action answers 409 `invalid_state` with the current state; an unknown item 404;
- no retry or cancel while a job of the same item waits or runs: 409, and no second job;
- every job gets the attempts of the configuration;
- after a retry the item leaves *Needs action* and is received, analysed, or written (10.5);
- the detail of a proposal names the kind of its failure, *failed* or *by hand*; a proposal card of the
  overview carries its revision, so that a retry from the overview can send it;
- a card of the overview and the detail of a change say whether their retry would be accepted (`retryable`),
  so that the screens offer Retry only then; a change with file changes only is retryable; a change
  without key changes and file changes, a replayed failed write, and an item
  whose job waits are not retryable.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.configuration import AriadneConfig, Limits, ModelConfig, SourceConfig, TargetConfig
from ariadne_doc_assistant.storage.enums import (
    ChangeOutcome,
    DocumentOutcome,
    JobState,
    JobType,
    ProposalState,
    ReasonKind,
    TriggerResult,
)
from ariadne_doc_assistant.storage.models import (
    ChangeEvent,
    Decision,
    DocumentResult,
    Job,
    FileChange,
    KeyChange,
    Proposal,
    ProposalChange,
    SourceRepository,
    Trigger,
)
from ariadne_doc_assistant.workflow.process_trigger import serial_key_of_source
from ariadne_doc_assistant.workflow.review import serial_key_of_target

A, B = "a" * 40, "b" * 40
SOURCE, TARGET = "payment-config", "customer-docs"


@pytest.fixture
def config(tmp_path: Path) -> AriadneConfig:
    return AriadneConfig(
        clones_dir=tmp_path,
        sources=[SourceConfig(name=SOURCE, url="u", branch="main", watched_files=["*.yaml"])],
        documentation_targets=[TargetConfig(name=TARGET, url="u", branch="main")],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
        limits=Limits(job_max_attempts=5),
    )


@pytest.fixture
def client(config, db: sessionmaker[Session]) -> TestClient:
    return TestClient(create_app(config, db))


class Store:
    def __init__(self, db: sessionmaker[Session]) -> None:
        self.db = db

    def _source(self, session: Session) -> uuid.UUID:
        return session.scalars(select(SourceRepository.id).where(SourceRepository.name == SOURCE)).one()

    def trigger(self, result: TriggerResult, reason: str | None = None) -> Trigger:
        change = self.change(ChangeOutcome.NO_KEY_CHANGE) if result == TriggerResult.PROCESSED else None
        with self.db.begin() as session:
            row = Trigger(source_repository_id=self._source(session), version=B, result=result.value, reason=reason,
                          change_event_id=None if change is None else change.id)
            session.add(row)
            session.flush()
            return row

    def change(self, outcome: ChangeOutcome | None, reason: str | None = None, kind: ReasonKind | None = None,
               keys: int = 1, files: int = 0) -> ChangeEvent:
        with self.db.begin() as session:
            row = ChangeEvent(source_repository_id=self._source(session), version_before=A, version_after=B,
                              description_masked="Give two weeks", outcome=None if outcome is None else outcome.value,
                              outcome_reason=reason, reason_kind=None if kind is None else kind.value)
            session.add(row)
            session.flush()
            session.add_all(KeyChange(change_event_id=row.id, position=i, file="payment.yaml",
                                      key_path=["payment", f"key{i}"], type="modified", old_value_masked="30",
                                      new_value_masked="60") for i in range(keys))
            session.add_all(FileChange(change_event_id=row.id, position=i, file=f"src/pay{i}.py",
                                       diff_masked="-a = 1", blocks_masked=[], snippets_masked=[]) for i in range(files))
            return row

    def proposal(self, change: ChangeEvent | None, state: ProposalState, failure: str | None = None,
                 replay: bool = False, path: str = "guide/payments.md") -> Proposal:
        with self.db.begin() as session:
            row = Proposal(target=TARGET, document_path=path, state=state.value, owner_team="team-b",
                           failure_reason=failure, revision=3, replay=replay)
            session.add(row)
            session.flush()
            if change is not None:
                session.add(ProposalChange(proposal_id=row.id, change_event_id=change.id))
            return row

    def document(self, change: ChangeEvent, outcome: DocumentOutcome | None, reason: str | None = None,
                 kind: ReasonKind | None = None, proposal: Proposal | None = None,
                 path: str = "guide/payments.md") -> DocumentResult:
        with self.db.begin() as session:
            row = DocumentResult(change_event_id=change.id, target=TARGET, document_path=path,
                                 outcome=None if outcome is None else outcome.value, reason=reason,
                                 reason_kind=None if kind is None else kind.value,
                                 proposal_id=None if proposal is None else proposal.id)
            session.add(row)
            session.flush()
            return row

    def job(self, type: JobType, state: JobState, **payload) -> Job:
        with self.db.begin() as session:
            row = Job(type=type.value, state=state.value, attempts=3 if state == JobState.FAILED else 0,
                      max_attempts=3, payload={k: v if isinstance(v, bool) else str(v) for k, v in payload.items()})
            session.add(row)
            session.flush()
            return row

    def failed_draft(self, kind: ReasonKind = ReasonKind.FAILED, **job) -> tuple[ChangeEvent, Proposal, DocumentResult]:
        change = self.change(ChangeOutcome.DOCUMENTS_PROCESSED)
        draft = self.proposal(change, ProposalState.DRAFT, failure="the answer failed validation 3 times")
        result = self.document(change, DocumentOutcome.UNPROCESSED, draft.failure_reason, kind, proposal=draft)
        self.job(JobType.PREPARE_PROPOSAL, JobState.DONE, change_event_id=change.id, target=TARGET,
                 document_path=result.document_path, new_section=False, **job)
        return change, draft, result

    def get(self, model, row_id):
        with self.db() as session:
            return session.get(model, row_id)

    def jobs(self) -> list[Job]:
        with self.db() as session:
            return list(session.scalars(select(Job).order_by(Job.id)))

    def new_jobs(self, before: list[Job]) -> list[Job]:
        known = {j.id for j in before}
        return [j for j in self.jobs() if j.id not in known]

    def decisions(self, proposal: Proposal) -> list[Decision]:
        with self.db() as session:
            return list(session.scalars(select(Decision).where(Decision.proposal_id == proposal.id)))


@pytest.fixture
def store(client, db) -> Store:
    return Store(db)


def lanes(client: TestClient) -> dict[str, set[uuid.UUID]]:
    body = client.get("/api/overview").json()
    return {lane["name"]: {uuid.UUID(c["id"]) for c in lane["cards"]} for lane in body["lanes"]}


def accepted(answer, job: Job) -> None:
    assert answer.status_code == 202
    assert answer.json() == {"job_id": str(job.id), "job_code": job.code}


def refused(answer, state: str | None) -> None:
    assert answer.status_code == 409
    assert (answer.json()["error"], answer.json()["state"]) == ("invalid_state", state)


# --- triggers --------------------------------------------------------------------------------------


def test_a_failed_trigger_waits_again_with_a_job_process_trigger(client, store, config) -> None:
    trigger = store.trigger(TriggerResult.FAILED, "the Git server did not answer")
    answer = client.post(f"/api/triggers/{trigger.code}/retry")
    [job] = store.jobs()
    accepted(answer, job)
    assert (job.type, job.payload, job.state) == ("process_trigger", {"trigger_id": str(trigger.id)}, "waiting")
    assert (job.serial_key, job.max_attempts) == (serial_key_of_source(SOURCE), config.limits.job_max_attempts)
    stored = store.get(Trigger, trigger.id)
    assert (stored.result, stored.reason) == ("waiting", None)


@pytest.mark.parametrize("result", [r for r in TriggerResult if r != TriggerResult.FAILED])
def test_only_a_failed_trigger_can_be_retried(client, store, result) -> None:
    trigger = store.trigger(result)
    refused(client.post(f"/api/triggers/{trigger.code}/retry"), result.value)
    assert store.jobs() == []
    assert store.get(Trigger, trigger.id).result == result.value


def test_retrying_an_unknown_trigger_is_not_found(client, store) -> None:
    assert client.post("/api/triggers/ARI-T999999/retry").status_code == 404


def test_a_retried_trigger_is_retried_only_once(client, store) -> None:
    trigger = store.trigger(TriggerResult.FAILED, "broken")
    client.post(f"/api/triggers/{trigger.code}/retry")
    assert client.post(f"/api/triggers/{trigger.code}/retry").status_code == 409
    assert len(store.jobs()) == 1


@pytest.mark.parametrize("state", [JobState.WAITING, JobState.TAKEN])
def test_a_trigger_whose_job_still_waits_or_runs_gets_no_second_job(client, store, state) -> None:
    trigger = store.trigger(TriggerResult.FAILED, "broken")
    store.job(JobType.PROCESS_TRIGGER, state, trigger_id=trigger.id)
    before = store.jobs()
    answer = client.post(f"/api/triggers/{trigger.code}/retry")
    assert answer.status_code == 409
    assert answer.json()["job_code"] == before[0].code
    assert store.new_jobs(before) == []
    assert store.get(Trigger, trigger.id).result == "failed"


def test_a_retried_trigger_leaves_needs_action_and_is_received(client, store) -> None:
    trigger = store.trigger(TriggerResult.FAILED, "broken")
    assert trigger.id in lanes(client)["needs_action"]
    client.post(f"/api/triggers/{trigger.code}/retry")
    found = lanes(client)
    assert trigger.id not in found["needs_action"]
    assert trigger.id in found["received"]


# --- change events ---------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", [ReasonKind.FAILED, ReasonKind.BY_HAND, None])
def test_an_unprocessed_change_runs_step_4_again(client, store, config, kind) -> None:
    change = store.change(ChangeOutcome.UNPROCESSED, "the model did not answer", kind)
    answer = client.post(f"/api/changes/{change.code}/retry")
    [job] = store.jobs()
    accepted(answer, job)
    assert (job.type, job.payload, job.state) == ("resolve_change", {"change_event_id": str(change.id)}, "waiting")
    assert (job.serial_key, job.max_attempts) == (serial_key_of_source(SOURCE), config.limits.job_max_attempts)
    detail = client.get(f"/api/changes/{change.code}").json()
    assert (detail["outcome"], detail["outcome_reason"], detail["reason_kind"]) == (None, None, None)
    assert detail["process"]["trunk"][3]["status"] == "waiting"


@pytest.mark.parametrize("outcome", [None, *(o for o in ChangeOutcome if o != ChangeOutcome.UNPROCESSED)])
def test_only_an_unprocessed_change_can_be_retried(client, store, outcome) -> None:
    change = store.change(outcome)
    refused(client.post(f"/api/changes/{change.code}/retry"), None if outcome is None else outcome.value)
    assert store.jobs() == []
    assert store.get(ChangeEvent, change.id).outcome == (None if outcome is None else outcome.value)


def test_an_unprocessed_change_without_key_changes_is_not_retried(client, store) -> None:
    change = store.change(ChangeOutcome.UNPROCESSED, "could not be read: payment.yaml", ReasonKind.FAILED, keys=0)
    refused(client.post(f"/api/changes/{change.code}/retry"), "unprocessed")
    assert store.jobs() == []
    assert store.get(ChangeEvent, change.id).outcome_reason == "could not be read: payment.yaml"


def test_retrying_an_unknown_change_is_not_found(client, store) -> None:
    assert client.post("/api/changes/ARI-C999999/retry").status_code == 404


def test_a_retried_change_is_retried_only_once(client, store) -> None:
    change = store.change(ChangeOutcome.UNPROCESSED, "the model did not answer", ReasonKind.FAILED)
    client.post(f"/api/changes/{change.code}/retry")
    assert client.post(f"/api/changes/{change.code}/retry").status_code == 409
    assert len(store.jobs()) == 1


@pytest.mark.parametrize("state", [JobState.WAITING, JobState.TAKEN])
def test_a_change_whose_job_still_waits_or_runs_gets_no_second_job(client, store, state) -> None:
    change = store.change(ChangeOutcome.UNPROCESSED, "the model did not answer", ReasonKind.FAILED)
    store.job(JobType.RESOLVE_CHANGE, state, change_event_id=change.id)
    before = store.jobs()
    answer = client.post(f"/api/changes/{change.code}/retry")
    assert answer.status_code == 409
    assert answer.json()["job_code"] == before[0].code
    assert store.new_jobs(before) == []
    assert store.get(ChangeEvent, change.id).outcome == "unprocessed"


def test_a_job_of_another_change_does_not_block_the_retry(client, store) -> None:
    other = store.change(None)
    store.job(JobType.RESOLVE_CHANGE, JobState.WAITING, change_event_id=other.id)
    change = store.change(ChangeOutcome.UNPROCESSED, "the model did not answer", ReasonKind.FAILED)
    assert client.post(f"/api/changes/{change.code}/retry").status_code == 202


def test_a_retried_change_leaves_needs_action_and_is_analysed(client, store) -> None:
    change = store.change(ChangeOutcome.UNPROCESSED, "the model did not answer", ReasonKind.FAILED)
    assert change.id in lanes(client)["needs_action"]
    client.post(f"/api/changes/{change.code}/retry")
    found = lanes(client)
    assert change.id not in found["needs_action"]
    assert change.id in found["analysing"]


# --- documents -------------------------------------------------------------------------------------


def test_an_unprocessed_document_is_prepared_again_with_its_draft(client, store, config) -> None:
    change, draft, result = store.failed_draft(model="m")
    before = store.jobs()
    answer = client.post(f"/api/document-results/{result.id}/retry")
    [job] = store.new_jobs(before)
    accepted(answer, job)
    assert (job.type, job.payload, job.state) == ("prepare_proposal", before[0].payload, "waiting")
    assert (job.serial_key, job.max_attempts) == (serial_key_of_source(SOURCE), config.limits.job_max_attempts)
    stored = store.get(DocumentResult, result.id)
    assert (stored.outcome, stored.reason, stored.reason_kind, stored.proposal_id) == (None, None, None, draft.id)
    proposal = store.get(Proposal, draft.id)
    assert (proposal.state, proposal.failure_reason, proposal.revision) == ("draft", None, draft.revision + 1)


def test_a_document_without_an_earlier_job_is_prepared_with_its_place(client, store) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    result = store.document(change, DocumentOutcome.UNPROCESSED, "invalid catalog", ReasonKind.FAILED)
    answer = client.post(f"/api/document-results/{result.id}/retry")
    [job] = store.jobs()
    accepted(answer, job)
    assert job.type == "prepare_proposal"
    assert job.payload | {"new_section": None} == {"change_event_id": str(change.id), "target": TARGET,
                                                   "document_path": result.document_path, "new_section": None}


def test_the_payload_comes_from_the_last_job_of_the_same_document(client, store) -> None:
    change, _, result = store.failed_draft()
    store.job(JobType.PREPARE_PROPOSAL, JobState.FAILED, change_event_id=change.id, target=TARGET,
              document_path=result.document_path, new_section=True)
    store.job(JobType.PREPARE_PROPOSAL, JobState.DONE, change_event_id=change.id, target=TARGET,
              document_path="guide/other.md", new_section=False)
    before = store.jobs()
    client.post(f"/api/document-results/{result.id}/retry")
    [job] = store.new_jobs(before)
    assert (job.payload["document_path"], job.payload["new_section"]) == (result.document_path, True)


@pytest.mark.parametrize("outcome", [None, DocumentOutcome.PROPOSAL, DocumentOutcome.NO_EDIT_NEEDED])
def test_only_an_unprocessed_document_can_be_retried(client, store, outcome) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    result = store.document(change, outcome)
    refused(client.post(f"/api/document-results/{result.id}/retry"), None if outcome is None else outcome.value)
    assert store.jobs() == []


def test_retrying_an_unknown_document_is_not_found(client, store) -> None:
    assert client.post(f"/api/document-results/{uuid.uuid4()}/retry").status_code == 404


@pytest.mark.parametrize("state", [JobState.WAITING, JobState.TAKEN])
def test_a_document_whose_job_still_waits_or_runs_gets_no_second_job(client, store, state) -> None:
    change, draft, result = store.failed_draft()
    store.job(JobType.PREPARE_PROPOSAL, state, change_event_id=change.id, target=TARGET,
              document_path=result.document_path, new_section=False)
    before = store.jobs()
    answer = client.post(f"/api/document-results/{result.id}/retry")
    assert answer.status_code == 409
    assert answer.json()["job_code"] == before[-1].code
    assert store.new_jobs(before) == []
    assert store.get(DocumentResult, result.id).outcome == "unprocessed"
    assert store.get(Proposal, draft.id).failure_reason == draft.failure_reason


def test_a_job_of_another_document_of_the_change_does_not_block_the_retry(client, store) -> None:
    change, _, result = store.failed_draft()
    store.job(JobType.PREPARE_PROPOSAL, JobState.WAITING, change_event_id=change.id, target=TARGET,
              document_path="guide/other.md", new_section=False)
    assert client.post(f"/api/document-results/{result.id}/retry").status_code == 202


def test_a_retried_document_leaves_needs_action_and_its_change_is_analysed(client, store) -> None:
    change, _, result = store.failed_draft()
    assert result.id in lanes(client)["needs_action"]
    client.post(f"/api/document-results/{result.id}/retry")
    found = lanes(client)
    assert result.id not in found["needs_action"]
    assert change.id in found["analysing"]


# --- retrying a proposal ---------------------------------------------------------------------------


def test_a_failed_write_is_written_again(client, store, config) -> None:
    proposal = store.proposal(None, ProposalState.APPLY_FAILED, failure="the Git server did not answer")
    answer = client.post(f"/api/proposals/{proposal.code}/retry", json={"revision": 3})
    [job] = store.jobs()
    accepted(answer, job)
    assert (job.type, job.payload, job.state) == ("write_proposal", {"proposal_id": str(proposal.id)}, "waiting")
    assert (job.serial_key, job.max_attempts) == (serial_key_of_target(TARGET), config.limits.job_max_attempts)
    stored = store.get(Proposal, proposal.id)
    assert (stored.state, stored.failure_reason, stored.revision) == ("applying", None, 4)
    assert store.decisions(proposal) == []


def test_a_failed_draft_is_prepared_again(client, store) -> None:
    change, draft, result = store.failed_draft()
    before = store.jobs()
    answer = client.post(f"/api/proposals/{draft.code}/retry", json={"revision": 3})
    [job] = store.new_jobs(before)
    accepted(answer, job)
    assert (job.type, job.payload) == ("prepare_proposal", before[0].payload)
    stored = store.get(Proposal, draft.id)
    assert (stored.state, stored.failure_reason, stored.revision) == ("draft", None, 4)
    assert store.get(DocumentResult, result.id).outcome is None


REFUSED = [ProposalState.READY_FOR_REVIEW, ProposalState.NEEDS_CONTEXT, ProposalState.APPLYING,
           ProposalState.ACCEPTED, ProposalState.REJECTED, ProposalState.OUTDATED, ProposalState.SUPERSEDED,
           ProposalState.NOT_NEEDED, ProposalState.DRAFT]


@pytest.mark.parametrize("action", ["retry", "cancel"])
@pytest.mark.parametrize("state", REFUSED)
def test_retry_and_cancel_need_a_failed_write_or_a_failed_draft(client, store, action, state) -> None:
    proposal = store.proposal(None, state)
    answer = client.post(f"/api/proposals/{proposal.code}/{action}", json={"revision": 3})
    refused(answer, state.value)
    assert answer.json()["revision"] == 3
    stored = store.get(Proposal, proposal.id)
    assert (stored.state, stored.revision) == (state.value, 3)
    assert store.jobs() == []
    assert store.decisions(proposal) == []


@pytest.mark.parametrize("action", ["retry", "cancel"])
@pytest.mark.parametrize("failed", ["write", "draft"])
def test_another_revision_is_a_conflict_and_changes_nothing(client, store, action, failed) -> None:
    if failed == "write":
        proposal = store.proposal(None, ProposalState.APPLY_FAILED, failure="push failed")
    else:
        _, proposal, _ = store.failed_draft()
    before = store.jobs()
    answer = client.post(f"/api/proposals/{proposal.code}/{action}", json={"revision": 2})
    assert answer.status_code == 409
    body = answer.json()
    assert (body["error"], body["state"], body["revision"]) == ("revision_changed", proposal.state, 3)
    stored = store.get(Proposal, proposal.id)
    assert (stored.state, stored.revision, stored.failure_reason) == (proposal.state, 3, proposal.failure_reason)
    assert store.new_jobs(before) == []
    assert store.decisions(proposal) == []


def test_a_replayed_proposal_is_never_written_again(client, store) -> None:
    proposal = store.proposal(None, ProposalState.APPLY_FAILED, failure="a replayed proposal is never written",
                              replay=True)
    refused(client.post(f"/api/proposals/{proposal.code}/retry", json={"revision": 3}), "apply_failed")
    assert store.jobs() == []


@pytest.mark.parametrize("action", ["retry", "cancel"])
def test_retry_and_cancel_of_an_unknown_proposal_are_not_found(client, store, action) -> None:
    assert client.post(f"/api/proposals/ARI-P999999/{action}", json={"revision": 1}).status_code == 404


@pytest.mark.parametrize("action", ["retry", "cancel"])
def test_a_failed_write_whose_job_still_waits_gets_no_second_job(client, store, action) -> None:
    proposal = store.proposal(None, ProposalState.APPLY_FAILED, failure="push failed")
    store.job(JobType.WRITE_PROPOSAL, JobState.WAITING, proposal_id=proposal.id)
    before = store.jobs()
    answer = client.post(f"/api/proposals/{proposal.code}/{action}", json={"revision": 3})
    assert answer.status_code == 409
    assert answer.json()["job_code"] == before[0].code
    assert store.new_jobs(before) == []
    assert store.get(Proposal, proposal.id).state == "apply_failed"


@pytest.mark.parametrize("action", ["retry", "cancel"])
def test_a_failed_draft_whose_job_still_runs_gets_no_second_job(client, store, action) -> None:
    change, draft, result = store.failed_draft()
    store.job(JobType.PREPARE_PROPOSAL, JobState.TAKEN, change_event_id=change.id, target=TARGET,
              document_path=result.document_path, new_section=False)
    before = store.jobs()
    answer = client.post(f"/api/proposals/{draft.code}/{action}", json={"revision": 3})
    assert answer.status_code == 409
    assert store.new_jobs(before) == []
    stored = store.get(Proposal, draft.id)
    assert (stored.state, stored.failure_reason) == ("draft", draft.failure_reason)


@pytest.mark.parametrize("action", ["retry", "cancel"])
def test_a_draft_that_is_prepared_again_is_no_longer_failed(client, store, action) -> None:
    _, draft, result = store.failed_draft()
    client.post(f"/api/document-results/{result.id}/retry")
    before = store.jobs()
    refused(client.post(f"/api/proposals/{draft.code}/{action}", json={"revision": 4}), "draft")
    assert store.new_jobs(before) == []
    assert store.get(Proposal, draft.id).state == "draft"


def test_a_retried_write_leaves_needs_action_and_is_being_written(client, store) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    proposal = store.proposal(change, ProposalState.APPLY_FAILED, failure="push failed")
    assert proposal.id in lanes(client)["needs_action"]
    client.post(f"/api/proposals/{proposal.code}/retry", json={"revision": 3})
    found = lanes(client)
    assert proposal.id not in found["needs_action"]
    assert proposal.id in found["being_written"]


# --- cancelling a proposal -------------------------------------------------------------------------


def test_a_failed_write_is_cancelled_as_could_not_be_written(client, store) -> None:
    proposal = store.proposal(None, ProposalState.APPLY_FAILED, failure="push failed")
    answer = client.post(f"/api/proposals/{proposal.code}/cancel", json={"revision": 3})
    assert answer.status_code == 200
    assert (answer.json()["code"], answer.json()["state"], answer.json()["revision"]) == (proposal.code, "rejected", 4)
    [decision] = store.decisions(proposal)
    assert (decision.action, decision.reason, decision.comment) == ("reject", "could_not_be_written", None)
    assert store.jobs() == []


def test_a_failed_draft_is_cancelled_as_could_not_be_prepared(client, store) -> None:
    _, draft, _ = store.failed_draft(ReasonKind.BY_HAND)
    before = store.jobs()
    answer = client.post(f"/api/proposals/{draft.code}/cancel", json={"revision": 3})
    assert answer.status_code == 200
    assert (answer.json()["state"], answer.json()["revision"]) == ("rejected", 4)
    [decision] = store.decisions(draft)
    assert (decision.action, decision.reason) == ("reject", "could_not_be_prepared")
    assert store.new_jobs(before) == []


def test_a_replayed_failed_write_can_be_cancelled(client, store) -> None:
    proposal = store.proposal(None, ProposalState.APPLY_FAILED, failure="a replayed proposal is never written",
                              replay=True)
    assert client.post(f"/api/proposals/{proposal.code}/cancel", json={"revision": 3}).status_code == 200
    assert store.get(Proposal, proposal.id).state == "rejected"


def test_the_document_of_a_cancelled_draft_no_longer_needs_action(client, store) -> None:
    change, draft, result = store.failed_draft(ReasonKind.BY_HAND)
    assert result.id in lanes(client)["needs_action"]
    client.post(f"/api/proposals/{draft.code}/cancel", json={"revision": 3})
    found = lanes(client)
    assert result.id not in found["needs_action"]
    assert change.id not in found["needs_action"]
    assert draft.id in found["done"]
    assert client.post(f"/api/document-results/{result.id}/retry").status_code == 409


def test_a_cancelled_write_is_done(client, store) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    proposal = store.proposal(change, ProposalState.APPLY_FAILED, failure="push failed")
    client.post(f"/api/proposals/{proposal.code}/cancel", json={"revision": 3})
    found = lanes(client)
    assert proposal.id not in found["needs_action"]
    assert proposal.id in found["done"]


# --- what the screens need -------------------------------------------------------------------------


def test_the_detail_names_the_kind_of_the_failure(client, store) -> None:
    write = store.proposal(None, ProposalState.APPLY_FAILED, failure="push failed")
    outdated = store.proposal(None, ProposalState.OUTDATED, failure="edited outside", path="b.md")
    ready = store.proposal(None, ProposalState.READY_FOR_REVIEW, path="c.md")
    _, failed, _ = store.failed_draft()
    _, by_hand, _ = store.failed_draft(ReasonKind.BY_HAND)
    _, again, result = store.failed_draft()
    client.post(f"/api/document-results/{result.id}/retry")
    kind = {p.code: client.get(f"/api/proposals/{p.code}").json()["failure_kind"]
            for p in (write, outdated, ready, failed, by_hand, again)}
    assert kind == {write.code: "failed", outdated.code: "by_hand", ready.code: None, failed.code: "failed",
                    by_hand.code: "by_hand", again.code: None}


def test_a_proposal_card_of_the_overview_carries_its_revision(client, store) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    proposal = store.proposal(change, ProposalState.APPLY_FAILED, failure="push failed")
    cards = [c for lane in client.get("/api/overview").json()["lanes"] for c in lane["cards"]]
    [card] = [c for c in cards if c["kind"] == "proposal"]
    assert card["revision"] == 3
    assert client.post(f"/api/proposals/{proposal.code}/retry", json={"revision": card["revision"]}).status_code == 202


def card_of(client: TestClient, item_id: uuid.UUID) -> dict:
    cards = [c for lane in client.get("/api/overview").json()["lanes"] for c in lane["cards"]]
    [card] = [c for c in cards if c["id"] == str(item_id)]
    return card


def retry_from(client: TestClient, card: dict) -> int:
    path = {"trigger": f"/api/triggers/{card['code']}/retry", "change": f"/api/changes/{card['code']}/retry",
            "document": f"/api/document-results/{card['id']}/retry",
            "proposal": f"/api/proposals/{card['code']}/retry"}[card["kind"]]
    return client.post(path, json={"revision": card["revision"]}).status_code


def _running_change(store: Store):
    change = store.change(ChangeOutcome.UNPROCESSED, "the model did not answer", ReasonKind.FAILED)
    store.job(JobType.RESOLVE_CHANGE, JobState.WAITING, change_event_id=change.id)
    return change


CARDS = {
    "failed trigger": (lambda s: s.trigger(TriggerResult.FAILED, "broken"), True),
    "failed change": (lambda s: s.change(ChangeOutcome.UNPROCESSED, "the model did not answer", ReasonKind.FAILED), True),
    "change with an unreadable file": (lambda s: s.change(ChangeOutcome.UNPROCESSED, "could not be read: payment.yaml",
                                                          ReasonKind.FAILED, keys=0), False),
    "failed change with file changes only": (lambda s: s.change(ChangeOutcome.UNPROCESSED, "the model did not answer",
                                                                ReasonKind.FAILED, keys=0, files=1), True),
    "change whose job waits": (_running_change, False),
    "failed document": (lambda s: s.failed_draft()[2], True),
    "failed write": (lambda s: s.proposal(s.change(ChangeOutcome.DOCUMENTS_PROCESSED), ProposalState.APPLY_FAILED,
                                          failure="push failed"), True),
    "failed write of a replay": (lambda s: s.proposal(s.change(ChangeOutcome.DOCUMENTS_PROCESSED),
                                                      ProposalState.APPLY_FAILED, failure="never written",
                                                      replay=True), False),
    "outdated proposal": (lambda s: s.proposal(s.change(ChangeOutcome.DOCUMENTS_PROCESSED), ProposalState.OUTDATED,
                                               failure="edited outside"), False),
}


@pytest.mark.parametrize("item, expected", CARDS.values(), ids=CARDS.keys())
def test_a_card_says_whether_its_retry_would_be_accepted(client, store, item, expected) -> None:
    card = card_of(client, item(store).id)
    assert (card["retryable"], retry_from(client, card) == 202) == (expected, expected)


DETAILS = {
    "failed": (dict(outcome=ChangeOutcome.UNPROCESSED, reason="the model did not answer", kind=ReasonKind.FAILED), True),
    "unreadable file": (dict(outcome=ChangeOutcome.UNPROCESSED, reason="could not be read: payment.yaml",
                             kind=ReasonKind.FAILED, keys=0), False),
    "file changes only": (dict(outcome=ChangeOutcome.UNPROCESSED, reason="the model did not answer",
                               kind=ReasonKind.FAILED, keys=0, files=1), True),
    "processed": (dict(outcome=ChangeOutcome.DOCUMENTS_PROCESSED), False),
    "in progress": (dict(outcome=None), False),
}


@pytest.mark.parametrize("change, expected", DETAILS.values(), ids=DETAILS.keys())
def test_the_change_detail_says_whether_its_retry_would_be_accepted(client, store, change, expected) -> None:
    code = store.change(**change).code
    retryable = client.get(f"/api/changes/{code}").json()["retryable"]
    assert (retryable, client.post(f"/api/changes/{code}/retry").status_code == 202) == (expected, expected)


def test_the_change_detail_of_a_change_whose_job_waits_is_not_retryable(client, store) -> None:
    code = _running_change(store).code
    assert client.get(f"/api/changes/{code}").json()["retryable"] is False
    assert client.post(f"/api/changes/{code}/retry").status_code == 409
