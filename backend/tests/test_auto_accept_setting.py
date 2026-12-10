"""The setting of automatic acceptance of a team.

Requirements checked here:
- the setting is off until someone turns it on;
- a member of the owner team, the administrator, and anyone without sign-in can turn it on and off; another
  member gets 403 and changes nothing;
- the setting says who changed it last and when;
- every change is recorded with who made it and the old and the new value, newest first; setting the same
  value again records nothing;
- the detail of a proposal says which decision was automatic.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.storage.models import Decision, TeamSettingChange
from tests.test_sign_in import ADMIN, write_config
from tests.test_team_access import (  # noqa: F401  (fixtures)
    admin,
    client_as,
    config,
    member,
    proposal,
    provider,
    stored,
)

X_MEMBER = {"sub": "u-4", "name": "Xena Owner", "groups": ["/team-x"], "roles": []}


@pytest.fixture
def owner(config, db, provider) -> TestClient:  # noqa: F811
    return client_as(config, db, provider, X_MEMBER)


def turn(client: TestClient, enabled: bool, team: str = "team-x"):
    return client.put(f"/api/teams/{team}/auto-accept", json={"enabled": enabled})


def setting(client: TestClient, team: str = "team-x") -> dict:
    response = client.get(f"/api/teams/{team}/auto-accept")
    assert response.status_code == 200
    return response.json()


def history(client: TestClient, team: str = "team-x") -> list[dict]:
    response = client.get(f"/api/teams/{team}/auto-accept/history")
    assert response.status_code == 200
    return response.json()


def test_the_setting_is_off_until_someone_turns_it_on(owner) -> None:
    assert setting(owner) == {"enabled": False, "changed_by": None, "changed_at": None}
    assert history(owner) == []


def test_a_member_of_the_owner_team_turns_it_on_and_off(owner) -> None:
    response = turn(owner, True)
    assert response.status_code == 200
    body = response.json()
    assert (body["enabled"], body["changed_by"]) == (True, X_MEMBER["name"])
    assert body["changed_at"]
    assert setting(owner)["enabled"] is True
    assert turn(owner, False).status_code == 200
    assert setting(owner)["enabled"] is False


def test_the_administrator_turns_it_on_for_any_team(admin) -> None:  # noqa: F811
    assert turn(admin, True).json()["changed_by"] == ADMIN["name"]
    assert setting(admin)["enabled"] is True


def test_without_sign_in_anyone_turns_it_on(tmp_path, db) -> None:
    client = TestClient(create_app(write_config(tmp_path, None), db))
    response = turn(client, True)
    assert response.status_code == 200
    assert response.json()["changed_by"] is None
    assert setting(client)["enabled"] is True


def test_another_member_cannot_see_or_change_the_setting(owner, member) -> None:  # noqa: F811
    turn(owner, True)
    responses = [member.get("/api/teams/team-x/auto-accept"), turn(member, False),
                 member.get("/api/teams/team-x/auto-accept/history")]
    assert [r.status_code for r in responses] == [403] * 3
    assert responses[1].json()["error"] == "forbidden"
    assert setting(owner)["enabled"] is True


def test_every_change_of_the_setting_is_recorded(owner, admin) -> None:  # noqa: F811
    turn(owner, True)
    turn(owner, True)
    turn(admin, False)
    records = history(owner)
    assert [(h["old_enabled"], h["new_enabled"], h["changed_by"]) for h in records] == [
        (True, False, ADMIN["name"]),
        (False, True, X_MEMBER["name"]),
    ]
    assert all(h["changed_at"] for h in records)


def test_the_detail_of_a_proposal_says_which_decision_was_automatic(owner, db: sessionmaker[Session],
                                                                      stored) -> None:  # noqa: F811
    proposal_id = proposal(db, stored["other"]).id
    with db.begin() as session:
        change = TeamSettingChange(owner_team="team-x", old_auto_accept=False, new_auto_accept=True)
        session.add(change)
        session.flush()
        session.add(Decision(proposal_id=proposal_id, action="accept", automatic=True, setting_change_id=change.id))
    detail = owner.get(f"/api/proposals/{stored['other']}").json()
    assert [(d["action"], d["automatic"], d["decided_by"]) for d in detail["decisions"]] == [("accept", True, None)]
