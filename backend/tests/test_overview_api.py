"""The overview and the unprocessed changes.

Requirements checked here:
- `GET /api/overview` returns six lanes in the order of the workflow: received, analysing, to review,
  being written, needs action, done;
- received: triggers that wait; analysing: change events whose step 4 or whose documents in steps 5-8
  wait for the worker, with what happens now (step, what it waits for, attempt);
- to review: proposals in `ready_for_review` and `needs_context`, with the team, the change, and the number
  of edited sections; being written: `applying`; a draft is in no lane;
- needs action: a failed trigger until a later trigger of its source is processed, an unprocessed change
  event, a documentation gap, an unprocessed document, `apply_failed`, and `outdated`, each with its reason
  and kind: *by hand* for a gap, an outdated proposal, and a reason stored as *by hand*; *failed* otherwise;
- done: final proposals and change events that need no documentation change, only from the last 7 days;
- every lane is newest first;
- filters: the repository limits every card to its source; the team limits only proposals;
- `GET /api/unprocessed` lists the same triggers, change events, and documents as *needs action*, without
  the proposals;
- `GET /api/repositories` lists the configured sources for the filters, sorted.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.configuration import AriadneConfig, ModelConfig, SourceConfig, TargetConfig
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
    DocumentResult,
    Job,
    Proposal,
    ProposalChange,
    ProposalVersion,
    SectionEdit,
    SourceRepository,
    Trigger,
)

A, B = "a" * 40, "b" * 40
LANES = ["received", "analysing", "to_review", "being_written", "needs_action", "done"]


@pytest.fixture
def config(tmp_path: Path) -> AriadneConfig:
    return AriadneConfig(
        clones_dir=tmp_path,
        sources=[
            SourceConfig(name="payment-config", url="u", branch="main", watched_files=["*.yaml"]),
            SourceConfig(name="shipping-config", url="u", branch="main", watched_files=["*.yaml"]),
        ],
        documentation_targets=[TargetConfig(name="customer-docs", url="u", branch="main")],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
    )


@pytest.fixture
def client(config, db: sessionmaker[Session]) -> TestClient:
    return TestClient(create_app(config, db))


class Store:
    def __init__(self, db: sessionmaker[Session]) -> None:
        self.db = db

    def _source(self, session: Session, name: str) -> int:
        return session.query(SourceRepository).filter_by(name=name).one().id

    def trigger(self, result: TriggerResult, reason: str | None = None, source: str = "payment-config") -> int:
        with self.db.begin() as session:
            row = Trigger(source_repository_id=self._source(session, source), version=B, result=result.value,
                          reason=reason)
            session.add(row)
            session.flush()
            return row.id

    def change(self, outcome: ChangeOutcome | None = None, reason: str | None = None, kind: ReasonKind | None = None,
               source: str = "payment-config", description: str | None = "Give two weeks\n\nLonger text.",
               age: timedelta | None = None) -> int:
        with self.db.begin() as session:
            row = ChangeEvent(source_repository_id=self._source(session, source), version_before=A, version_after=B,
                              description_masked=description, outcome=None if outcome is None else outcome.value,
                              outcome_reason=reason, reason_kind=None if kind is None else kind.value)
            session.add(row)
            session.flush()
            if age is not None:
                session.execute(update(ChangeEvent).where(ChangeEvent.id == row.id)
                                .values(created_at=datetime.now(UTC) - age))
            return row.id

    def job(self, type: JobType, state: JobState, attempts: int = 0, step: str | None = None, **payload) -> int:
        with self.db.begin() as session:
            row = Job(type=type.value, state=state.value, attempts=attempts, max_attempts=3, step=step,
                      payload={key: str(value) for key, value in payload.items()})
            session.add(row)
            session.flush()
            return row.id

    def document(self, change: int, outcome: DocumentOutcome | None, reason: str | None = None,
                 kind: ReasonKind | None = None, path: str = "guide/payments.md", proposal: int | None = None) -> int:
        with self.db.begin() as session:
            row = DocumentResult(change_event_id=change, target="customer-docs", document_path=path,
                                 outcome=None if outcome is None else outcome.value, reason=reason,
                                 reason_kind=None if kind is None else kind.value, proposal_id=proposal)
            session.add(row)
            session.flush()
            return row.id

    def proposal(self, change: int, state: ProposalState, team: str | None = "team-b", failure: str | None = None,
                 path: str = "guide/payments.md", age: timedelta | None = None, edited: int = 0) -> int:
        with self.db.begin() as session:
            row = Proposal(target="customer-docs", document_path=path, state=state.value, owner_team=team,
                           failure_reason=failure)
            session.add(row)
            session.flush()
            session.add(ProposalChange(proposal_id=row.id, change_event_id=change))
            if edited:
                version = ProposalVersion(proposal_id=row.id, number=1, reason="first", document_fingerprint="f")
                session.add(version)
                session.flush()
                session.add_all([SectionEdit(version_id=version.id, section_id=f"#s{i}", link_sources=["search"],
                                             old_text="x", proposed_text="y") for i in range(edited)])
            session.flush()
            if age is not None:
                session.execute(update(Proposal).where(Proposal.id == row.id)
                                .values(updated_at=datetime.now(UTC) - age))
            return row.id

    def code(self, model, row_id: uuid.UUID) -> str:
        with self.db() as session:
            return session.get(model, row_id).code


@pytest.fixture
def store(client, db) -> Store:
    return Store(db)


def lanes(client: TestClient, query: str = "") -> dict[str, list[dict]]:
    response = client.get(f"/api/overview{query}")
    assert response.status_code == 200
    return {lane["name"]: lane["cards"] for lane in response.json()["lanes"]}


def ids(cards: list[dict], kind: str) -> list[uuid.UUID]:
    return [uuid.UUID(c["id"]) for c in cards if c["kind"] == kind]


def test_six_lanes_in_the_order_of_the_workflow(client: TestClient, store: Store) -> None:
    response = client.get("/api/overview").json()
    assert [lane["name"] for lane in response["lanes"]] == LANES
    assert all(lane["cards"] == [] for lane in response["lanes"])


def test_a_waiting_trigger_is_received_and_a_processed_one_is_nowhere(client: TestClient, store: Store) -> None:
    waiting = store.trigger(TriggerResult.WAITING)
    store.trigger(TriggerResult.ALREADY_PROCESSED)
    found = lanes(client)
    assert ids(found["received"], "trigger") == [waiting]
    assert all(ids(found[name], "trigger") == [] for name in LANES if name != "received")
    assert found["received"][0]["repository"] == "payment-config"


def test_a_change_whose_step_4_waits_is_analysing_with_what_happens_now(client: TestClient, store: Store) -> None:
    change = store.change()
    store.job(JobType.RESOLVE_CHANGE, JobState.WAITING, attempts=1, change_event_id=change)
    [card] = lanes(client)["analysing"]
    assert (card["kind"], uuid.UUID(card["id"]), card["repository"]) == ("change", change, "payment-config")
    assert card["title"] == "Give two weeks"
    assert (card["activity"]["step"], card["activity"]["attempt"], card["activity"]["max_attempts"]) == (4, 1, 3)


def test_a_change_whose_document_is_being_prepared_is_analysing(client: TestClient, store: Store) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    store.job(JobType.PREPARE_PROPOSAL, JobState.TAKEN, attempts=1, step="generate", change_event_id=change,
              target="customer-docs", document_path="guide/payments.md")
    [card] = lanes(client)["analysing"]
    assert uuid.UUID(card["id"]) == change
    assert (card["activity"]["step"], card["activity"]["name"]) == (6, "generate")


def test_a_document_that_failed_after_step_5_needs_action(client: TestClient, store: Store) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    store.job(JobType.PREPARE_PROPOSAL, JobState.DONE, attempts=1, step="check", change_event_id=change,
              target="customer-docs", document_path="guide/payments.md")
    document = store.document(change, DocumentOutcome.UNPROCESSED, "the answer failed validation", ReasonKind.FAILED)
    assert kinds(lanes(client)["needs_action"]) == {("document", document): ("failed", "the answer failed validation")}


def test_proposals_to_review_and_being_written(client: TestClient, store: Store) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    ready = store.proposal(change, ProposalState.READY_FOR_REVIEW, edited=2)
    question = store.proposal(change, ProposalState.NEEDS_CONTEXT, path="faq.md")
    writing = store.proposal(change, ProposalState.APPLYING, path="shipping.md")
    store.proposal(change, ProposalState.DRAFT, path="ops.md")
    found = lanes(client)
    assert sorted(ids(found["to_review"], "proposal")) == sorted([ready, question])
    assert ids(found["being_written"], "proposal") == [writing]
    card = next(c for c in found["to_review"] if uuid.UUID(c["id"]) == ready)
    assert (card["code"], card["team"], card["change_code"], card["section_count"], card["state"]) == (
        store.code(Proposal, ready), "team-b", store.code(ChangeEvent, change), 2, "ready_for_review")
    assert (card["target"], card["document_path"], card["repository"]) == ("customer-docs", "guide/payments.md",
                                                                           "payment-config")
    everywhere = [c for name in LANES for c in found[name] if c["kind"] == "proposal"]
    assert len(everywhere) == 3  # the draft is in no lane
    assert found["analysing"] == []


def kinds(cards: list[dict]) -> dict[tuple[str, int], tuple[str, str | None]]:
    return {(c["kind"], uuid.UUID(c["id"])): (c["reason_kind"], c["reason"]) for c in cards}


def test_what_needs_action_has_its_reason_and_kind(client: TestClient, store: Store) -> None:
    failed_trigger = store.trigger(TriggerResult.FAILED, ".ariadne/catalog.yaml: unknown field")
    no_answer = store.change(ChangeOutcome.UNPROCESSED, "no valid answer", ReasonKind.FAILED)
    too_large = store.change(ChangeOutcome.UNPROCESSED, "too large", ReasonKind.BY_HAND)
    gap = store.change(ChangeOutcome.DOCUMENTATION_GAP, "Retries are new.")
    processed = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    secret = store.document(processed, DocumentOutcome.UNPROCESSED, "looks like a secret", ReasonKind.BY_HAND)
    broken = store.document(processed, DocumentOutcome.UNPROCESSED, "invalid catalog", ReasonKind.FAILED, path="faq.md")
    apply_failed = store.proposal(processed, ProposalState.APPLY_FAILED, failure="push rejected", path="a.md")
    outdated = store.proposal(processed, ProposalState.OUTDATED, failure="the section was edited", path="b.md")
    found = lanes(client)
    assert kinds(found["needs_action"]) == {
        ("trigger", failed_trigger): ("failed", ".ariadne/catalog.yaml: unknown field"),
        ("change", no_answer): ("failed", "no valid answer"),
        ("change", too_large): ("by_hand", "too large"),
        ("change", gap): ("by_hand", "Retries are new."),
        ("document", secret): ("by_hand", "looks like a secret"),
        ("document", broken): ("failed", "invalid catalog"),
        ("proposal", apply_failed): ("failed", "push rejected"),
        ("proposal", outdated): ("by_hand", "the section was edited"),
    }
    document = next(c for c in found["needs_action"] if c["kind"] == "document" and uuid.UUID(c["id"]) == secret)
    assert (document["code"], document["change_code"], document["document_path"], document["repository"]) == (
        None, store.code(ChangeEvent, processed), "guide/payments.md", "payment-config")


def test_an_unprocessed_change_without_a_kind_is_failed(client: TestClient, store: Store) -> None:
    change = store.change(ChangeOutcome.UNPROCESSED, "stored before kinds existed")
    assert kinds(lanes(client)["needs_action"]) == {("change", change): ("failed", "stored before kinds existed")}


def test_an_unprocessed_change_that_runs_again_is_analysing(client: TestClient, store: Store) -> None:
    change = store.change(ChangeOutcome.UNPROCESSED, "old", ReasonKind.FAILED)
    store.job(JobType.RESOLVE_CHANGE, JobState.WAITING, change_event_id=change)
    found = lanes(client)
    assert ids(found["analysing"], "change") == [change]
    assert found["needs_action"] == []


def test_a_failed_trigger_is_resolved_by_a_later_processed_trigger_of_its_source(client: TestClient, store: Store) -> None:
    store.trigger(TriggerResult.FAILED, "broken catalog")
    other = store.trigger(TriggerResult.FAILED, "broken catalog", source="shipping-config")
    store.trigger(TriggerResult.ALREADY_PROCESSED)
    assert ids(lanes(client)["needs_action"], "trigger") == [other]


def test_a_trigger_processed_before_the_failed_one_does_not_resolve_it(client: TestClient, store: Store) -> None:
    store.trigger(TriggerResult.ALREADY_PROCESSED)
    failed = store.trigger(TriggerResult.FAILED, "broken catalog")
    assert ids(lanes(client)["needs_action"], "trigger") == [failed]


def test_a_proposal_being_written_does_not_make_its_change_analysing(client: TestClient, store: Store) -> None:
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    proposal = store.proposal(change, ProposalState.APPLYING)
    store.document(change, DocumentOutcome.PROPOSAL, proposal=proposal)
    store.job(JobType.WRITE_PROPOSAL, JobState.WAITING, proposal_id=proposal)
    found = lanes(client)
    assert found["analysing"] == []
    assert ids(found["being_written"], "proposal") == [proposal]


def test_the_repositories_are_the_configured_sources(client: TestClient) -> None:
    assert client.get("/api/repositories").json() == ["payment-config", "shipping-config"]


def test_done_holds_the_last_7_days(client: TestClient, store: Store) -> None:
    recent_change = store.change(ChangeOutcome.NO_DOCUMENTATION_CHANGE_NEEDED, age=timedelta(days=1))
    store.change(ChangeOutcome.NO_KEY_CHANGE, age=timedelta(days=8))
    processed = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    accepted = store.proposal(processed, ProposalState.ACCEPTED, age=timedelta(days=2))
    rejected = store.proposal(processed, ProposalState.REJECTED, path="a.md", age=timedelta(hours=1))
    superseded = store.proposal(processed, ProposalState.SUPERSEDED, path="b.md")
    not_needed = store.proposal(processed, ProposalState.NOT_NEEDED, path="c.md")
    store.proposal(processed, ProposalState.ACCEPTED, path="d.md", age=timedelta(days=9))
    done = lanes(client)["done"]
    assert ids(done, "change") == [recent_change]
    assert sorted(ids(done, "proposal")) == sorted([accepted, rejected, superseded, not_needed])


def test_every_lane_is_newest_first(client: TestClient, store: Store) -> None:
    processed = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    older = store.proposal(processed, ProposalState.READY_FOR_REVIEW, age=timedelta(hours=2))
    newer = store.proposal(processed, ProposalState.READY_FOR_REVIEW, path="a.md", age=timedelta(minutes=5))
    first = store.trigger(TriggerResult.WAITING)
    second = store.trigger(TriggerResult.WAITING)
    found = lanes(client)
    assert ids(found["to_review"], "proposal") == [newer, older]
    assert ids(found["received"], "trigger") == [second, first]


def test_the_repository_limits_every_card(client: TestClient, store: Store) -> None:
    store.trigger(TriggerResult.WAITING)
    shipping_trigger = store.trigger(TriggerResult.WAITING, source="shipping-config")
    payment = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    shipping = store.change(ChangeOutcome.DOCUMENTS_PROCESSED, source="shipping-config")
    store.proposal(payment, ProposalState.READY_FOR_REVIEW)
    shipping_proposal = store.proposal(shipping, ProposalState.READY_FOR_REVIEW, path="a.md")
    found = lanes(client, "?repository=shipping-config")
    assert ids(found["received"], "trigger") == [shipping_trigger]
    assert ids(found["to_review"], "proposal") == [shipping_proposal]


def test_the_team_limits_only_the_proposals(client: TestClient, store: Store) -> None:
    waiting = store.trigger(TriggerResult.WAITING)
    change = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    mine = store.proposal(change, ProposalState.READY_FOR_REVIEW, team="team-b")
    store.proposal(change, ProposalState.READY_FOR_REVIEW, team="team-c", path="a.md")
    found = lanes(client, "?team=team-b")
    assert ids(found["to_review"], "proposal") == [mine]
    assert ids(found["received"], "trigger") == [waiting]


def test_the_unprocessed_changes_are_the_same_without_the_proposals(client: TestClient, store: Store) -> None:
    failed_trigger = store.trigger(TriggerResult.FAILED, "broken")
    gap = store.change(ChangeOutcome.DOCUMENTATION_GAP, "Retries are new.")
    processed = store.change(ChangeOutcome.DOCUMENTS_PROCESSED)
    document = store.document(processed, DocumentOutcome.UNPROCESSED, "too large", ReasonKind.BY_HAND)
    store.proposal(processed, ProposalState.APPLY_FAILED, failure="push rejected", path="a.md")
    response = client.get("/api/unprocessed")
    assert response.status_code == 200
    assert kinds(response.json()) == {
        ("trigger", failed_trigger): ("failed", "broken"),
        ("change", gap): ("by_hand", "Retries are new."),
        ("document", document): ("by_hand", "too large"),
    }
