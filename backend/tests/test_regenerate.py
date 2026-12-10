"""The job *regenerate*: a new version of a proposal after the answers of the reviewer.

Requirements checked here, with fake connectors and a fake model:
- the request has the parts of the first request and a last part with the previous proposed text of every
  sent section and the questions with the answers;
- the new version is stored with the next number, the reason of the payload, and the current fingerprints;
  the requests to the model are stored with the version; the hints of the answer are only shown, without
  another round;
- the proposal moves to `ready_for_review`, to `needs_context` when the model asks again, or to `not_needed`
  when no section needs an edit anymore; the owner team stays;
- a value source may name an answer, and is stored with the question it answers;
- the new section of a gap is generated again as the new section, from the current text;
- a rejected answer, a request that is too large, or a document that cannot be prepared returns the proposal
  to the state of the payload with the reason; the previous version and the answers stay;
  so does the last failure of the job; a later success clears the reason;
- a proposal that is no longer a `draft` is not generated again; an unreachable model is left to the runner;
- on *wrong text*, the last part has the comment of the reviewer, and the reviewer's edited text, marked,
  instead of the proposed text; the new version stores the comment and starts without edits; a value source
  may name the comment; a failure returns the proposal to `ready_for_review`; only after a failure is the
  comment offered again;
- the running step: the job reports load, generate, check, and route in this order.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.configuration import ModelConfig
from ariadne_doc_assistant.jobs import progress
from ariadne_doc_assistant.model import ModelUnavailable
from ariadne_doc_assistant.storage.enums import ProposalState
from ariadne_doc_assistant.storage.models import (
    Hint,
    Job,
    ModelRequest,
    Proposal,
    ProposalVersion,
    Question,
    SectionEdit,
    ValueSource,
)
from ariadne_doc_assistant.workflow import review
from ariadne_doc_assistant.workflow.load import fingerprint
from ariadne_doc_assistant.workflow.regenerate import fail_regeneration, regenerate
from tests.test_prepare_proposal import (
    DOCUMENT,
    GOOD,
    FakeDocs,
    FakeModel,
    FakeSources,
    add_event,
    edit,
    result_of,
    run,
)
from tests.test_prepare_proposal import config  # noqa: F401  (fixture)

BANK = "Yes, bank transfers too."


def unchanged(ref: str) -> dict:
    return {"ref": ref, "no_edit_needed": True, "no_edit_reason": "Already correct.", "new_text": None,
            "new_heading": None, "changes": [], "problems": [], "markings": [], "value_sources": []}


def prepared(session: Session, config, first=GOOD, new_section=False) -> Proposal:
    event = add_event(session) if new_section else add_event(session, "#Payment time limit")
    run(session, config, event, FakeModel(first), new_section=new_section)
    return session.get(Proposal, result_of(session, event).proposal_id)


def answered(session: Session, config, proposal: Proposal, text: str = BANK) -> dict:
    [question] = session.scalars(select(Question).join(ProposalVersion, ProposalVersion.id == Question.version_id)
                                 .where(ProposalVersion.proposal_id == proposal.id))
    job = review.answer(session, config, proposal.id, proposal.revision, [(question.id, text)])
    session.flush()
    return session.get(Job, job.id).payload


def again(session: Session, config, payload: dict, model: FakeModel, docs=None) -> None:
    session.info["job_id"] = None
    regenerate(session, payload, config, FakeSources(), docs or FakeDocs(), model)


def versions(session: Session, proposal: Proposal) -> list[ProposalVersion]:
    return list(session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == proposal.id)
                                .order_by(ProposalVersion.number)))


def edits(session: Session, version: ProposalVersion) -> list[SectionEdit]:
    return list(session.scalars(select(SectionEdit).where(SectionEdit.version_id == version.id)))


ANSWERED = {"sections": [edit("s1", text="Unpaid orders, also by bank transfer, are cancelled after 60 seconds.\n")],
            "questions": [], "hints": []}


def test_the_request_ends_with_the_previous_version_and_the_answers(session: Session, config) -> None:
    proposal = prepared(session, config)
    first_request = list(session.scalars(select(ModelRequest)))[0].request["parts"]
    model = FakeModel(ANSWERED)
    again(session, config, answered(session, config, proposal), model)
    [parts] = model.requests
    assert parts[:4] == first_request
    last = parts[4]
    assert "Unpaid orders are cancelled after 60 seconds." in last
    assert "Does it apply to bank transfers?" in last and BANK in last


def test_a_new_version_is_stored_and_the_proposal_is_ready_for_review(session: Session, config) -> None:
    proposal = prepared(session, config)
    team = proposal.owner_team
    again(session, config, answered(session, config, proposal), FakeModel(ANSWERED))
    first, second = versions(session, proposal)
    assert (second.number, second.reason) == (2, "answer")
    [section] = edits(session, second)
    assert section.proposed_text == "Unpaid orders, also by bank transfer, are cancelled after 60 seconds.\n"
    assert section.section_fingerprint == fingerprint(section.old_text)
    assert (proposal.state, proposal.failure_reason, proposal.owner_team) == (
        ProposalState.READY_FOR_REVIEW, None, team)
    stored = session.scalars(select(ModelRequest).order_by(ModelRequest.id)).all()
    assert [r.proposal_version_id for r in stored] == [first.id, second.id]


def test_the_hints_of_a_new_version_are_only_shown(session: Session, config) -> None:
    proposal = prepared(session, config)
    model = FakeModel(ANSWERED | {"hints": [{"ref": "o3", "reason": "May mention the limit."}]})
    again(session, config, answered(session, config, proposal), model)
    assert len(model.requests) == 1
    _, second = versions(session, proposal)
    assert [(h.section_id, h.outcome, h.other_proposal_id)
            for h in session.scalars(select(Hint).where(Hint.version_id == second.id))] == [
        ("#Support", "only_shown", None)]


def test_a_new_question_waits_for_another_answer(session: Session, config) -> None:
    proposal = prepared(session, config)
    asks = ANSWERED | {"questions": ["Does it apply to cards?"]}
    again(session, config, answered(session, config, proposal), FakeModel(asks))
    _, second = versions(session, proposal)
    assert proposal.state == ProposalState.NEEDS_CONTEXT
    assert [q.text for q in session.scalars(select(Question).where(Question.version_id == second.id))] == [
        "Does it apply to cards?"]


def test_an_answer_that_needs_no_edit_ends_the_proposal_as_not_needed(session: Session, config) -> None:
    proposal = prepared(session, config)
    model = FakeModel({"sections": [unchanged("s1")], "questions": [], "hints": []})
    again(session, config, answered(session, config, proposal, "The limit does not change."), model)
    assert proposal.state == ProposalState.NOT_NEEDED


def test_a_value_source_may_name_the_answer(session: Session, config) -> None:
    proposal = prepared(session, config)
    cites = {"sections": [edit("s1", text="Unpaid orders, also by bank transfer, are cancelled after 60 seconds.\n",
                               value_sources=[{"value": "60", "input": "k1"}, {"value": "bank transfer", "input": "a1"}])],
             "questions": [], "hints": []}
    again(session, config, answered(session, config, proposal), FakeModel(cites))
    [section] = edits(session, versions(session, proposal)[1])
    sources = [v.input for v in session.scalars(select(ValueSource).where(ValueSource.section_edit_id == section.id))]
    assert "Does it apply to bank transfers?" in sources[1]


def test_the_new_section_of_a_gap_is_generated_again(session: Session, config) -> None:
    first = {"sections": [edit("new", new_heading="Payment window")], "questions": ["Does it apply to cards?"],
             "hints": []}
    proposal = prepared(session, config, first=first, new_section=True)
    model = FakeModel({"sections": [edit("new", text="Card payments are cancelled after 60 seconds.\n",
                                         new_heading="Payment window")], "questions": [], "hints": []})
    again(session, config, answered(session, config, proposal, "Yes, cards too."), model)
    assert "Unpaid orders are cancelled after 60 seconds." in model.requests[0][4]
    [section] = edits(session, versions(session, proposal)[1])
    assert (section.section_id, section.old_text, section.proposed_text) == (
        "#Payment window", None, "Card payments are cancelled after 60 seconds.\n")
    assert proposal.state == ProposalState.READY_FOR_REVIEW


def _kept(session: Session, proposal: Proposal) -> None:
    assert proposal.state == ProposalState.NEEDS_CONTEXT
    assert proposal.failure_reason
    assert len(versions(session, proposal)) == 1
    assert [q.answer for q in session.scalars(select(Question))] == [BANK]


@pytest.mark.parametrize("model, docs", [
    pytest.param(lambda: FakeModel("not JSON", "still not JSON"), lambda: None, id="rejected answer"),
    pytest.param(lambda: FakeModel(), lambda: FakeDocs(text=""), id="document cannot be prepared"),
])
def test_a_failure_returns_the_proposal_to_its_state_before_the_request(session: Session, config, model, docs) -> None:
    proposal = prepared(session, config)
    again(session, config, answered(session, config, proposal), model(), docs())
    _kept(session, proposal)


def test_a_request_that_is_too_large_returns_the_proposal(session: Session, config) -> None:
    proposal = prepared(session, config)
    payload = answered(session, config, proposal)
    small = config.model_copy(update={"models": [ModelConfig(name="m", max_request_tokens=10)]})
    model = FakeModel()
    again(session, small, payload, model)
    assert model.requests == []
    _kept(session, proposal)


def test_the_last_failure_of_the_job_returns_the_proposal(session: Session, config) -> None:
    proposal = prepared(session, config)
    payload = answered(session, config, proposal)
    with pytest.raises(ModelUnavailable):
        again(session, config, payload, FakeModel(ModelUnavailable("down")))
    fail_regeneration(session, payload, "the model is unreachable")
    _kept(session, proposal)
    assert proposal.failure_reason == "the model is unreachable"


def test_a_later_success_clears_the_reason(session: Session, config) -> None:
    proposal = prepared(session, config)
    payload = answered(session, config, proposal)
    again(session, config, payload, FakeModel("not JSON", "still not JSON"))
    again(session, config, answered(session, config, proposal), FakeModel(ANSWERED))
    assert (proposal.state, proposal.failure_reason) == (ProposalState.READY_FOR_REVIEW, None)


def test_a_proposal_that_is_no_longer_a_draft_is_not_generated_again(session: Session, config) -> None:
    proposal = prepared(session, config)
    payload = answered(session, config, proposal)
    proposal.state = ProposalState.SUPERSEDED.value
    model = FakeModel()
    again(session, config, payload, model)
    fail_regeneration(session, payload, "late")
    assert model.requests == []
    assert (proposal.state, len(versions(session, proposal))) == (ProposalState.SUPERSEDED, 1)
    assert proposal.failure_reason is None


def test_the_previous_document_is_not_needed(session: Session, config) -> None:
    proposal = prepared(session, config)
    changed = DOCUMENT.replace("30 seconds", "45 seconds")
    model = FakeModel(ANSWERED)
    again(session, config, answered(session, config, proposal), model, FakeDocs(text=changed))
    [section] = edits(session, versions(session, proposal)[1])
    assert "45 seconds" in section.old_text


COMMENT = "The limit applies only to card payments."
READY = GOOD | {"questions": []}
REVIEWER = "Unpaid card orders are cancelled after 60 seconds.\n"


def wrong_text(session: Session, config, proposal: Proposal, comment: str = COMMENT) -> dict:
    job = review.new_version(session, config, proposal.id, proposal.revision, comment)
    session.flush()
    return session.get(Job, job.id).payload


def edited(session: Session, proposal: Proposal, text: str = REVIEWER) -> None:
    [section] = edits(session, versions(session, proposal)[0])
    review.edit_section(session, proposal.id, section.section_id, proposal.revision, text)
    session.flush()


def test_the_request_has_the_comment_of_wrong_text(session: Session, config) -> None:
    proposal = prepared(session, config, first=READY)
    model = FakeModel(ANSWERED)
    again(session, config, wrong_text(session, config, proposal), model)
    last = model.requests[0][4]
    assert COMMENT in last
    assert "Unpaid orders are cancelled after 60 seconds." in last


def test_the_new_version_of_wrong_text_stores_the_comment(session: Session, config) -> None:
    proposal = prepared(session, config, first=READY)
    edited(session, proposal)
    again(session, config, wrong_text(session, config, proposal), FakeModel(ANSWERED))
    _, second = versions(session, proposal)
    assert (second.reason, second.reason_comment) == ("wrong_text", COMMENT)
    assert [e.final_text for e in edits(session, second)] == [None]
    assert (proposal.state, proposal.failure_reason) == (ProposalState.READY_FOR_REVIEW, None)
    assert review.requested_comment(session, proposal) is None


def test_the_reviewer_edit_is_sent_marked_instead_of_the_proposed_text(session: Session, config) -> None:
    proposal = prepared(session, config, first=READY)
    edited(session, proposal)
    model = FakeModel(ANSWERED)
    again(session, config, wrong_text(session, config, proposal), model)
    last = model.requests[0][4]
    assert REVIEWER.strip() in last
    assert "Unpaid orders are cancelled after 60 seconds." not in last

    same = prepared(session, config, first={"sections": [edit("s1", text=REVIEWER)], "questions": [], "hints": []})
    unmarked = FakeModel(ANSWERED)
    again(session, config, wrong_text(session, config, same), unmarked)
    assert REVIEWER.strip() in unmarked.requests[0][4]
    assert unmarked.requests[0][4] != last


def test_a_value_source_may_name_the_comment(session: Session, config) -> None:
    proposal = prepared(session, config, first=READY)
    cites = {"sections": [edit("s1", text="Unpaid card orders are cancelled after 60 seconds.\n",
                               value_sources=[{"value": "60", "input": "k1"}, {"value": "card", "input": "w"}])],
             "questions": [], "hints": []}
    again(session, config, wrong_text(session, config, proposal), FakeModel(cites))
    [section] = edits(session, versions(session, proposal)[1])
    sources = list(session.scalars(select(ValueSource).where(ValueSource.section_edit_id == section.id)))
    assert [s.value for s in sources] == ["60", "card"]


def test_a_failure_of_wrong_text_returns_the_proposal_to_review(session: Session, config) -> None:
    proposal = prepared(session, config, first=READY)
    again(session, config, wrong_text(session, config, proposal), FakeModel("not JSON", "still not JSON"))
    assert proposal.state == ProposalState.READY_FOR_REVIEW
    assert proposal.failure_reason
    assert len(versions(session, proposal)) == 1


def test_the_steps_are_reported_in_order(session: Session, config) -> None:
    proposal = prepared(session, config)
    payload = answered(session, config, proposal)
    reported: list[tuple] = []
    progress.listen(session, lambda *step: reported.append(step))
    again(session, config, payload, FakeModel(ANSWERED))
    assert [r[0] for r in reported] == ["load", "generate", "check", "route"]
