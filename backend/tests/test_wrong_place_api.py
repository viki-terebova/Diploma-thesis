"""Rejecting a proposal for the wrong place.

Requirements checked here:
- `POST /api/proposals/{code}/reject` with the reason *wrong place* names the document (`target:path`) and may add a
  comment; the proposal is `rejected`, its revision increases, and the decision stores the reason, the comment, and
  the place; the detail lists the place with the decision;
- step 4 runs again for every change event of the proposal, limited to that document: one job *resolve change* per
  event, with the serial key of its source and the attempts of the configuration, naming the document and the
  rejected proposal; the document is in progress for each event;
- the place must be a document of a configured target that is in the index, not the document of the proposal, and
  not a document that a change event of the proposal already has a result for; otherwise 400, and nothing changes;
- `GET /api/documents` lists the documents a reviewer can name, each once: the indexed documents of the configured
  targets, in the form the rejection accepts;
- a place is only for *wrong place*;
- the states and the revision are checked as for every rejection (409);
- after the rejection the proposal is done and its change is analysed; the line shows the job on the row of the
  named document;
- when the job fails for the last time, the document is unprocessed and its retry runs the same job again; the
  outcome of the change event stays as it was;
- candidates and sections may be marked as named by the reviewer.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.jobs.runner import Runner
from ariadne_doc_assistant.storage.enums import ChangeOutcome, DocumentOutcome, JobState, JobType, ProposalState
from ariadne_doc_assistant.storage.models import (
    Candidate,
    ChangeEvent,
    DocumentationTarget,
    DocumentResult,
    Job,
    Proposal,
    ProposalChange,
    ProposalVersion,
    SectionEdit,
    SectionIndex,
)
from ariadne_doc_assistant.workflow.process_trigger import serial_key_of_source
from tests.test_retry_api import SOURCE, TARGET, Store, lanes, refused
from tests.test_retry_api import client, config, store  # noqa: F401  (fixtures)

PATH, FAQ = "guide/payments.md", "guide/faq.md"
PLACE = f"{TARGET}:{FAQ}"


def index(db: sessionmaker[Session], *paths: str) -> None:
    with db.begin() as session:
        target = session.scalars(select(DocumentationTarget).where(DocumentationTarget.name == TARGET)).one_or_none()
        if target is None:
            target = DocumentationTarget(name=TARGET, branch="main")
            session.add(target)
            session.flush()
        session.add_all(SectionIndex(target_id=target.id, path=path, section_id="#Paying", heading="Paying",
                                     level=2, text="Pay within the time limit.", file_version="c" * 40)
                        for path in paths)


@pytest.fixture
def indexed(db, store):
    index(db, PATH, FAQ)


def proposal_to_review(store: Store, state: ProposalState = ProposalState.READY_FOR_REVIEW):
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    proposal = store.proposal(change, state)
    store.document(change, DocumentOutcome.PROPOSAL, proposal=proposal)
    return change, proposal


def wrong_place(client, proposal: Proposal, place: str | None = PLACE, revision: int = 3, comment: str | None = None):
    return client.post(f"/api/proposals/{proposal.code}/reject",
                       json={"revision": revision, "reason": "wrong_place", "comment": comment, "place": place})


def documents(store: Store) -> list[DocumentResult]:
    with store.db() as session:
        return list(session.scalars(select(DocumentResult).order_by(DocumentResult.id)))


@pytest.mark.parametrize("state", [ProposalState.READY_FOR_REVIEW, ProposalState.NEEDS_CONTEXT])
def test_a_wrong_place_closes_the_proposal_and_resolves_the_change_again_for_the_document(
        client, store, config, indexed, state) -> None:
    change, proposal = proposal_to_review(store, state)
    answer = wrong_place(client, proposal, comment="This belongs to the FAQ.")
    assert answer.status_code == 200
    body = answer.json()
    assert (body["code"], body["state"], body["revision"]) == (proposal.code, "rejected", 4)
    assert [(d["action"], d["reason"], d["comment"], d["place"]) for d in body["decisions"]] == [
        ("reject", "wrong_place", "This belongs to the FAQ.", PLACE)]
    [decision] = store.decisions(proposal)
    assert (decision.reason, decision.comment, decision.place) == ("wrong_place", "This belongs to the FAQ.", PLACE)

    [job] = store.jobs()
    assert (job.type, job.state) == ("resolve_change", "waiting")
    assert job.payload == {"change_event_id": str(change.id), "target": TARGET, "document_path": FAQ,
                           "named_in": str(proposal.id)}
    assert (job.serial_key, job.max_attempts) == (serial_key_of_source(SOURCE), config.limits.job_max_attempts)
    named = [d for d in documents(store) if d.document_path == FAQ]
    assert [(d.change_event_id, d.target, d.outcome, d.proposal_id) for d in named] == [(change.id, TARGET, None, None)]
    assert store.get(ChangeEvent, change.id).outcome == "documents_processed"


def test_every_change_event_of_the_proposal_is_resolved_again(client, store, indexed, db) -> None:
    older = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    newer, proposal = proposal_to_review(store)
    with db.begin() as session:
        session.add(ProposalChange(proposal_id=proposal.id, change_event_id=older.id))
    assert wrong_place(client, proposal).status_code == 200
    jobs = store.jobs()
    assert sorted(j.payload["change_event_id"] for j in jobs) == sorted([str(older.id), str(newer.id)])
    assert all(j.payload["document_path"] == FAQ and j.type == "resolve_change" for j in jobs)
    assert sorted(d.change_event_id for d in documents(store) if d.document_path == FAQ) == sorted([older.id, newer.id])


@pytest.mark.parametrize("place", [
    None, "", FAQ, f":{FAQ}", f"{TARGET}:", "other-docs:guide/faq.md", f"{TARGET}:guide/missing.md", f"{TARGET}:{PATH}",
])
def test_the_place_must_be_another_indexed_document_of_a_configured_target(client, store, indexed, place) -> None:
    change, proposal = proposal_to_review(store)
    before = documents(store)
    answer = wrong_place(client, proposal, place=place)
    assert (answer.status_code, answer.json()["error"]) == (400, "invalid_request")
    stored = store.get(Proposal, proposal.id)
    assert (stored.state, stored.revision) == ("ready_for_review", 3)
    assert store.decisions(proposal) == []
    assert store.jobs() == []
    assert [d.id for d in documents(store)] == [d.id for d in before]


def test_the_documents_a_reviewer_can_name_are_listed_once_each(client, store, indexed, db) -> None:
    with db.begin() as session:
        target = session.scalars(select(DocumentationTarget).where(DocumentationTarget.name == TARGET)).one()
        session.add(SectionIndex(target_id=target.id, path=FAQ, section_id="#Refunds", heading="Refunds", level=2,
                                 text="Refunds take a week.", file_version="c" * 40))
        other = DocumentationTarget(name="other-docs", branch="main")
        session.add(other)
        session.flush()
        session.add(SectionIndex(target_id=other.id, path="guide/old.md", section_id="#Old", heading="Old", level=2,
                                 text="Old.", file_version="d" * 40))
    listed = client.get("/api/documents").json()
    assert sorted(listed) == sorted([f"{TARGET}:{PATH}", PLACE])
    _, proposal = proposal_to_review(store)
    assert wrong_place(client, proposal, place=next(d for d in listed if d != f"{TARGET}:{PATH}")).status_code == 200


def test_no_document_is_listed_before_the_index_exists(client) -> None:
    assert client.get("/api/documents").json() == []


def test_a_document_the_change_already_has_a_result_for_is_refused(client, store, indexed) -> None:
    change, proposal = proposal_to_review(store)
    store.document(change, DocumentOutcome.NO_EDIT_NEEDED, path=FAQ)
    answer = wrong_place(client, proposal)
    assert (answer.status_code, answer.json()["error"]) == (400, "invalid_request")
    assert FAQ in answer.json()["message"]
    assert store.get(Proposal, proposal.id).state == "ready_for_review"
    assert store.jobs() == []


def test_a_place_is_only_for_a_wrong_place(client, store, indexed) -> None:
    _, proposal = proposal_to_review(store)
    answer = client.post(f"/api/proposals/{proposal.code}/reject",
                         json={"revision": 3, "reason": "no_documentation_needed", "place": PLACE})
    assert (answer.status_code, answer.json()["error"]) == (400, "invalid_request")
    assert store.get(Proposal, proposal.id).state == "ready_for_review"


def test_a_rejection_without_a_place_still_closes_the_proposal(client, store) -> None:
    _, proposal = proposal_to_review(store)
    answer = client.post(f"/api/proposals/{proposal.code}/reject",
                         json={"revision": 3, "reason": "no_documentation_needed", "comment": "Internal."})
    assert answer.status_code == 200
    assert [(d["reason"], d["place"]) for d in answer.json()["decisions"]] == [("no_documentation_needed", None)]
    assert store.jobs() == []


@pytest.mark.parametrize("state", [ProposalState.DRAFT, ProposalState.APPLYING, ProposalState.OUTDATED,
                                   ProposalState.REJECTED])
def test_a_wrong_place_needs_a_proposal_to_review(client, store, indexed, state) -> None:
    _, proposal = proposal_to_review(store, state)
    refused(wrong_place(client, proposal), state.value)
    assert store.jobs() == []
    assert [d.document_path for d in documents(store)] == [PATH]


def test_another_revision_is_a_conflict_and_changes_nothing(client, store, indexed) -> None:
    _, proposal = proposal_to_review(store)
    answer = wrong_place(client, proposal, revision=2)
    assert (answer.status_code, answer.json()["error"]) == (409, "revision_changed")
    assert store.jobs() == []
    assert [d.document_path for d in documents(store)] == [PATH]


def test_after_a_wrong_place_the_proposal_is_done_and_its_change_is_analysed(client, store, indexed) -> None:
    change, proposal = proposal_to_review(store)
    wrong_place(client, proposal)
    found = lanes(client)
    assert proposal.id in found["done"]
    assert change.id in found["analysing"]


def test_the_line_shows_the_job_on_the_row_of_the_named_document(client, store, indexed) -> None:
    change, proposal = proposal_to_review(store)
    wrong_place(client, proposal)
    [job] = store.jobs()
    process = client.get(f"/api/changes/{change.code}").json()["process"]
    [branch] = [b for b in process["branches"] if b["document_path"] == FAQ]
    prepared = [s for s in branch["steps"] if s["step"] in (5, 6, 7, 8)]
    assert [(s["status"], s["waiting_for"]) for s in prepared] == [("waiting", "job_queued")] + [("not_yet", None)] * 3
    assert all(str(job.id) in s["job_ids"] for s in prepared)
    assert str(job.id) not in process["trunk"][3]["job_ids"]
    assert process["trunk"][3]["status"] == "done"


def test_a_job_that_fails_for_the_last_time_leaves_the_document_to_be_retried(client, store, config, indexed, db) -> None:
    change, proposal = proposal_to_review(store)
    wrong_place(client, proposal)
    [job] = store.jobs()
    with db.begin() as session:
        session.get(Job, job.id).max_attempts = 1

    def broken(session, payload, cfg) -> None:
        raise ConnectionError("the model server cannot be reached")

    assert Runner(db, config, {JobType.RESOLVE_CHANGE: broken}).run_once()
    [named] = [d for d in documents(store) if d.document_path == FAQ]
    assert (named.outcome, named.reason_kind) == ("unprocessed", "failed")
    assert "cannot be reached" in named.reason
    event = store.get(ChangeEvent, change.id)
    assert (event.outcome, event.outcome_reason) == ("documents_processed", None)
    assert named.id in lanes(client)["needs_action"]

    before = store.jobs()
    assert client.post(f"/api/document-results/{named.id}/retry").status_code == 202
    [again] = store.new_jobs(before)
    assert (again.type, again.payload, again.serial_key) == ("resolve_change", job.payload, job.serial_key)


def test_the_retry_of_a_named_document_waits_while_its_job_runs(client, store, indexed) -> None:
    change, proposal = proposal_to_review(store)
    store.job(JobType.RESOLVE_CHANGE, JobState.TAKEN, change_event_id=change.id, target=TARGET, document_path=FAQ,
              named_in=proposal.id)
    named = store.document(change, DocumentOutcome.UNPROCESSED, "broken", path=FAQ)
    before = store.jobs()
    answer = client.post(f"/api/document-results/{named.id}/retry")
    assert (answer.status_code, answer.json()["job_code"]) == (409, before[-1].code)
    assert store.new_jobs(before) == []


def test_a_candidate_and_a_section_can_be_named_by_the_reviewer(store, db) -> None:
    change, proposal = proposal_to_review(store)
    with db.begin() as session:
        session.add(Candidate(change_event_id=change.id, target=TARGET, document_path=FAQ, section_id="#Paying",
                              found_by=["search", "reviewer"], selected=True, reason="affected"))
        version = ProposalVersion(proposal_id=proposal.id, number=1, reason="first", document_fingerprint="f")
        session.add(version)
        session.flush()
        session.add(SectionEdit(version_id=version.id, section_id="#Paying", heading="Paying", link_sources=["reviewer"],
                                old_text=None, proposed_text="Pay.", section_fingerprint=None))
