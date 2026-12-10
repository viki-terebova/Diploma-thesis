"""What a signed-in person sees of the proposals of the teams.

Requirements checked here:
- a member sees in the list, the counts, and the overview only the proposals of their teams; a proposal
  without an owner belongs to `default_team`; the administrator sees all proposals;
- a proposal of another team answers 404 like an unknown proposal, also for its versions and for every action,
  and an action on it changes nothing;
- the list of jobs and their counts leave out the jobs of proposals of other teams; other jobs stay visible;
- the teams a member can choose are their own teams; the administrator can choose all;
- a decision records who made it and the detail names that person; without sign-in it names nobody.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.configuration import AriadneConfig
from ariadne_doc_assistant.jobs import queue
from ariadne_doc_assistant.storage.enums import JobType
from ariadne_doc_assistant.storage.models import Decision, Job, Proposal, ProposalVersion, SectionEdit
from tests.oidcserver import CLIENT_SECRET, FakeIdentityProvider
from tests.test_sign_in import ADMIN, HEADER, MEMBER, Clock, sign_in, write_config

DOCS_MEMBER = {"sub": "u-3", "name": "Dana Docs", "groups": ["/team-docs"], "roles": []}


@pytest.fixture
def provider():
    server = FakeIdentityProvider()
    yield server
    server.close()


@pytest.fixture
def config(tmp_path: Path, provider: FakeIdentityProvider, monkeypatch) -> AriadneConfig:
    monkeypatch.setenv("ARIADNE_TEST_OIDC_SECRET", CLIENT_SECRET)
    return write_config(tmp_path, provider.issuer)


def client_as(config: AriadneConfig, db: sessionmaker[Session], provider: FakeIdentityProvider,
              user: dict) -> TestClient:
    client = TestClient(create_app(config, db, clock=Clock()), base_url="https://testserver", headers=HEADER)
    sign_in(client, provider, user)
    return client


@pytest.fixture
def member(config, db, provider) -> TestClient:
    return client_as(config, db, provider, MEMBER)


@pytest.fixture
def admin(config, db, provider) -> TestClient:
    return client_as(config, db, provider, ADMIN)


def _proposal(session: Session, team: str | None, path: str, state: str = "ready_for_review") -> str:
    proposal = Proposal(target="customer-docs", document_path=path, state=state, owner_team=team, revision=3)
    session.add(proposal)
    session.flush()
    version = ProposalVersion(proposal_id=proposal.id, number=1, reason="first", document_fingerprint="f1")
    session.add(version)
    session.flush()
    session.add(SectionEdit(version_id=version.id, section_id="#Fees", heading="Fees", link_sources=["search"],
                            old_text="Fees are 1 %.\n", proposed_text="Fees are 2 %.\n"))
    queue.enqueue(session, JobType.WRITE_PROPOSAL, {"proposal_id": proposal.id})
    return proposal.code


@pytest.fixture
def stored(db: sessionmaker[Session]) -> dict[str, str]:
    with db.begin() as session:
        codes = {
            "own": _proposal(session, "team-b", "guide/own.md"),
            "other": _proposal(session, "team-x", "guide/other.md"),
            "docs": _proposal(session, "team-docs", "guide/docs.md"),
            "no_owner": _proposal(session, None, "guide/no-owner.md"),
        }
        queue.enqueue(session, JobType.PROCESS_TRIGGER, {"trigger_id": "00000000-0000-0000-0000-000000000001"})
    return codes


def proposal(db, code: str) -> Proposal:
    with db() as session:
        return session.scalars(select(Proposal).where(Proposal.code == code)).one()


def listed(client: TestClient) -> set[str]:
    response = client.get("/api/proposals")
    assert response.status_code == 200
    return {p["code"] for p in response.json()}


def overview_proposals(client: TestClient) -> set[str]:
    response = client.get("/api/overview")
    assert response.status_code == 200
    return {c["code"] for lane in response.json()["lanes"] for c in lane["cards"] if c["kind"] == "proposal"}


def test_a_member_lists_only_the_proposals_of_their_teams(member, stored) -> None:
    assert listed(member) == {stored["own"]}


def test_a_member_cannot_list_another_team_by_its_name(member, stored) -> None:
    assert member.get("/api/proposals", params={"team": "team-x"}).json() == []
    assert sum(member.get("/api/proposals/counts", params={"team": "team-x"}).json().values()) == 0


def test_a_proposal_without_an_owner_belongs_to_the_default_team(config, db, provider, stored) -> None:
    docs = client_as(config, db, provider, DOCS_MEMBER)
    assert listed(docs) == {stored["docs"], stored["no_owner"]}
    detail = docs.get(f"/api/proposals/{stored['no_owner']}")
    assert detail.status_code == 200
    assert detail.json()["may_act"] is True


def test_the_administrator_lists_all_proposals(admin, stored) -> None:
    assert listed(admin) == set(stored.values())


def test_the_counts_count_only_the_proposals_of_the_member(member, admin, stored) -> None:
    assert member.get("/api/proposals/counts").json()["ready_for_review"] == 1
    assert admin.get("/api/proposals/counts").json()["ready_for_review"] == len(stored)


def test_the_overview_shows_a_member_only_the_proposals_of_their_teams(member, admin, stored) -> None:
    assert overview_proposals(member) == {stored["own"]}
    assert overview_proposals(admin) == set(stored.values())


def test_a_member_sees_the_detail_of_their_team(member, stored) -> None:
    assert member.get(f"/api/proposals/{stored['own']}").status_code == 200


@pytest.mark.parametrize("path", ["/api/proposals/{code}", "/api/proposals/{code}/versions/1"])
def test_a_proposal_of_another_team_looks_unknown(member, stored, path) -> None:
    other = member.get(path.format(code=stored["other"]))
    unknown = member.get(path.format(code="ARI-P999999"))
    assert other.status_code == unknown.status_code == 404
    assert other.json()["error"] == unknown.json()["error"]


def test_the_administrator_sees_the_detail_of_any_team(admin, stored) -> None:
    assert admin.get(f"/api/proposals/{stored['other']}").status_code == 200


ACTIONS = [
    ("put", "sections/%23Fees", {"revision": 3, "final_text": "Fees are 2 percent.\n"}),
    ("post", "accept", {"revision": 3}),
    ("post", "reject", {"revision": 3, "reason": "no_documentation_needed"}),
    ("post", "new-version", {"revision": 3, "comment": "Say percent."}),
    ("post", "answers", {"revision": 3, "answers": []}),
    ("post", "reprocess", {"revision": 3}),
    ("post", "retry", {"revision": 3}),
    ("post", "cancel", {"revision": 3}),
]


@pytest.mark.parametrize("method, action, body", ACTIONS)
def test_no_action_reaches_a_proposal_of_another_team(member, db, stored, method, action, body) -> None:
    with db() as session:
        jobs_before = session.scalar(select(Job.id).order_by(Job.id.desc()).limit(1))
    response = getattr(member, method)(f"/api/proposals/{stored['other']}/{action}", json=body)
    assert response.status_code == 404
    other = proposal(db, stored["other"])
    assert (other.state, other.revision) == ("ready_for_review", 3)
    with db() as session:
        assert session.scalars(select(Decision).where(Decision.proposal_id == other.id)).all() == []
        assert session.scalar(select(Job.id).order_by(Job.id.desc()).limit(1)) == jobs_before


def jobs_of(client: TestClient) -> list[dict]:
    response = client.get("/api/jobs")
    assert response.status_code == 200
    return response.json()


def test_a_member_does_not_see_the_jobs_of_other_teams(member, stored) -> None:
    proposals = {j["proposal_code"] for j in jobs_of(member)}
    assert proposals == {stored["own"], None}
    assert sum(member.get("/api/jobs/counts").json().values()) == len(jobs_of(member))


def test_the_administrator_sees_all_jobs(admin, stored) -> None:
    assert {j["proposal_code"] for j in jobs_of(admin)} == set(stored.values()) | {None}
    assert sum(admin.get("/api/jobs/counts").json().values()) == len(stored) + 1


def test_a_member_chooses_only_their_teams(member, admin, stored) -> None:
    assert member.get("/api/teams").json() == ["team-b"]
    assert set(admin.get("/api/teams").json()) >= {"team-b", "team-x", "team-docs"}


def test_a_decision_names_who_made_it(member, stored) -> None:
    assert member.post(f"/api/proposals/{stored['own']}/accept", json={"revision": 3}).status_code == 202
    decisions = member.get(f"/api/proposals/{stored['own']}").json()["decisions"]
    assert [d["decided_by"] for d in decisions] == [MEMBER["name"]]


def test_without_sign_in_a_decision_names_nobody(tmp_path, db, stored) -> None:
    client = TestClient(create_app(write_config(tmp_path, None), db))
    assert client.post(f"/api/proposals/{stored['own']}/accept", json={"revision": 3}).status_code == 202
    decisions = client.get(f"/api/proposals/{stored['own']}").json()["decisions"]
    assert [d["decided_by"] for d in decisions] == [None]
