"""Rights of other groups on the documents of a team.

Requirements checked here:
- a member of the owner team, the administrator, and anyone without sign-in can grant another top-level group
  `view` or `review` on all documents of the team, change the right, and remove it; another member gets 403;
- a team cannot grant a right to itself, and an unknown right is refused (400); removing a grant that does not
  exist is 404;
- every grant, change, and removal is recorded with who made it and the old and the new right, newest first;
  setting the same right again records nothing; the record stays after the grant is removed;
- `view` lets the members of the group see the proposals of the team in the list, the counts, the detail, the
  overview, and the jobs, and the team among their teams; every action on them is 403 and changes nothing;
- `review` lets them act as the owner team;
- the detail of a proposal and the proposal card of the overview say whether the user may act;
- a grant to another group gives the member nothing, and a removed grant hides the proposals again;
- the detail and the list of a change, and the line in the detail of a proposal, leave out the documents,
  proposals, candidates, jobs, and model requests of proposals the user may not see, and keep the others;
  the administrator sees all.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.storage.enums import ChangeOutcome, DocumentOutcome, JobState, JobType
from ariadne_doc_assistant.storage.models import (
    Candidate,
    ChangeEvent,
    Decision,
    DocumentResult,
    Job,
    ModelRequest,
    Proposal,
    ProposalChange,
    SourceRepository,
)
from tests.test_sign_in import ADMIN, write_config
from tests.test_team_access import (  # noqa: F401  (fixtures)
    ACTIONS,
    admin,
    client_as,
    config,
    jobs_of,
    listed,
    member,
    overview_proposals,
    proposal,
    provider,
    stored,
)

X_MEMBER = {"sub": "u-4", "name": "Xena Owner", "groups": ["/team-x"], "roles": []}


@pytest.fixture
def owner(config, db, provider) -> TestClient:  # noqa: F811
    return client_as(config, db, provider, X_MEMBER)


def grant(client: TestClient, right: str, team: str = "team-x", group: str = "team-b"):
    return client.put(f"/api/teams/{team}/access/{group}", json={"right": right})


def remove(client: TestClient, team: str = "team-x", group: str = "team-b"):
    return client.delete(f"/api/teams/{team}/access/{group}")


def grants(client: TestClient, team: str = "team-x") -> dict[str, str]:
    response = client.get(f"/api/teams/{team}/access")
    assert response.status_code == 200
    return {g["group"]: g["right"] for g in response.json()}


def test_a_member_of_the_owner_team_grants_changes_and_removes_a_right(owner) -> None:
    response = grant(owner, "view")
    assert response.status_code == 200
    body = response.json()
    assert (body["group"], body["right"], body["granted_by"]) == ("team-b", "view", X_MEMBER["name"])
    assert body["granted_at"]
    assert grants(owner) == {"team-b": "view"}
    assert grant(owner, "review").status_code == 200
    assert grants(owner) == {"team-b": "review"}
    assert remove(owner).status_code == 204
    assert grants(owner) == {}


def test_the_administrator_manages_the_rights_of_any_team(admin) -> None:  # noqa: F811
    assert grant(admin, "view").json()["granted_by"] == ADMIN["name"]
    assert grants(admin) == {"team-b": "view"}
    assert remove(admin).status_code == 204


def test_without_sign_in_anyone_manages_rights(tmp_path, db, stored) -> None:  # noqa: F811
    client = TestClient(create_app(write_config(tmp_path, None), db))
    response = grant(client, "view")
    assert response.status_code == 200
    assert response.json()["granted_by"] is None
    assert grants(client) == {"team-b": "view"}
    assert client.get(f"/api/proposals/{stored['other']}").json()["may_act"] is True


def test_another_member_cannot_see_or_change_the_rights_of_a_team(owner, member) -> None:  # noqa: F811
    grant(owner, "view")
    responses = [member.get("/api/teams/team-x/access"), grant(member, "review"), remove(member),
                 member.get("/api/teams/team-x/access/history")]
    assert [r.status_code for r in responses] == [403] * 4
    assert responses[1].json()["error"] == "forbidden"
    assert grants(owner) == {"team-b": "view"}


def test_a_team_cannot_grant_itself_and_the_right_must_be_known(owner) -> None:
    assert grant(owner, "view", group="team-x").status_code == 400
    assert grant(owner, "admin").status_code == 400
    assert grants(owner) == {}


def test_removing_a_grant_that_does_not_exist_is_404(owner) -> None:
    response = remove(owner)
    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


def test_every_change_of_a_right_is_recorded(owner, admin) -> None:  # noqa: F811
    grant(owner, "view")
    grant(owner, "view")
    grant(admin, "review")
    remove(owner)
    response = owner.get("/api/teams/team-x/access/history")
    assert response.status_code == 200
    history = response.json()
    assert [(h["group"], h["old_right"], h["new_right"], h["changed_by"]) for h in history] == [
        ("team-b", "review", None, X_MEMBER["name"]),
        ("team-b", "view", "review", ADMIN["name"]),
        ("team-b", None, "view", X_MEMBER["name"]),
    ]
    assert all(h["changed_at"] for h in history)


def test_view_lets_the_group_see_the_proposals_of_the_team(owner, member, stored) -> None:  # noqa: F811
    grant(owner, "view")
    assert listed(member) == {stored["own"], stored["other"]}
    assert member.get("/api/proposals/counts").json()["ready_for_review"] == 2
    assert overview_proposals(member) == {stored["own"], stored["other"]}
    assert member.get(f"/api/proposals/{stored['other']}").status_code == 200
    assert {j["proposal_code"] for j in jobs_of(member)} == {stored["own"], stored["other"], None}
    assert member.get("/api/teams").json() == ["team-b", "team-x"]


@pytest.mark.parametrize("method, action, body", ACTIONS)
def test_view_allows_no_action(owner, member, db, stored, method, action, body) -> None:  # noqa: F811
    grant(owner, "view")
    with db() as session:
        jobs_before = session.scalar(select(Job.id).order_by(Job.id.desc()).limit(1))
    response = getattr(member, method)(f"/api/proposals/{stored['other']}/{action}", json=body)
    assert response.status_code == 403
    assert response.json()["error"] == "forbidden"
    other = proposal(db, stored["other"])
    assert (other.state, other.revision) == ("ready_for_review", 3)
    with db() as session:
        assert session.scalars(select(Decision).where(Decision.proposal_id == other.id)).all() == []
        assert session.scalar(select(Job.id).order_by(Job.id.desc()).limit(1)) == jobs_before


@pytest.mark.parametrize("method, action, body", ACTIONS)
def test_review_lets_the_group_act(owner, member, stored, method, action, body) -> None:  # noqa: F811
    grant(owner, "review")
    response = getattr(member, method)(f"/api/proposals/{stored['other']}/{action}", json=body)
    assert response.status_code not in (403, 404)


def test_review_lets_the_group_accept(owner, member, stored) -> None:  # noqa: F811
    grant(owner, "review")
    assert member.post(f"/api/proposals/{stored['other']}/accept", json={"revision": 3}).status_code == 202


def may_act(client: TestClient, code: str) -> bool:
    detail = client.get(f"/api/proposals/{code}").json()["may_act"]
    lanes = client.get("/api/overview").json()["lanes"]
    [card] = [c for lane in lanes for c in lane["cards"] if c["kind"] == "proposal" and c["code"] == code]
    assert card["may_act"] == detail
    return detail


def test_the_detail_and_the_overview_say_whether_the_user_may_act(owner, member, admin, stored) -> None:  # noqa: F811
    grant(owner, "view")
    assert may_act(member, stored["own"]) is True
    assert may_act(member, stored["other"]) is False
    assert may_act(admin, stored["other"]) is True
    grant(owner, "review")
    assert may_act(member, stored["other"]) is True


def test_a_grant_to_another_group_gives_the_member_nothing(owner, member, stored) -> None:  # noqa: F811
    grant(owner, "review", group="team-c")
    assert listed(member) == {stored["own"]}
    assert member.get(f"/api/proposals/{stored['other']}").status_code == 404


def test_a_removed_grant_hides_the_proposals_again(owner, member, stored) -> None:  # noqa: F811
    grant(owner, "view")
    remove(owner)
    assert listed(member) == {stored["own"]}
    assert member.get(f"/api/proposals/{stored['other']}").status_code == 404
    assert member.get("/api/teams").json() == ["team-b"]


@pytest.fixture
def change(member, db: sessionmaker[Session], stored) -> dict:  # noqa: F811
    """One change event with a document of team-b and a document of team-x, each with its proposal."""
    with db.begin() as session:
        source = session.scalars(select(SourceRepository).where(SourceRepository.name == "payment-config")).one()
        event = ChangeEvent(source_repository_id=source.id, version_before="a" * 40, version_after="b" * 40,
                            changed_files=["config/payment.yaml"], description_masked="Raise the fee",
                            outcome=ChangeOutcome.DOCUMENTS_PROCESSED.value)
        session.add(event)
        session.flush()
        jobs: dict[str, set[uuid.UUID]] = {}
        for name, path in {"own": "guide/own.md", "other": "guide/other.md"}.items():
            found = session.scalars(select(Proposal).where(Proposal.code == stored[name])).one()
            prepare = Job(type=JobType.PREPARE_PROPOSAL.value, state=JobState.DONE.value, attempts=1,
                          payload={"change_event_id": str(event.id), "target": "customer-docs", "document_path": path,
                                   "new_section": False})
            session.add_all([
                ProposalChange(proposal_id=found.id, change_event_id=event.id),
                Candidate(change_event_id=event.id, target="customer-docs", document_path=path, section_id="#Fees",
                          rank=0.5, found_by=["search"], selected=True, reason="States the fee."),
                DocumentResult(change_event_id=event.id, target="customer-docs", document_path=path,
                               outcome=DocumentOutcome.PROPOSAL.value, proposal_id=found.id),
                prepare,
            ])
            session.flush()
            session.add(ModelRequest(job_id=prepare.id, change_event_id=event.id, purpose="generate", model="m",
                                     settings={}, request={"parts": []}))
            write = set(session.scalars(select(Job.id).where(Job.payload["proposal_id"].astext == str(found.id))))
            jobs[name] = {prepare.id} | write
        return {"code": event.code, "jobs": jobs}


def documents(detail: dict) -> dict[str, set[str]]:
    return {
        "results": {r["document_path"] for r in detail["document_results"]},
        "candidates": {c["document_path"] for c in detail["candidates"]},
        "branches": {b["document_path"] for b in detail["process"]["branches"]},
        "marks": {d["document_path"] for d in detail["documents"]},
    }


def test_a_change_hides_what_the_member_may_not_see(member, change, stored) -> None:  # noqa: F811
    detail = member.get(f"/api/changes/{change['code']}").json()
    assert documents(detail) == {key: {"guide/own.md"} for key in ("results", "candidates", "branches", "marks")}
    assert {p["code"] for p in detail["proposals"]} == {stored["own"]}
    jobs = {uuid.UUID(j["id"]) for j in detail["jobs"]}
    assert change["jobs"]["own"] <= jobs
    assert not change["jobs"]["other"] & jobs
    assert {uuid.UUID(m["job_id"]) for m in detail["model_requests"]} <= change["jobs"]["own"]
    [summary] = [c for c in member.get("/api/changes").json() if c["code"] == change["code"]]
    assert {d["document_path"] for d in summary["documents"]} == {"guide/own.md"}


def test_the_line_of_a_proposal_hides_the_documents_of_other_teams(member, change, stored) -> None:  # noqa: F811
    process = member.get(f"/api/proposals/{stored['own']}").json()["process"]
    assert {b["document_path"] for b in process["branches"]} == {"guide/own.md"}


def test_a_view_grant_shows_the_documents_of_the_team_in_a_change(owner, member, change) -> None:  # noqa: F811
    grant(owner, "view")
    detail = member.get(f"/api/changes/{change['code']}").json()
    both = {"guide/own.md", "guide/other.md"}
    assert documents(detail) == {key: both for key in ("results", "candidates", "branches", "marks")}


def test_the_administrator_sees_all_of_a_change(admin, change) -> None:  # noqa: F811
    detail = admin.get(f"/api/changes/{change['code']}").json()
    both = {"guide/own.md", "guide/other.md"}
    assert documents(detail) == {key: both for key in ("results", "candidates", "branches", "marks")}
    assert {uuid.UUID(m["job_id"]) for m in detail["model_requests"]} == {
        j for name in ("own", "other") for j in change["jobs"][name]} & {
        uuid.UUID(m["job_id"]) for m in detail["model_requests"]}
    assert len(detail["model_requests"]) == 2
