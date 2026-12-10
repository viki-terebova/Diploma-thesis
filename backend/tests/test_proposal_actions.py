"""Actions of the reviewer: edit a section, accept, reject.

Requirements checked here:
- `PUT /api/proposals/{code}/sections/{section_id}` stores the reviewer's text of a section of the last version,
  increases the revision, and answers with the detail; `null` removes the text again;
- the final text is refused with 422 `unsafe_text` when detect-secrets finds a secret or a link has a
  disallowed scheme; each finding has its line, kind, and detector or scheme, never the value;
- only a section with a proposed edit can be edited; others answer 409;
- `POST /api/proposals/{code}/accept` moves the proposal to `applying`, gives the sections the reviewer did
  not edit their proposed text as the final text, stores the decision, and creates a job *write proposal*
  with the serial key of the target; it answers 202 with the job;
- a replayed proposal cannot be accepted;
- `POST /api/proposals/{code}/reject` with *no documentation needed* closes the proposal with the decision and
  its comment, from `ready_for_review` and `needs_context`; *wrong place* is not available yet, and the
  reasons of a cancel cannot be chosen;
- every action needs the revision the reviewer saw; another revision answers 409 `revision_changed` with
  the current state and revision, and nothing changes;
- an action that the state does not allow answers 409 `invalid_state` with the current state and revision;
- an unknown proposal or section is 404.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.configuration import AriadneConfig, ModelConfig, SourceConfig, TargetConfig
from ariadne_doc_assistant.storage.models import Decision, Job, Proposal, ProposalVersion, SectionEdit

SECRET = "AKIAZ7Q4WRD2LXJ5N6PB"


@pytest.fixture
def config(tmp_path: Path) -> AriadneConfig:
    return AriadneConfig(
        clones_dir=tmp_path,
        sources=[SourceConfig(name="payment-config", url="u", branch="main", watched_files=["*.yaml"])],
        documentation_targets=[TargetConfig(name="customer-docs", url="u", branch="main")],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
    )


@pytest.fixture
def client(config, db: sessionmaker[Session]) -> TestClient:
    return TestClient(create_app(config, db))


def _proposal(session: Session, state: str = "ready_for_review", replay: bool = False, path: str = "guide/payments.md") -> str:
    proposal = Proposal(target="customer-docs", document_path=path, state=state, owner_team="team-b",
                        revision=3, replay=replay)
    session.add(proposal)
    session.flush()
    first = ProposalVersion(proposal_id=proposal.id, number=1, reason="first", document_fingerprint="f1")
    last = ProposalVersion(proposal_id=proposal.id, number=2, reason="wrong_text", reason_comment="Say one minute.",
                           document_fingerprint="f2")
    session.add_all([first, last])
    session.flush()
    session.add_all([
        SectionEdit(version_id=first.id, section_id="#Payment time limit", heading="Payment time limit",
                    link_sources=["search"], old_text="After 30 s.\n", proposed_text="After 60 s.\n"),
        SectionEdit(version_id=last.id, section_id="#Payment time limit", heading="Payment time limit",
                    link_sources=["search"], old_text="After 30 s.\n", proposed_text="After one minute.\n"),
        SectionEdit(version_id=last.id, section_id="#Fees", heading="Fees", link_sources=["catalog"],
                    old_text="Fees are 1 %.\n", proposed_text="Fees are 2 %.\n", final_text="Fees are 2 percent.\n"),
        SectionEdit(version_id=last.id, section_id="#Currency", heading="Currency", link_sources=["search"],
                    old_text="EUR.\n", no_edit_needed=True, no_edit_reason="Not about time."),
        SectionEdit(version_id=last.id, section_id="#Keys", heading="Keys", link_sources=["search"],
                    old_text="key = ***\n", excluded_reason="contains a value that looks like a secret; edit by hand"),
    ])
    session.flush()
    return proposal.code


@pytest.fixture
def stored(client, db: sessionmaker[Session]) -> dict:
    with db.begin() as session:
        return {
            "proposal": _proposal(session),
            "context": _proposal(session, state="needs_context", path="guide/shipping.md"),
            "replay": _proposal(session, replay=True, path="guide/replay.md"),
            "applying": _proposal(session, state="applying", path="guide/applying.md"),
        }


def section_url(code: str, section_id: str) -> str:
    return f"/api/proposals/{code}/sections/{quote(section_id, safe='')}"


def proposal(db, code: str) -> Proposal:
    with db() as session:
        return session.scalars(select(Proposal).where(Proposal.code == code)).one()


def edits(db, code: str) -> dict[str, SectionEdit]:
    with db() as session:
        last = session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == proposal(db, code).id)
                               .order_by(ProposalVersion.number.desc())).first()
        return {e.section_id: e for e in session.scalars(select(SectionEdit).where(SectionEdit.version_id == last.id))}


def decisions(db, code: str) -> list[Decision]:
    with db() as session:
        return list(session.scalars(select(Decision).where(Decision.proposal_id == proposal(db, code).id)
                                    .order_by(Decision.id)))


def jobs(db) -> list[Job]:
    with db() as session:
        return list(session.scalars(select(Job).order_by(Job.id)))


# --- editing a section ---------------------------------------------------------------------------


def test_the_reviewer_text_of_a_section_is_stored_and_the_revision_increases(client, db, stored) -> None:
    answer = client.put(section_url(stored["proposal"], "#Payment time limit"),
                        json={"revision": 3, "final_text": "After 1 minute.\n"})
    assert answer.status_code == 200
    detail = answer.json()
    assert detail["revision"] == 4
    assert detail["sections"][0]["final_text"] == "After 1 minute.\n"
    assert edits(db, stored["proposal"])["#Payment time limit"].final_text == "After 1 minute.\n"
    assert proposal(db, stored["proposal"]).revision == 4


def test_null_removes_the_reviewer_text(client, db, stored) -> None:
    answer = client.put(section_url(stored["proposal"], "#Fees"), json={"revision": 3, "final_text": None})
    assert answer.status_code == 200
    assert edits(db, stored["proposal"])["#Fees"].final_text is None
    assert answer.json()["revision"] == 4


def test_only_the_last_version_is_edited(client, db, stored) -> None:
    client.put(section_url(stored["proposal"], "#Payment time limit"), json={"revision": 3, "final_text": "X\n"})
    with db() as session:
        texts = sorted((v.number, e.final_text) for e, v in session.execute(
            select(SectionEdit, ProposalVersion).join(ProposalVersion, ProposalVersion.id == SectionEdit.version_id)
            .where(ProposalVersion.proposal_id == proposal(db, stored["proposal"]).id,
                   SectionEdit.section_id == "#Payment time limit")))
    assert texts == [(1, None), (2, "X\n")]


def test_a_text_with_a_secret_is_refused_without_repeating_the_value(client, db, stored) -> None:
    answer = client.put(section_url(stored["proposal"], "#Payment time limit"),
                        json={"revision": 3, "final_text": f"After one minute.\nUse the key {SECRET} to sign in.\n"})
    assert answer.status_code == 422
    body = answer.json()
    assert body["error"] == "unsafe_text"
    assert body["findings"] == [{"line": 2, "kind": "secret", "detail": "AWSKeyDetector"}]
    assert SECRET not in answer.text
    assert edits(db, stored["proposal"])["#Payment time limit"].final_text is None
    assert proposal(db, stored["proposal"]).revision == 3


def test_a_text_with_a_disallowed_link_is_refused(client, db, stored) -> None:
    answer = client.put(section_url(stored["proposal"], "#Payment time limit"),
                        json={"revision": 3, "final_text": "See [the docs](javascript:alert(1)).\n"})
    assert answer.status_code == 422
    assert answer.json()["findings"] == [{"line": 1, "kind": "link", "detail": "javascript"}]
    assert edits(db, stored["proposal"])["#Payment time limit"].final_text is None


def test_every_finding_is_listed_in_the_order_of_the_lines(client, stored) -> None:
    text = "See [x](data:text/html,hi).\nPlain line.\nThe key is " + SECRET + ".\n"
    answer = client.put(section_url(stored["proposal"], "#Payment time limit"), json={"revision": 3, "final_text": text})
    assert [(f["line"], f["kind"]) for f in answer.json()["findings"]] == [(1, "link"), (3, "secret")]


def test_allowed_links_and_ordinary_text_pass(client, stored) -> None:
    text = "See [the guide](https://docs.example.com/pay) or <mailto:support@example.com>.\n"
    answer = client.put(section_url(stored["proposal"], "#Payment time limit"), json={"revision": 3, "final_text": text})
    assert answer.status_code == 200


@pytest.mark.parametrize("section_id", ["#Currency", "#Keys"])
def test_a_section_without_a_proposed_edit_cannot_be_edited(client, db, stored, section_id: str) -> None:
    answer = client.put(section_url(stored["proposal"], section_id), json={"revision": 3, "final_text": "X\n"})
    assert answer.status_code == 409
    assert answer.json()["error"] == "not_editable"
    assert edits(db, stored["proposal"])[section_id].final_text is None


def test_an_edit_needs_the_state_ready_for_review(client, stored) -> None:
    answer = client.put(section_url(stored["context"], "#Payment time limit"), json={"revision": 3, "final_text": "X\n"})
    assert answer.status_code == 409
    assert answer.json() | {"message": None} == {"error": "invalid_state", "message": None,
                                                  "state": "needs_context", "revision": 3}


def test_an_unknown_proposal_or_section_is_not_found(client, stored) -> None:
    assert client.put(section_url(999, "#Fees"), json={"revision": 3, "final_text": "X\n"}).status_code == 404
    assert client.put(section_url(stored["proposal"], "#Nothing"), json={"revision": 3, "final_text": "X\n"}).status_code == 404


# --- revision -----------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["edit", "accept", "reject"])
def test_another_revision_is_a_conflict_and_changes_nothing(client, db, stored, action: str) -> None:
    pid = stored["proposal"]
    if action == "edit":
        answer = client.put(section_url(pid, "#Payment time limit"), json={"revision": 2, "final_text": "X\n"})
    elif action == "accept":
        answer = client.post(f"/api/proposals/{pid}/accept", json={"revision": 2})
    else:
        answer = client.post(f"/api/proposals/{pid}/reject", json={"revision": 2, "reason": "no_documentation_needed"})
    assert answer.status_code == 409
    body = answer.json()
    assert (body["error"], body["state"], body["revision"]) == ("revision_changed", "ready_for_review", 3)
    stored_proposal = proposal(db, pid)
    assert (stored_proposal.state, stored_proposal.revision) == ("ready_for_review", 3)
    assert edits(db, pid)["#Payment time limit"].final_text is None
    assert decisions(db, pid) == []
    assert jobs(db) == []


# --- accepting -------------------------------------------------------------------------------------


def test_accepting_starts_the_write_and_fixes_the_final_texts(client, db, stored) -> None:
    pid = stored["proposal"]
    answer = client.post(f"/api/proposals/{pid}/accept", json={"revision": 3})
    assert answer.status_code == 202
    [job] = jobs(db)
    assert answer.json() == {"job_id": str(job.id), "job_code": job.code}
    assert (job.type, job.payload, job.serial_key, job.state) == (
        "write_proposal", {"proposal_id": str(proposal(db, pid).id)}, "target:customer-docs", "waiting")
    stored_proposal = proposal(db, pid)
    assert (stored_proposal.state, stored_proposal.revision) == ("applying", 4)
    final = {s: e.final_text for s, e in edits(db, pid).items()}
    assert final == {"#Payment time limit": "After one minute.\n", "#Fees": "Fees are 2 percent.\n",
                     "#Currency": None, "#Keys": None}
    [decision] = decisions(db, pid)
    assert (decision.action, decision.reason, decision.comment) == ("accept", None, None)


@pytest.mark.parametrize("which", ["context", "applying", "replay"])
def test_only_a_proposal_ready_for_review_that_is_not_a_replay_can_be_accepted(client, db, stored, which: str) -> None:
    answer = client.post(f"/api/proposals/{stored[which]}/accept", json={"revision": 3})
    assert answer.status_code == 409
    assert answer.json()["error"] == "invalid_state"
    assert decisions(db, stored[which]) == []
    assert jobs(db) == []


def test_accepting_an_unknown_proposal_is_not_found(client, stored) -> None:
    assert client.post("/api/proposals/999/accept", json={"revision": 3}).status_code == 404


# --- rejecting -------------------------------------------------------------------------------------


@pytest.mark.parametrize("which", ["proposal", "context", "replay"])
def test_rejecting_with_no_documentation_needed_closes_the_proposal(client, db, stored, which: str) -> None:
    pid = stored[which]
    answer = client.post(f"/api/proposals/{pid}/reject",
                         json={"revision": 3, "reason": "no_documentation_needed", "comment": "Internal only."})
    assert answer.status_code == 200
    assert (answer.json()["state"], answer.json()["revision"]) == ("rejected", 4)
    [decision] = decisions(db, pid)
    assert (decision.action, decision.reason, decision.comment, decision.place) == (
        "reject", "no_documentation_needed", "Internal only.", None)
    assert jobs(db) == []


def test_the_comment_of_a_rejection_is_optional(client, db, stored) -> None:
    answer = client.post(f"/api/proposals/{stored['proposal']}/reject", json={"revision": 3, "reason": "no_documentation_needed"})
    assert answer.status_code == 200
    assert decisions(db, stored["proposal"])[0].comment is None


@pytest.mark.parametrize("reason", ["wrong_place", "could_not_be_written", "could_not_be_prepared", "nonsense"])
def test_other_reasons_cannot_be_chosen_yet(client, db, stored, reason: str) -> None:
    answer = client.post(f"/api/proposals/{stored['proposal']}/reject",
                         json={"revision": 3, "reason": reason, "place": "customer-docs:guide/other.md"})
    assert answer.status_code == 400
    assert proposal(db, stored["proposal"]).state == "ready_for_review"
    assert decisions(db, stored["proposal"]) == []


def test_a_proposal_being_written_cannot_be_rejected(client, db, stored) -> None:
    answer = client.post(f"/api/proposals/{stored['applying']}/reject", json={"revision": 3, "reason": "no_documentation_needed"})
    assert answer.status_code == 409
    assert (answer.json()["error"], answer.json()["state"]) == ("invalid_state", "applying")
