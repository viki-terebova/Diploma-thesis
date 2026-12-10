"""Automatic acceptance of a clean proposal.

Requirements checked here, with fake connectors and a fake model:
- when the owner team has turned automatic acceptance on, a proposal that step 8 routes to review without a
  warning of the checks, a marked part, an open hint, a question, or a new section of a gap, and that is not
  replayed, and none of whose sections was left out (a secret, or no longer in the document), is accepted at once: every proposed text becomes the final text, the proposal moves to `applying`,
  the job that writes it is created, and the decision is automatic, without a person, and names the change of
  the setting that turned it on last;
- a hint that was only shown, that belongs to another open proposal, or that could not be prepared keeps the
  proposal for a person; a hint whose section was added does not;
- the setting of another team, a setting that is off, and no setting at all keep the proposal for a person;
- a proposal processed again is accepted automatically too; a new version generated after an answer or after
  *wrong text* never is;
- proposals waiting for review when the setting is turned on stay as they are.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.storage.models import (
    CheckWarning,
    Decision,
    Job,
    Marking,
    Proposal,
    ProposalVersion,
    SectionEdit,
    TeamSetting,
    TeamSettingChange,
)
from tests.test_prepare_proposal import (
    DOCUMENT,
    HEAD_DOCUMENT,
    TARGET,
    FakeDocs,
    FakeModel,
    VersionedDocs,
    add_event,
    add_replayed_event,
    edit,
    hints_of,
    outdated_proposal,
    result_of,
    run,
    run_again,
)
from tests.test_prepare_proposal import config  # noqa: F401  (fixture)
from tests.test_regenerate import again, answered, prepared, wrong_text

CLEAN = {"sections": [edit("s1", markings=[])], "questions": [], "hints": []}
SUPPORT = "Write to support within 60 seconds.\n"


def switch(session: Session, enabled: bool = True, team: str = "team-c") -> TeamSettingChange:
    setting = session.scalars(select(TeamSetting).where(TeamSetting.owner_team == team)).one_or_none()
    old = setting is not None and setting.auto_accept
    if setting is None:
        session.add(TeamSetting(owner_team=team, auto_accept=enabled))
    else:
        setting.auto_accept = enabled
    change = TeamSettingChange(owner_team=team, old_auto_accept=old, new_auto_accept=enabled)
    session.add(change)
    session.flush()
    return change


def prepare(session: Session, config, *answers, sections=("#Payment time limit",), new_section=False,
            docs=None) -> Proposal:
    event = add_event(session, *sections)
    run(session, config, event, FakeModel(*answers), docs=docs, new_section=new_section)
    return session.get(Proposal, result_of(session, event).proposal_id)


def decisions(session: Session, proposal: Proposal) -> list[Decision]:
    return list(session.scalars(select(Decision).where(Decision.proposal_id == proposal.id)))


def write_jobs(session: Session, proposal: Proposal) -> list[Job]:
    return [j for j in session.scalars(select(Job).where(Job.type == "write_proposal"))
            if j.payload["proposal_id"] == str(proposal.id)]


def last_edits(session: Session, proposal: Proposal) -> list[SectionEdit]:
    version = session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == proposal.id)
                              .order_by(ProposalVersion.number.desc()).limit(1)).one()
    return list(session.scalars(select(SectionEdit).where(SectionEdit.version_id == version.id)))


def assert_accepted(session: Session, proposal: Proposal, change: TeamSettingChange) -> None:
    assert proposal.state == "applying"
    [decision] = decisions(session, proposal)
    assert (decision.action, decision.automatic, decision.decided_by, decision.setting_change_id) == (
        "accept", True, None, change.id)
    for section in last_edits(session, proposal):
        if section.proposed_text is not None:
            assert section.final_text == section.proposed_text
    assert len(write_jobs(session, proposal)) == 1


def assert_for_a_person(session: Session, proposal: Proposal, state: str = "ready_for_review") -> None:
    assert proposal.state == state
    assert decisions(session, proposal) == []
    assert write_jobs(session, proposal) == []
    assert all(section.final_text is None for section in last_edits(session, proposal))


def warnings_and_markings(session: Session, proposal: Proposal) -> tuple[list, list]:
    ids = [s.id for s in last_edits(session, proposal)]
    warnings = list(session.scalars(select(CheckWarning).where(CheckWarning.section_edit_id.in_(ids))))
    markings = list(session.scalars(select(Marking).where(Marking.section_edit_id.in_(ids))))
    return warnings, markings


# --- step 8 ------------------------------------------------------------------------------------


def test_a_clean_proposal_of_a_team_with_automatic_acceptance_is_accepted(session: Session, config) -> None:
    change = switch(session)
    proposal = prepare(session, config, CLEAN)
    assert proposal.owner_team == "team-c"
    assert_accepted(session, proposal, change)


def test_the_decision_names_the_change_that_turned_the_setting_on_last(session: Session, config) -> None:
    switch(session)
    switch(session, enabled=False)
    last = switch(session)
    proposal = prepare(session, config, CLEAN)
    assert_accepted(session, proposal, last)


def test_without_a_setting_a_clean_proposal_waits_for_a_person(session: Session, config) -> None:
    assert_for_a_person(session, prepare(session, config, CLEAN))


def test_a_setting_that_is_off_keeps_the_proposal_for_a_person(session: Session, config) -> None:
    switch(session)
    switch(session, enabled=False)
    assert_for_a_person(session, prepare(session, config, CLEAN))


def test_the_setting_of_another_team_keeps_the_proposal_for_a_person(session: Session, config) -> None:
    switch(session, team="team-docs")
    assert_for_a_person(session, prepare(session, config, CLEAN))


def test_a_warning_of_the_checks_keeps_the_proposal_for_a_person(session: Session, config) -> None:
    switch(session)
    text = "Unpaid orders are cancelled after 60 seconds, not 30 seconds.\n"
    proposal = prepare(session, config, {"sections": [edit("s1", text=text, markings=[])], "questions": [], "hints": []})
    warnings, _ = warnings_and_markings(session, proposal)
    assert warnings
    assert_for_a_person(session, proposal)


def test_a_marked_part_keeps_the_proposal_for_a_person(session: Session, config) -> None:
    switch(session)
    proposal = prepare(session, config, {"sections": [edit("s1")], "questions": [], "hints": []})
    warnings, markings = warnings_and_markings(session, proposal)
    assert warnings == [] and markings
    assert_for_a_person(session, proposal)


def test_a_question_keeps_the_proposal_for_a_person(session: Session, config) -> None:
    switch(session)
    questions = {"sections": [edit("s1", markings=[])], "questions": ["Does it apply to bank transfers?"], "hints": []}
    assert_for_a_person(session, prepare(session, config, questions), state="needs_context")


def test_a_new_section_of_a_gap_keeps_the_proposal_for_a_person(session: Session, config) -> None:
    switch(session)
    new = edit("new", new_heading="Payment window", markings=[])
    proposal = prepare(session, config, {"sections": [new], "questions": [], "hints": []}, sections=(),
                       new_section=True)
    assert_for_a_person(session, proposal)


def test_a_section_left_out_for_a_secret_keeps_the_proposal_for_a_person(session: Session, config) -> None:
    switch(session)
    proposal = prepare(session, config, CLEAN, sections=("#Payment time limit", "#Keys"))
    assert any(s.excluded_reason for s in last_edits(session, proposal))
    assert_for_a_person(session, proposal)


def test_a_section_no_longer_in_the_document_keeps_the_proposal_for_a_person(session: Session, config) -> None:
    switch(session)
    proposal = prepare(session, config, CLEAN, sections=("#Payment time limit", "#Refunds"))
    assert any(s.excluded_reason for s in last_edits(session, proposal))
    assert_for_a_person(session, proposal)


def test_a_replayed_proposal_is_never_accepted_automatically(session: Session, config) -> None:
    switch(session)
    event = add_replayed_event(session, {TARGET: "old"})
    run(session, config, event, FakeModel(CLEAN), docs=VersionedDocs({"h1": HEAD_DOCUMENT, "old": DOCUMENT}))
    proposal = session.get(Proposal, result_of(session, event).proposal_id)
    assert proposal.replay is True
    assert_for_a_person(session, proposal)


def hinting() -> dict:
    return {"sections": [edit("s1", markings=[])], "questions": [],
            "hints": [{"ref": "o3", "reason": "May mention the limit."}]}


def test_a_proposal_whose_hinted_section_was_added_is_accepted(session: Session, config) -> None:
    change = switch(session)
    both = {"sections": [edit("s1", markings=[]), edit("s2", text=SUPPORT, markings=[])], "questions": [], "hints": []}
    proposal = prepare(session, config, hinting(), both)
    assert [h[2] for h in hints_of(session, proposal.id)] == ["added"]
    assert_accepted(session, proposal, change)


def test_a_hint_that_was_only_shown_keeps_the_proposal_for_a_person(session: Session, config) -> None:
    switch(session)
    both = {"sections": [edit("s1", markings=[]), edit("s2", text=SUPPORT, markings=[])], "questions": [],
            "hints": [{"ref": "o1", "reason": "The title may name the limit."}]}
    proposal = prepare(session, config, hinting(), both)
    assert "only_shown" in [h[2] for h in hints_of(session, proposal.id)]
    assert_for_a_person(session, proposal)


def test_a_hint_of_another_open_proposal_keeps_the_proposal_for_a_person(session: Session, config) -> None:
    other = prepare(session, config, {"sections": [edit("s1", text=SUPPORT, markings=[])], "questions": [], "hints": []},
                    sections=("#Support",))
    switch(session)
    proposal = prepare(session, config, hinting())
    assert [h[2] for h in hints_of(session, proposal.id)] == ["in_another_proposal"]
    assert_for_a_person(session, proposal)
    assert_for_a_person(session, other)


def test_a_hint_that_could_not_be_prepared_keeps_the_proposal_for_a_person(session: Session, config) -> None:
    switch(session)
    secret = {"sections": [edit("s1", markings=[])], "questions": [],
              "hints": [{"ref": "o2", "reason": "May mention the limit."}]}
    proposal = prepare(session, config, secret)
    assert [h[2] for h in hints_of(session, proposal.id)] == ["could_not_be_prepared"]
    assert_for_a_person(session, proposal)


def test_proposals_waiting_when_the_setting_is_turned_on_stay_as_they_are(session: Session, config) -> None:
    waiting = prepare(session, config, CLEAN)
    switch(session)
    assert_for_a_person(session, waiting)


def test_a_proposal_processed_again_is_accepted_automatically(session: Session, config) -> None:
    event, old = outdated_proposal(session, config)
    change = switch(session)
    run_again(session, config, event, old, FakeModel(CLEAN),
              FakeDocs(text=DOCUMENT.replace("after 30 seconds", "after 45 seconds")))
    new = session.get(Proposal, result_of(session, event).proposal_id)
    assert new.id != old.id
    assert_accepted(session, new, change)


# --- a new version (regenerate) ----------------------------------------------------------------


def test_a_new_version_after_an_answer_is_never_accepted_automatically(session: Session, config) -> None:
    proposal = prepared(session, config)
    switch(session)
    payload = answered(session, config, proposal)
    again(session, config, payload, FakeModel(CLEAN))
    assert_for_a_person(session, proposal)


def test_a_new_version_after_wrong_text_is_never_accepted_automatically(session: Session, config) -> None:
    proposal = prepared(session, config, first=CLEAN)
    assert proposal.state == "ready_for_review"
    switch(session)
    payload = wrong_text(session, config, proposal)
    again(session, config, payload, FakeModel(CLEAN))
    assert_for_a_person(session, proposal)
