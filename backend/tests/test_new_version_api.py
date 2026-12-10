"""A new version on the request *wrong text*.

Requirements checked here:
- `POST /api/proposals/{code}/new-version` moves the proposal to `draft`, increases the revision, and creates a
  job *regenerate* for the proposal with the reason *wrong text*, the comment, and the attempts of the
  configuration; it answers 202 with the job;
- the comment is required; a missing or empty comment answers 400 and changes nothing;
- only a proposal in `ready_for_review` that is not a replay can get a new version;
- the revision the reviewer saw is needed (409 `revision_changed`); an unknown proposal is 404;
- after a failed request the detail returns the comment, so that it can be sent again, and not once the
  proposal is closed.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.configuration import AriadneConfig, Limits, ModelConfig, SourceConfig, TargetConfig
from ariadne_doc_assistant.storage.enums import JobType
from ariadne_doc_assistant.storage.models import Job, Proposal, ProposalVersion
from ariadne_doc_assistant.workflow.regenerate import fail_regeneration

COMMENT = "The limit applies only to card payments."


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


def _proposal(session: Session, state: str = "ready_for_review", replay: bool = False,
              path: str = "guide/payments.md") -> str:
    proposal = Proposal(target="customer-docs", document_path=path, state=state, owner_team="team-b",
                        revision=3, replay=replay)
    session.add(proposal)
    session.flush()
    session.add(ProposalVersion(proposal_id=proposal.id, number=1, reason="first", document_fingerprint="f1"))
    session.flush()
    return proposal.code


@pytest.fixture
def stored(client, db: sessionmaker[Session]) -> dict[str, str]:
    with db.begin() as session:
        return {
            "ready": _proposal(session),
            "context": _proposal(session, state="needs_context", path="guide/context.md"),
            "replay": _proposal(session, replay=True, path="guide/replay.md"),
        }


def send(client: TestClient, code: str, comment: str | None = COMMENT, revision: int = 3):
    body = {"revision": revision} | ({"comment": comment} if comment is not None else {})
    return client.post(f"/api/proposals/{code}/new-version", json=body)


def proposal(db, code: str) -> Proposal:
    with db() as session:
        return session.scalars(select(Proposal).where(Proposal.code == code)).one()


def jobs(db) -> list[Job]:
    with db() as session:
        return list(session.scalars(select(Job).order_by(Job.id)))


def test_a_new_version_is_requested_with_the_comment(client, db, stored) -> None:
    answer = send(client, stored["ready"])
    assert answer.status_code == 202
    [job] = jobs(db)
    assert answer.json() == {"job_id": str(job.id), "job_code": job.code}
    assert job.type == JobType.REGENERATE.value
    after = proposal(db, stored["ready"])
    assert job.payload["proposal_id"] == str(after.id)
    assert (job.payload["reason"], job.payload["back_to"], job.payload["comment"]) == (
        "wrong_text", "ready_for_review", COMMENT)
    assert job.max_attempts == 4
    assert (after.state, after.revision) == ("draft", 4)


@pytest.mark.parametrize("comment", [None, "", "   "], ids=["missing", "empty", "blank"])
def test_the_comment_is_required(client, db, stored, comment) -> None:
    answer = send(client, stored["ready"], comment)
    assert answer.status_code == 400
    assert answer.json()["error"] == "invalid_request"
    assert (proposal(db, stored["ready"]).state, proposal(db, stored["ready"]).revision) == ("ready_for_review", 3)
    assert jobs(db) == []


@pytest.mark.parametrize("which", ["context", "replay"])
def test_only_a_proposal_ready_for_review_that_is_not_a_replay_gets_a_new_version(client, db, stored, which) -> None:
    answer = send(client, stored[which])
    assert answer.status_code == 409
    assert answer.json()["error"] == "invalid_state"
    assert proposal(db, stored[which]).revision == 3
    assert jobs(db) == []


def test_another_revision_is_a_conflict_and_changes_nothing(client, db, stored) -> None:
    answer = send(client, stored["ready"], revision=2)
    assert answer.status_code == 409
    assert answer.json() | {"message": None} == {"error": "revision_changed", "message": None,
                                                  "state": "ready_for_review", "revision": 3}
    assert jobs(db) == []


def test_an_unknown_proposal_is_not_found(client, stored) -> None:
    assert send(client, "ARI-P999999").status_code == 404


def test_after_a_failed_request_the_detail_returns_the_comment(client, db, stored) -> None:
    code = stored["ready"]
    assert client.get(f"/api/proposals/{code}").json()["requested_comment"] is None
    send(client, code)
    [job] = jobs(db)
    with db.begin() as session:
        fail_regeneration(session, job.payload, "the model is unreachable")
    detail = client.get(f"/api/proposals/{code}").json()
    assert (detail["state"], detail["requested_comment"]) == ("ready_for_review", COMMENT)


def test_a_closed_proposal_offers_the_comment_no_more(client, db, stored) -> None:
    code = stored["ready"]
    send(client, code)
    [job] = jobs(db)
    with db.begin() as session:
        fail_regeneration(session, job.payload, "the model is unreachable")
    revision = client.get(f"/api/proposals/{code}").json()["revision"]
    client.post(f"/api/proposals/{code}/reject", json={"revision": revision, "reason": "no_documentation_needed"})
    detail = client.get(f"/api/proposals/{code}").json()
    assert (detail["state"], detail["requested_comment"]) == ("rejected", None)
