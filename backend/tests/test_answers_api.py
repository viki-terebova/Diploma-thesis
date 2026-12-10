"""Answers to the questions of the model.

Requirements checked here:
- `POST /api/proposals/{code}/answers` stores one answer for every question of the last version, with the time
  it was given, moves the proposal to `draft`, increases the revision, and creates a job *regenerate* for the
  proposal with the attempts of the configuration; it answers 202 with the job;
- every question of the last version needs exactly one non-empty answer; a missing or empty answer, a second
  answer to the same question, or an answer to a question of another version answers 400 and changes nothing;
- answers can be sent again after a failed regeneration: the stored answers are replaced;
- only a proposal in `needs_context` can be answered; a replayed proposal never gets a new version;
- the revision the reviewer saw is needed (409 `revision_changed`); an unknown proposal is 404.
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
from ariadne_doc_assistant.storage.enums import JobType
from ariadne_doc_assistant.storage.models import Job, Proposal, ProposalVersion, Question


@pytest.fixture
def config(tmp_path: Path) -> AriadneConfig:
    return AriadneConfig(
        clones_dir=tmp_path,
        sources=[SourceConfig(name="payment-config", url="u", branch="main", watched_files=["*.yaml"])],
        documentation_targets=[TargetConfig(name="customer-docs", url="u", branch="main")],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
        limits=Limits(job_max_attempts=4),
    )


@pytest.fixture
def client(config, db: sessionmaker[Session]) -> TestClient:
    return TestClient(create_app(config, db))


def _proposal(session: Session, state: str = "needs_context", replay: bool = False,
              path: str = "guide/payments.md") -> dict:
    proposal = Proposal(target="customer-docs", document_path=path, state=state, owner_team="team-b",
                        revision=3, replay=replay)
    session.add(proposal)
    session.flush()
    first = ProposalVersion(proposal_id=proposal.id, number=1, reason="first", document_fingerprint="f1")
    last = ProposalVersion(proposal_id=proposal.id, number=2, reason="answer", document_fingerprint="f2")
    session.add_all([first, last])
    session.flush()
    old = Question(version_id=first.id, text="Which currency?", answer="EUR")
    bank = Question(version_id=last.id, text="Does it apply to bank transfers?")
    cards = Question(version_id=last.id, text="Does it apply to cards?")
    session.add_all([old, bank, cards])
    session.flush()
    return {"code": proposal.code, "old": str(old.id), "bank": str(bank.id), "cards": str(cards.id)}


@pytest.fixture
def stored(client, db: sessionmaker[Session]) -> dict:
    with db.begin() as session:
        return {
            "context": _proposal(session),
            "ready": _proposal(session, state="ready_for_review", path="guide/ready.md"),
            "replay": _proposal(session, replay=True, path="guide/replay.md"),
        }


def send(client: TestClient, code: str, answers: list[tuple[str, str]], revision: int = 3):
    return client.post(f"/api/proposals/{code}/answers", json={
        "revision": revision, "answers": [{"question_id": q, "text": t} for q, t in answers]})


def proposal(db, code: str) -> Proposal:
    with db() as session:
        return session.scalars(select(Proposal).where(Proposal.code == code)).one()


def questions(db, item: dict) -> dict[str, Question]:
    with db() as session:
        return {name: session.get(Question, uuid.UUID(item[name])) for name in ("old", "bank", "cards")}


def jobs(db) -> list[Job]:
    with db() as session:
        return list(session.scalars(select(Job).order_by(Job.id)))


def both(item: dict) -> list[tuple[str, str]]:
    return [(item["bank"], "Yes, bank transfers too."), (item["cards"], "I do not know.")]


def test_answers_are_stored_and_a_new_version_is_requested(client, db, stored) -> None:
    item = stored["context"]
    answer = send(client, item["code"], both(item))
    assert answer.status_code == 202
    [job] = jobs(db)
    assert answer.json() == {"job_id": str(job.id), "job_code": job.code}
    assert job.type == JobType.REGENERATE.value
    assert job.payload["proposal_id"] == str(proposal(db, item["code"]).id)
    assert job.max_attempts == 4
    stored_questions = questions(db, item)
    assert stored_questions["bank"].answer == "Yes, bank transfers too."
    assert stored_questions["cards"].answer == "I do not know."
    assert stored_questions["bank"].answered_at is not None
    assert stored_questions["old"].answer == "EUR"
    after = proposal(db, item["code"])
    assert after.state == "draft"
    assert after.revision == 4


def test_the_proposal_is_shown_as_preparing_a_new_version(client, db, stored) -> None:
    item = stored["context"]
    send(client, item["code"], both(item))
    detail = client.get(f"/api/proposals/{item['code']}").json()
    assert detail["state"] == "draft"
    assert {q["id"]: q["answer"] for q in detail["questions"]} == {
        item["bank"]: "Yes, bank transfers too.", item["cards"]: "I do not know."}


@pytest.mark.parametrize("answers", [
    pytest.param(lambda i: [(i["bank"], "Yes.")], id="missing"),
    pytest.param(lambda i: [(i["bank"], "Yes."), (i["cards"], "  ")], id="empty"),
    pytest.param(lambda i: [(i["bank"], "Yes."), (i["cards"], "No."), (i["cards"], "Maybe.")], id="twice"),
    pytest.param(lambda i: [(i["bank"], "Yes."), (i["cards"], "No."), (i["old"], "USD")], id="other version"),
    pytest.param(lambda i: [(i["bank"], "Yes."), (str(uuid.uuid4()), "No.")], id="unknown"),
])
def test_every_question_needs_exactly_one_answer(client, db, stored, answers) -> None:
    item = stored["context"]
    answer = send(client, item["code"], answers(item))
    assert answer.status_code == 400
    assert answer.json()["error"] == "invalid_request"
    assert [q.answer for q in questions(db, item).values()] == ["EUR", None, None]
    assert proposal(db, item["code"]).state == "needs_context"
    assert proposal(db, item["code"]).revision == 3
    assert jobs(db) == []


def test_answers_sent_again_replace_the_stored_ones(client, db, stored) -> None:
    item = stored["context"]
    with db.begin() as session:
        for name in ("bank", "cards"):
            session.get(Question, uuid.UUID(item[name])).answer = "Earlier."
    assert send(client, item["code"], both(item)).status_code == 202
    assert questions(db, item)["cards"].answer == "I do not know."


@pytest.mark.parametrize("which", ["ready", "replay"])
def test_only_a_proposal_waiting_for_an_answer_that_is_not_a_replay_can_be_answered(client, db, stored, which) -> None:
    item = stored[which]
    answer = send(client, item["code"], both(item))
    assert answer.status_code == 409
    assert answer.json()["error"] == "invalid_state"
    assert questions(db, item)["bank"].answer is None
    assert jobs(db) == []


def test_another_revision_is_a_conflict_and_changes_nothing(client, db, stored) -> None:
    item = stored["context"]
    answer = send(client, item["code"], both(item), revision=2)
    assert answer.status_code == 409
    assert answer.json() | {"message": None} == {"error": "revision_changed", "message": None,
                                                  "state": "needs_context", "revision": 3}
    assert questions(db, item)["bank"].answer is None
    assert jobs(db) == []


def test_an_unknown_proposal_is_not_found(client, stored) -> None:
    assert send(client, "ARI-P999999", []).status_code == 404
