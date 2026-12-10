"""Reading proposals for the screens of step 9.

Requirements checked here:
- `GET /api/teams` lists the teams that own a proposal and the default team, each once, sorted;
- `GET /api/proposals` lists proposals newest change first, with the document, owner team, state, failure
  reason, number of edited sections of the last version, and the triggering changes; it filters by team
  and by one or more states; an unknown state is 400;
- `GET /api/proposals/{code}` returns the last version: the revision, the version with its reason, the list
  of versions, and every section with its old, proposed, and final text, new heading, link sources, the
  key changes and quality problems that explain it, markings, value sources, warnings, the reason
  of no edit or of being left out; hints with their outcome and the other proposal that holds the
  section, and questions; the change events with their links;
  the link to the document at the indexed version; the superseding and superseded proposals;
- a proposal without a version (a failed draft) has no version and no sections;
- `GET /api/proposals/{code}/versions/{n}` returns an earlier version the same way;
- a written proposal links its commit at the documentation target;
- an unknown proposal or version is 404.

The overview and detail screens:
- `GET /api/proposals/counts` gives the number of proposals in every state, for one team or all;
- the detail has the line of its newest change event, the jobs of its own document and their model
  requests, and its decisions with reason and comment; a proposal without a change event has no line.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.configuration import AriadneConfig, ModelConfig, SourceConfig, TargetConfig
from ariadne_doc_assistant.storage.enums import ChangeOutcome, DocumentOutcome, JobState, JobType, ProposalState
from ariadne_doc_assistant.storage.models import (
    ChangeEvent,
    CheckWarning,
    Decision,
    DocumentationTarget,
    DocumentResult,
    Hint,
    Job,
    ModelRequest,
    KeyChange,
    Marking,
    Proposal,
    ProposalChange,
    ProposalVersion,
    Question,
    Revision,
    SectionEdit,
    SectionIndex,
    SourceRepository,
    ValueSource,
)

A, B, C = "a" * 40, "b" * 40, "c" * 40


@pytest.fixture
def config(tmp_path: Path) -> AriadneConfig:
    return AriadneConfig(
        clones_dir=tmp_path,
        sources=[SourceConfig(name="payment-config", url="u", branch="main", watched_files=["*.yaml"],
                              commit_url="https://git.example.com/pc/-/commit/{commit}")],
        documentation_targets=[TargetConfig(name="customer-docs", url="u", branch="main",
                                            commit_url="https://git.example.com/docs/-/commit/{commit}",
                                            file_url="https://git.example.com/docs/-/blob/{commit}/{path}")],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
    )


@pytest.fixture
def client(config, db: sessionmaker[Session]) -> TestClient:
    return TestClient(create_app(config, db))


@pytest.fixture
def stored(client, db: sessionmaker[Session]) -> dict:
    with db.begin() as session:
        source = session.query(SourceRepository).filter_by(name="payment-config").one()
        target = session.query(DocumentationTarget).filter_by(name="customer-docs").one()
        session.add(SectionIndex(target_id=target.id, path="guide/payments.md", section_id="#Payment time limit",
                                 heading="Payment time limit", level=2, text="30 s", file_version=C))
        event = ChangeEvent(source_repository_id=source.id, version_before=A, version_after=B,
                            description_masked="Give customers more time to pay")
        session.add(event)
        session.flush()
        limit = KeyChange(change_event_id=event.id, position=0, file="config/payment.yaml",
                          key_path=["payment", "timeout_seconds"], type="modified", old_value_masked="30",
                          new_value_masked="60")
        session.add(limit)

        old = Proposal(target="customer-docs", document_path="guide/payments.md", state="superseded",
                       owner_team="team-b")
        session.add(old)
        session.flush()
        proposal = Proposal(target="customer-docs", document_path="guide/payments.md", state="ready_for_review",
                            owner_team="team-b", revision=3)
        session.add(proposal)
        session.flush()
        old.superseded_by_id = proposal.id
        session.add(ProposalChange(proposal_id=proposal.id, change_event_id=event.id))
        first = ProposalVersion(proposal_id=proposal.id, number=1, reason="first", document_fingerprint="f1")
        second = ProposalVersion(proposal_id=proposal.id, number=2, reason="wrong_text",
                                 reason_comment="Say one minute.", document_fingerprint="f2")
        session.add_all([first, second])
        session.flush()
        session.add(SectionEdit(version_id=first.id, section_id="#Payment time limit", heading="Payment time limit",
                                link_sources=["search"], old_text="After 30 s.\n", proposed_text="After 60 s.\n",
                                key_change_ids=[limit.id], problems=["correctness"]))
        edit = SectionEdit(version_id=second.id, section_id="#Payment time limit", heading="Payment time limit",
                           link_sources=["catalog", "search"], old_text="After 30 s.\n",
                           proposed_text="After one minute.\n", final_text="After 1 minute.\n",
                           new_heading="Payment window", section_fingerprint="s1",
                           key_change_ids=[limit.id], problems=["correctness", "up_to_dateness"])
        kept = SectionEdit(version_id=second.id, section_id="#Currency", heading="Currency", link_sources=["search"],
                           old_text="EUR.\n", no_edit_needed=True, no_edit_reason="Not about time.")
        secret = SectionEdit(version_id=second.id, section_id="#Keys", heading="Keys", link_sources=["search"],
                             old_text="key = ***\n", excluded_reason="contains a value that looks like a secret; edit by hand")
        session.add_all([edit, kept, secret])
        session.flush()
        session.add_all([
            Marking(section_edit_id=edit.id, kind="observation", text="one minute", justification="60 s of k1"),
            Marking(section_edit_id=edit.id, kind="added_by_check", text="1", justification="occurs in no input"),
            ValueSource(section_edit_id=edit.id, value="one minute", input="key change config/payment.yaml payment.timeout_seconds"),
            CheckWarning(section_edit_id=edit.id, check=5, detail="only 40 % of the words of the old text are kept"),
            Hint(version_id=second.id, section_id="#Support", reason="May mention the limit.", outcome="added"),
            Question(version_id=second.id, text="Does it apply to transfers?"),
        ])

        draft = Proposal(target="customer-docs", document_path="ops/database.md", state="draft",
                         owner_team=None, failure_reason="the answer of the model failed validation")
        other = Proposal(target="customer-docs", document_path="guide/shipping.md", state="needs_context",
                         owner_team="team-c")
        session.add_all([draft, other])
        session.flush()
        session.add(Hint(version_id=second.id, section_id="#Fees", reason="Names the limit.",
                         outcome="in_another_proposal", other_proposal_id=other.id))
        session.flush()
        return {"event": event.id, "key_change": limit.id, "old": old.id, "proposal": proposal.id,
                "draft": draft.id, "other": other.id, "event_code": event.code, "old_code": old.code,
                "proposal_code": proposal.code, "draft_code": draft.code, "other_code": other.code}


def test_the_teams_are_the_owners_and_the_default_team(client: TestClient, stored: dict) -> None:
    assert client.get("/api/teams").json() == ["team-b", "team-c", "team-docs"]


def test_the_list_is_newest_first_with_what_the_screen_needs(client: TestClient, stored: dict) -> None:
    items = client.get("/api/proposals").json()
    assert [uuid.UUID(i["id"]) for i in items] == [stored["other"], stored["draft"], stored["proposal"], stored["old"]]
    proposal = next(i for i in items if uuid.UUID(i["id"]) == stored["proposal"])
    assert (proposal["target"], proposal["document_path"], proposal["owner_team"], proposal["state"]) == (
        "customer-docs", "guide/payments.md", "team-b", "ready_for_review")
    assert proposal["edited_section_count"] == 1
    assert proposal["changes"] == [{"id": str(stored["event"]), "code": stored["event_code"],
                                    "repository": "payment-config"}]
    assert {"created_at", "updated_at", "failure_reason", "replay"} <= set(proposal)
    draft = next(i for i in items if uuid.UUID(i["id"]) == stored["draft"])
    assert (draft["edited_section_count"], draft["failure_reason"]) == (0, "the answer of the model failed validation")


def test_the_list_is_filtered_by_team_and_states(client: TestClient, stored: dict) -> None:
    ids = lambda query: [uuid.UUID(i["id"]) for i in client.get(f"/api/proposals{query}").json()]  # noqa: E731
    assert ids("?team=team-b") == [stored["proposal"], stored["old"]]
    assert ids("?state=ready_for_review&state=needs_context") == [stored["other"], stored["proposal"]]
    assert ids("?team=team-b&state=ready_for_review") == [stored["proposal"]]
    assert client.get("/api/proposals?state=nonsense").status_code == 400


def test_the_detail_has_the_last_version_with_every_section(client: TestClient, stored: dict) -> None:
    detail = client.get(f"/api/proposals/{stored['proposal_code']}").json()
    assert (uuid.UUID(detail["id"]), detail["code"], detail["state"], detail["owner_team"], detail["revision"]) == (
        stored["proposal"], stored["proposal_code"], "ready_for_review", "team-b", 3)
    assert detail["version"] == {"number": 2, "reason": "wrong_text", "reason_comment": "Say one minute.",
                                 "created_at": detail["version"]["created_at"]}
    assert [(v["number"], v["reason"]) for v in detail["versions"]] == [(1, "first"), (2, "wrong_text")]
    edit, kept, secret = detail["sections"]
    assert (edit["section_id"], edit["heading"], edit["new_heading"]) == ("#Payment time limit", "Payment time limit", "Payment window")
    assert (edit["old_text"], edit["proposed_text"], edit["final_text"]) == ("After 30 s.\n", "After one minute.\n", "After 1 minute.\n")
    assert edit["link_sources"] == ["catalog", "search"]
    assert edit["problems"] == ["correctness", "up_to_dateness"]
    assert edit["key_changes"] == [{"id": str(stored["key_change"]), "change_code": stored["event_code"],
                                    "file": "config/payment.yaml", "key": "payment.timeout_seconds",
                                    "type": "modified", "old_value": "30", "new_value": "60"}]
    assert edit["markings"] == [{"kind": "observation", "text": "one minute", "justification": "60 s of k1"},
                                {"kind": "added_by_check", "text": "1", "justification": "occurs in no input"}]
    assert edit["value_sources"] == [{"value": "one minute", "input": "key change config/payment.yaml payment.timeout_seconds"}]
    assert edit["warnings"] == [{"check": 5, "detail": "only 40 % of the words of the old text are kept"}]
    assert (kept["no_edit_needed"], kept["no_edit_reason"], kept["proposed_text"]) == (True, "Not about time.", None)
    assert secret["excluded_reason"] == "contains a value that looks like a secret; edit by hand"
    assert sorted((h["section_id"], h["reason"], h["outcome"], h["other_proposal"]) for h in detail["hints"]) == [
        ("#Fees", "Names the limit.", "in_another_proposal", stored["other_code"]),
        ("#Support", "May mention the limit.", "added", None)]
    assert [(q["text"], q["answer"]) for q in detail["questions"]] == [("Does it apply to transfers?", None)]


def test_the_detail_links_the_changes_the_document_and_the_related_proposals(client: TestClient, stored: dict) -> None:
    detail = client.get(f"/api/proposals/{stored['proposal_code']}").json()
    assert detail["changes"] == [{"id": str(stored["event"]), "code": stored["event_code"],
                                  "repository": "payment-config", "version_before": A,
                                  "version_after": B, "commit_link": f"https://git.example.com/pc/-/commit/{B}",
                                  "description": "Give customers more time to pay"}]
    assert detail["document_link"] == f"https://git.example.com/docs/-/blob/{C}/guide/payments.md"
    assert (detail["superseded_by"], detail["supersedes"]) == (None, [stored["old_code"]])
    old = client.get(f"/api/proposals/{stored['old_code']}").json()
    assert (old["superseded_by"], old["supersedes"]) == (stored["proposal_code"], [])


def test_a_failed_draft_has_no_version(client: TestClient, stored: dict) -> None:
    detail = client.get(f"/api/proposals/{stored['draft_code']}").json()
    assert (detail["version"], detail["versions"], detail["sections"]) == (None, [], [])
    assert detail["failure_reason"] == "the answer of the model failed validation"
    assert detail["document_link"] is None


def test_a_written_proposal_links_its_commit(client: TestClient, stored: dict, db) -> None:
    assert client.get(f"/api/proposals/{stored['proposal_code']}").json()["written"] is None
    with db.begin() as session:
        proposal = session.get(Proposal, stored["proposal"])
        proposal.state = "accepted"
        session.add(Revision(proposal_id=proposal.id, commit="d" * 40))
    written = client.get(f"/api/proposals/{stored['proposal_code']}").json()["written"]
    assert written["commit"] == "d" * 40
    assert written["commit_link"] == "https://git.example.com/docs/-/commit/" + "d" * 40
    assert written["written_at"]


def test_an_earlier_version_is_read_the_same_way(client: TestClient, stored: dict) -> None:
    first = client.get(f"/api/proposals/{stored['proposal_code']}/versions/1").json()
    assert first["version"]["number"] == 1
    [section] = first["sections"]
    assert (section["proposed_text"], section["link_sources"], section["problems"]) == ("After 60 s.\n", ["search"], ["correctness"])
    assert (first["hints"], first["questions"]) == ([], [])


def test_unknown_proposals_and_versions_are_404(client: TestClient, stored: dict) -> None:
    for path in ("/api/proposals/ARI-P999999", f"/api/proposals/{stored['proposal_code']}/versions/9"):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json()["error"] == "not_found"


# --- the overview and detail screens ----------------------------------------------------------


def test_the_counts_of_a_team_name_every_state(client: TestClient, stored: dict) -> None:
    response = client.get("/api/proposals/counts?team=team-b")
    assert response.status_code == 200
    counts = response.json()
    assert set(counts) == {s.value for s in ProposalState}
    assert (counts["ready_for_review"], counts["superseded"], counts["needs_context"]) == (1, 1, 0)
    assert client.get("/api/proposals/counts").json()["needs_context"] == 1


@pytest.fixture
def prepared(stored: dict, db) -> dict:
    with db.begin() as session:
        event = session.get(ChangeEvent, stored["event"])
        event.outcome = ChangeOutcome.DOCUMENTS_PROCESSED.value
        prepare = Job(type=JobType.PREPARE_PROPOSAL.value, state=JobState.DONE.value, attempts=1,
                      payload={"change_event_id": str(event.id), "target": "customer-docs",
                               "document_path": "guide/payments.md"})
        other = Job(type=JobType.PREPARE_PROPOSAL.value, state=JobState.DONE.value, attempts=1,
                    payload={"change_event_id": str(event.id), "target": "customer-docs", "document_path": "faq.md"})
        session.add_all([prepare, other])
        session.flush()
        session.add_all([
            DocumentResult(change_event_id=event.id, target="customer-docs", document_path="guide/payments.md",
                           outcome=DocumentOutcome.PROPOSAL.value, proposal_id=stored["proposal"]),
            DocumentResult(change_event_id=event.id, target="customer-docs", document_path="faq.md",
                           outcome=DocumentOutcome.UNPROCESSED.value, reason="no answer", reason_kind="failed"),
            ModelRequest(job_id=prepare.id, change_event_id=event.id, purpose="generate", model="m", settings={},
                         request={"parts": ["instructions"]}, response={"text": "{}"}),
            ModelRequest(job_id=other.id, change_event_id=event.id, purpose="generate", model="m", settings={},
                         request={"parts": ["instructions"]}, response={"text": "{}"}),
            Decision(proposal_id=stored["proposal"], action="reject", reason="no_documentation_needed",
                     comment="Not for customers."),
        ])
        session.flush()
        return {**stored, "prepare": prepare.id, "other": other.id}


def test_the_detail_has_the_line_of_its_change(client: TestClient, prepared: dict) -> None:
    detail = client.get(f"/api/proposals/{prepared['proposal_code']}").json()
    process = detail["process"]
    assert process["change_code"] == prepared["event_code"]
    assert [(b["document_path"], b["proposal_code"]) for b in process["branches"]] == [
        ("guide/payments.md", prepared["proposal_code"]), ("faq.md", None)]


def test_the_detail_has_the_jobs_and_requests_of_its_own_document(client: TestClient, prepared: dict) -> None:
    detail = client.get(f"/api/proposals/{prepared['proposal_code']}").json()
    assert [uuid.UUID(j["id"]) for j in detail["jobs"]] == [prepared["prepare"]]
    assert [uuid.UUID(r["job_id"]) for r in detail["model_requests"]] == [prepared["prepare"]]


def test_the_detail_has_the_decisions(client: TestClient, prepared: dict) -> None:
    [decision] = client.get(f"/api/proposals/{prepared['proposal_code']}").json()["decisions"]
    assert (decision["action"], decision["reason"], decision["comment"]) == (
        "reject", "no_documentation_needed", "Not for customers.")
    assert decision["decided_at"]


def test_a_proposal_without_a_change_has_no_line(client: TestClient, stored: dict) -> None:
    detail = client.get(f"/api/proposals/{stored['draft_code']}").json()
    assert (detail["process"], detail["jobs"], detail["decisions"]) == (None, [], [])
