"""Reservation of sections, point 1 of step 5.

Requirements checked here:
- the sections of a document are the candidates of the change event that the model marked as affected
  in that document; each keeps all the ways it was found as its link sources;
- a new `draft` is created with its sections, the change event it is based on, and the result of the
  document pointing to it; a gap reserves no section;
- a proposal without a shared section stays as it is; changes of different sections give separate
  proposals;
- every open proposal that shares a section becomes `superseded` by the new `draft`, with a higher
  revision; the new `draft` has the sections and the change events of all of them, in the order of the
  events; final proposals are never touched;
- a shared section in a proposal being written (`applying`) postpones the job;
- another attempt for the same change event reuses its `draft` instead of superseding it;
- replayed proposals never supersede and are never superseded.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.storage.enums import ProposalState
from ariadne_doc_assistant.storage.models import (
    Candidate,
    ChangeEvent,
    DocumentResult,
    Proposal,
    ProposalChange,
    ProposalSection,
    SourceRepository,
)
from ariadne_doc_assistant.workflow.reserve import Postpone, reserve

TARGET, PATH = "customer-docs", "guide/payments.md"


@pytest.fixture
def source(session: Session) -> SourceRepository:
    row = SourceRepository(name="payment-config", tracked_branch="main")
    session.add(row)
    session.flush()
    return row


def event(session: Session, source: SourceRepository, *selected: tuple[str, list[str]], replay: bool = False,
          others: list[tuple[str, str, str, bool]] = ()) -> ChangeEvent:
    row = ChangeEvent(source_repository_id=source.id, version_before="a", version_after="b", replay=replay)
    session.add(row)
    session.flush()
    for section_id, found_by in selected:
        session.add(Candidate(change_event_id=row.id, target=TARGET, document_path=PATH, section_id=section_id,
                              found_by=found_by, selected=True, reason="affected"))
    for target, path, section_id, chosen in others:
        session.add(Candidate(change_event_id=row.id, target=target, document_path=path, section_id=section_id,
                              found_by=["search"], selected=chosen, reason="r"))
    session.flush()
    return row


def sections_of(session: Session, proposal: Proposal) -> set[str]:
    return set(session.scalars(select(ProposalSection.section_id).where(ProposalSection.proposal_id == proposal.id)))


def events_of(session: Session, proposal: Proposal) -> set[int]:
    return set(session.scalars(select(ProposalChange.change_event_id).where(ProposalChange.proposal_id == proposal.id)))


def test_a_new_draft_has_the_affected_sections_of_the_document(session: Session, source) -> None:
    ev = event(session, source, ("#Payment time limit", ["catalog", "search"]), ("#Currency", ["search"]),
               others=[(TARGET, PATH, "#Shipping", False), (TARGET, "guide/other.md", "#Other", True)])
    reservation = reserve(session, ev, TARGET, PATH, new_section=False)
    proposal = reservation.proposal
    assert (proposal.state, proposal.target, proposal.document_path) == ("draft", TARGET, PATH)
    assert reservation.sections == {"#Payment time limit": ["catalog", "search"], "#Currency": ["search"]}
    assert sections_of(session, proposal) == {"#Payment time limit", "#Currency"}
    assert events_of(session, proposal) == {ev.id}
    assert reservation.event_ids == [ev.id]
    result = session.scalars(select(DocumentResult).where(DocumentResult.change_event_id == ev.id)).one()
    assert (result.target, result.document_path, result.outcome, result.proposal_id) == (TARGET, PATH, None, proposal.id)


def test_a_gap_reserves_no_section(session: Session, source) -> None:
    ev = event(session, source)
    reservation = reserve(session, ev, TARGET, PATH, new_section=True)
    assert reservation.sections == {}
    assert reservation.new_section is True
    assert sections_of(session, reservation.proposal) == set()
    assert events_of(session, reservation.proposal) == {ev.id}


def test_a_proposal_of_other_sections_is_left_alone(session: Session, source) -> None:
    first = reserve(session, event(session, source, ("#Currency", ["search"])), TARGET, PATH, new_section=False).proposal
    first.state = ProposalState.READY_FOR_REVIEW.value
    second = reserve(session, event(session, source, ("#Payment time limit", ["search"])), TARGET, PATH,
                     new_section=False).proposal
    assert second.id != first.id
    assert (first.state, first.superseded_by_id, first.revision) == ("ready_for_review", None, 1)


def test_open_proposals_of_a_shared_section_are_superseded_with_all_their_changes(session: Session, source) -> None:
    ev1 = event(session, source, ("#Payment time limit", ["catalog"]))
    old_review = reserve(session, ev1, TARGET, PATH, new_section=False).proposal
    old_review.state = ProposalState.READY_FOR_REVIEW.value
    ev2 = event(session, source, ("#Currency", ["search"]))
    old_draft = reserve(session, ev2, TARGET, PATH, new_section=False).proposal
    ev3 = event(session, source, ("#Payment time limit", ["search"]), ("#Currency", ["marker"]))

    reservation = reserve(session, ev3, TARGET, PATH, new_section=False)
    new = reservation.proposal
    for old in (old_review, old_draft):
        assert (old.state, old.superseded_by_id, old.revision) == ("superseded", new.id, 2)
    assert sections_of(session, new) == {"#Payment time limit", "#Currency"}
    assert reservation.event_ids == [ev1.id, ev2.id, ev3.id]
    assert events_of(session, new) == {ev1.id, ev2.id, ev3.id}
    assert reservation.sections == {"#Payment time limit": ["catalog", "search"], "#Currency": ["search", "marker"]}


def test_a_superseded_proposal_keeps_its_sections_that_the_new_change_does_not_affect(session: Session, source) -> None:
    ev1 = event(session, source, ("#Payment time limit", ["catalog"]), ("#Limits", ["search"]))
    reserve(session, ev1, TARGET, PATH, new_section=False)
    ev2 = event(session, source, ("#Payment time limit", ["search"]))
    reservation = reserve(session, ev2, TARGET, PATH, new_section=False)
    assert set(reservation.sections) == {"#Payment time limit", "#Limits"}


@pytest.mark.parametrize("state", ["accepted", "rejected", "outdated", "superseded", "not_needed"])
def test_final_proposals_are_never_touched(session: Session, source, state: str) -> None:
    old = reserve(session, event(session, source, ("#Currency", ["search"])), TARGET, PATH, new_section=False).proposal
    old.state = state
    new = reserve(session, event(session, source, ("#Currency", ["search"])), TARGET, PATH, new_section=False).proposal
    assert new.id != old.id
    assert (old.state, old.superseded_by_id) == (state, None)


@pytest.mark.parametrize("state", ["needs_context", "apply_failed", "waiting_for_deployment"])
def test_every_open_state_is_superseded(session: Session, source, state: str) -> None:
    old = reserve(session, event(session, source, ("#Currency", ["search"])), TARGET, PATH, new_section=False).proposal
    old.state = state
    new = reserve(session, event(session, source, ("#Currency", ["search"])), TARGET, PATH, new_section=False).proposal
    assert (old.state, old.superseded_by_id) == ("superseded", new.id)


def test_a_shared_section_being_written_postpones_the_job(session: Session, source) -> None:
    old = reserve(session, event(session, source, ("#Currency", ["search"])), TARGET, PATH, new_section=False).proposal
    old.state = ProposalState.APPLYING.value
    with pytest.raises(Postpone):
        reserve(session, event(session, source, ("#Currency", ["search"])), TARGET, PATH, new_section=False)


def test_another_attempt_reuses_its_draft(session: Session, source) -> None:
    ev = event(session, source, ("#Currency", ["search"]))
    first = reserve(session, ev, TARGET, PATH, new_section=False).proposal
    first.failure_reason = "the answer of the model failed validation"
    again = reserve(session, ev, TARGET, PATH, new_section=False)
    assert again.proposal.id == first.id
    assert first.state == "draft"
    assert again.sections == {"#Currency": ["search"]}
    assert len(session.scalars(select(Proposal)).all()) == 1


def test_replayed_proposals_never_supersede_and_are_never_superseded(session: Session, source) -> None:
    live = reserve(session, event(session, source, ("#Currency", ["search"])), TARGET, PATH, new_section=False).proposal
    replayed = reserve(session, event(session, source, ("#Currency", ["search"]), replay=True), TARGET, PATH,
                       new_section=False).proposal
    assert replayed.replay is True
    assert (live.state, live.superseded_by_id) == ("draft", None)
    later = reserve(session, event(session, source, ("#Currency", ["search"])), TARGET, PATH, new_section=False).proposal
    assert (replayed.state, replayed.superseded_by_id) == ("draft", None)
    assert (live.state, live.superseded_by_id) == ("superseded", later.id)
