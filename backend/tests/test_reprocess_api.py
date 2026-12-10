"""Processing an outdated proposal again.

Requirements checked here:
- `POST /api/proposals/{code}/reprocess` with the revision: only an `outdated` proposal; 202 with a job *process
  again* for its document and its newest change event, with the serial key of the source and the attempts of the
  configuration; the job carries the proposal and whether its document got a new section;
- the outdated proposal stays final, `outdated`, and its revision increases; its document is in progress again;
- another revision is a conflict, another state answers 409 `invalid_state`, an unknown proposal 404, and a proposal
  without a change event cannot be processed again;
- no second job while the job waits or runs (409 `job_active` with its code); a proposal that was processed again
  is not processed again;
- after the action the proposal leaves *Needs action* and its change is analysed; once its new proposal exists, it is
  done; the detail says whether it was processed again; the line of the change shows the job on the steps of the
  document;
- when the job fails for the last time, the document is unprocessed and its retry creates the job *process again*
  once more.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from ariadne_doc_assistant.jobs.runner import Runner
from ariadne_doc_assistant.storage.enums import ChangeOutcome, DocumentOutcome, JobState, JobType, ProposalState
from ariadne_doc_assistant.storage.models import DocumentResult, Job, Proposal, ProposalChange
from ariadne_doc_assistant.workflow.process_trigger import serial_key_of_source
from tests.test_retry_api import SOURCE, TARGET, Store, accepted, lanes, refused
from tests.test_retry_api import client, config, store  # noqa: F401  (fixtures)

PATH = "guide/payments.md"


def outdated(store: Store, new_section: bool = False):
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    proposal = store.proposal(change, ProposalState.OUTDATED, failure="edited outside Ariadne: Payment time limit was changed")
    result = store.document(change, DocumentOutcome.PROPOSAL, proposal=proposal)
    store.job(JobType.PREPARE_PROPOSAL, JobState.DONE, change_event_id=change.id, target=TARGET, document_path=PATH,
              new_section=new_section)
    return change, proposal, result


def reprocess(client, proposal: Proposal, revision: int = 3):
    return client.post(f"/api/proposals/{proposal.code}/reprocess", json={"revision": revision})


def test_an_outdated_proposal_is_processed_again_for_its_document(client, store, config) -> None:
    change, proposal, result = outdated(store)
    before = store.jobs()
    answer = reprocess(client, proposal)
    [job] = store.new_jobs(before)
    accepted(answer, job)
    assert (job.type, job.state) == ("process_again", "waiting")
    assert job.payload == {"proposal_id": str(proposal.id), "change_event_id": str(change.id), "target": TARGET,
                           "document_path": PATH, "new_section": False}
    assert (job.serial_key, job.max_attempts) == (serial_key_of_source(SOURCE), config.limits.job_max_attempts)
    stored = store.get(Proposal, proposal.id)
    assert (stored.state, stored.revision, stored.failure_reason) == ("outdated", 4, proposal.failure_reason)
    assert store.decisions(proposal) == []
    document = store.get(DocumentResult, result.id)
    assert (document.outcome, document.proposal_id) == (None, proposal.id)


def test_a_new_section_is_prepared_again_as_a_new_section(client, store) -> None:
    _, proposal, _ = outdated(store, new_section=True)
    before = store.jobs()
    reprocess(client, proposal)
    [job] = store.new_jobs(before)
    assert job.payload["new_section"] is True


def test_the_newest_change_event_of_the_proposal_is_processed_again(client, store, db) -> None:
    older = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    newer, proposal, result = outdated(store)
    with db.begin() as session:
        session.add(ProposalChange(proposal_id=proposal.id, change_event_id=older.id))
    before = store.jobs()
    reprocess(client, proposal)
    [job] = store.new_jobs(before)
    assert job.payload["change_event_id"] == str(newer.id)
    assert store.get(DocumentResult, result.id).outcome is None


@pytest.mark.parametrize("state", [s for s in ProposalState if s != ProposalState.OUTDATED])
def test_only_an_outdated_proposal_can_be_processed_again(client, store, state) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    proposal = store.proposal(change, state)
    answer = reprocess(client, proposal)
    refused(answer, state.value)
    assert answer.json()["revision"] == 3
    assert store.get(Proposal, proposal.id).revision == 3
    assert store.jobs() == []


def test_another_revision_is_a_conflict_and_changes_nothing(client, store) -> None:
    _, proposal, result = outdated(store)
    before = store.jobs()
    answer = reprocess(client, proposal, revision=2)
    assert answer.status_code == 409
    assert (answer.json()["error"], answer.json()["state"], answer.json()["revision"]) == ("revision_changed", "outdated", 3)
    assert store.get(Proposal, proposal.id).revision == 3
    assert store.get(DocumentResult, result.id).outcome == "proposal"
    assert store.new_jobs(before) == []


def test_processing_an_unknown_proposal_again_is_not_found(client, store) -> None:
    assert client.post("/api/proposals/ARI-P999999/reprocess", json={"revision": 1}).status_code == 404


def test_a_proposal_without_a_change_event_is_not_processed_again(client, store) -> None:
    proposal = store.proposal(None, ProposalState.OUTDATED, failure="edited outside")
    refused(reprocess(client, proposal), "outdated")
    assert store.jobs() == []


@pytest.mark.parametrize("state", [JobState.WAITING, JobState.TAKEN])
def test_no_second_job_while_the_first_waits_or_runs(client, store, state) -> None:
    change, proposal, result = outdated(store)
    store.job(JobType.PROCESS_AGAIN, state, proposal_id=proposal.id, change_event_id=change.id, target=TARGET,
              document_path=PATH, new_section=False)
    before = store.jobs()
    answer = reprocess(client, proposal)
    assert answer.status_code == 409
    assert (answer.json()["error"], answer.json()["job_code"]) == ("job_active", before[-1].code)
    assert store.new_jobs(before) == []
    assert store.get(Proposal, proposal.id).revision == 3


def test_a_proposal_is_processed_again_only_once(client, store) -> None:
    _, proposal, _ = outdated(store)
    reprocess(client, proposal)
    before = store.jobs()
    assert reprocess(client, proposal, revision=4).status_code == 409
    assert store.new_jobs(before) == []


def test_a_proposal_with_its_new_proposal_is_not_processed_again(client, store, db) -> None:
    change, proposal, result = outdated(store)
    newer = store.proposal(change, ProposalState.READY_FOR_REVIEW)
    with db.begin() as session:
        session.get(Proposal, proposal.id).superseded_by_id = newer.id
        session.get(DocumentResult, result.id).proposal_id = newer.id
    before = store.jobs()
    refused(reprocess(client, proposal), "outdated")
    assert store.new_jobs(before) == []


def test_a_proposal_processed_again_leaves_needs_action_and_its_change_is_analysed(client, store) -> None:
    change, proposal, _ = outdated(store)
    assert proposal.id in lanes(client)["needs_action"]
    reprocess(client, proposal)
    found = lanes(client)
    assert proposal.id not in found["needs_action"]
    assert change.id in found["analysing"]


def test_a_proposal_with_its_new_proposal_is_done(client, store, db) -> None:
    change, proposal, result = outdated(store)
    newer = store.proposal(change, ProposalState.READY_FOR_REVIEW)
    with db.begin() as session:
        session.get(Proposal, proposal.id).superseded_by_id = newer.id
        session.get(DocumentResult, result.id).proposal_id = newer.id
    found = lanes(client)
    assert proposal.id not in found["needs_action"]
    assert proposal.id in found["done"]
    assert newer.id in found["to_review"]


def test_the_detail_says_whether_the_proposal_was_processed_again(client, store) -> None:
    _, proposal, _ = outdated(store)
    assert client.get(f"/api/proposals/{proposal.code}").json()["reprocessed"] is False
    reprocess(client, proposal)
    detail = client.get(f"/api/proposals/{proposal.code}").json()
    assert (detail["reprocessed"], detail["state"], detail["revision"]) == (True, "outdated", 4)


def test_a_superseded_proposal_is_not_processed_again(client, store, db) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    proposal = store.proposal(change, ProposalState.SUPERSEDED)
    newer = store.proposal(change, ProposalState.READY_FOR_REVIEW)
    with db.begin() as session:
        session.get(Proposal, proposal.id).superseded_by_id = newer.id
    assert client.get(f"/api/proposals/{proposal.code}").json()["reprocessed"] is False


def test_an_outdated_proposal_processed_again_long_ago_is_in_no_lane(client, store, db) -> None:
    change, proposal, result = outdated(store)
    newer = store.proposal(change, ProposalState.READY_FOR_REVIEW)
    with db.begin() as session:
        old = session.get(Proposal, proposal.id)
        old.superseded_by_id = newer.id
        old.updated_at = datetime.now(UTC) - timedelta(days=30)
        session.get(DocumentResult, result.id).proposal_id = newer.id
    assert all(proposal.id not in cards for cards in lanes(client).values())


def test_a_document_named_by_a_reviewer_stays_named_when_it_is_processed_again(client, store) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    proposal = store.proposal(change, ProposalState.OUTDATED, failure="edited outside")
    store.document(change, DocumentOutcome.PROPOSAL, proposal=proposal)
    named_in = str(uuid.uuid7())
    store.job(JobType.PREPARE_PROPOSAL, JobState.DONE, change_event_id=change.id, target=TARGET, document_path=PATH,
              new_section=True, named_in=named_in)
    before = store.jobs()
    reprocess(client, proposal)
    [job] = store.new_jobs(before)
    assert (job.payload["new_section"], job.payload["named_in"]) == (True, named_in)


def test_the_line_shows_the_job_on_the_steps_of_the_document(client, store) -> None:
    change, proposal, _ = outdated(store)
    before = store.jobs()
    reprocess(client, proposal)
    [job] = store.new_jobs(before)
    [branch] = client.get(f"/api/changes/{change.code}").json()["process"]["branches"]
    assert branch["document_path"] == PATH
    prepared = [s for s in branch["steps"] if s["step"] in (5, 6, 7, 8)]
    assert [(s["status"], s["waiting_for"]) for s in prepared] == [("waiting", "job_queued")] + [("not_yet", None)] * 3
    assert all(str(job.id) in s["job_ids"] for s in prepared)


def test_a_job_that_fails_for_the_last_time_leaves_the_document_to_be_retried(client, store, config, db) -> None:
    _, proposal, result = outdated(store)
    before = store.jobs()
    reprocess(client, proposal)
    [job] = store.new_jobs(before)
    with db.begin() as session:
        session.get(Job, job.id).max_attempts = 1

    def broken(session, payload, cfg) -> None:
        raise ConnectionError("the model server cannot be reached")

    assert Runner(db, config, {JobType.PROCESS_AGAIN: broken}).run_once()
    document = store.get(DocumentResult, result.id)
    assert (document.outcome, document.reason_kind) == ("unprocessed", "failed")
    assert "cannot be reached" in document.reason
    assert store.get(Proposal, proposal.id).state == "outdated"
    assert result.id in lanes(client)["needs_action"]
    assert proposal.id not in lanes(client)["needs_action"]

    before = store.jobs()
    assert client.post(f"/api/document-results/{result.id}/retry").status_code == 202
    [again] = store.new_jobs(before)
    assert (again.type, again.payload) == ("process_again", job.payload)


def test_jobs_of_another_proposal_do_not_block_the_action(client, store) -> None:
    _, proposal, _ = outdated(store)
    store.job(JobType.PROCESS_AGAIN, JobState.WAITING, proposal_id=uuid.uuid7())
    assert reprocess(client, proposal).status_code == 202


def test_every_job_of_the_proposal_is_listed_in_its_detail(client, store) -> None:
    _, proposal, _ = outdated(store)
    before = store.jobs()
    reprocess(client, proposal)
    [job] = store.new_jobs(before)
    detail = client.get(f"/api/proposals/{proposal.code}").json()
    assert str(job.id) in {j["id"] for j in detail["jobs"]}
    with store.db() as session:
        assert session.scalars(select(Job).where(Job.type == "process_again")).one().id == job.id
