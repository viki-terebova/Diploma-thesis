"""Reservation of sections, point 1 of step 5.

Under an advisory lock of the document, in the caller's transaction: open proposals that share a section
are superseded by one new `draft` that has the sections and change events of all of them. For *process
again*, the new `draft` also has the sections and change events of the outdated proposal, which stays
`outdated` and names the new proposal.
"""

from __future__ import annotations

import uuid

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.jobs.queue import Postpone
from ariadne_doc_assistant.storage.enums import OPEN_PROPOSAL_STATES, ProposalState
from ariadne_doc_assistant.storage.models import (
    Candidate,
    ChangeEvent,
    DocumentResult,
    Proposal,
    ProposalChange,
    ProposalSection,
    ProposalVersion,
    SectionEdit,
)

_OPEN = [s.value for s in OPEN_PROPOSAL_STATES]

__all__ = ["Postpone", "Reservation", "reservation_of", "reserve"]


@dataclass
class Reservation:
    proposal: Proposal
    sections: dict[str, list[str]]  # section id -> link sources, in the order of the document's events
    event_ids: list[int]  # the change events of the proposal, oldest first
    new_section: bool


def reserve(session: Session, event: ChangeEvent, target: str, path: str, *, new_section: bool,
            again: Proposal | None = None) -> Reservation:
    session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"{target}:{path}", 0))))
    result = session.scalars(
        select(DocumentResult).where(DocumentResult.change_event_id == event.id, DocumentResult.target == target,
                                     DocumentResult.document_path == path)
    ).one_or_none()

    earlier = session.get(Proposal, result.proposal_id) if result is not None and result.proposal_id else None
    if earlier is not None and earlier.state == ProposalState.DRAFT.value:
        result.outcome, result.reason = None, None
        event_ids = _events_of(session, earlier.id)
        return Reservation(earlier, _sections(session, target, path, event_ids, [earlier.id]), event_ids, new_section)

    base = [again] if again is not None else []
    base_events = [e for p in base for e in _events_of(session, p.id)]
    wanted = set(_sections(session, target, path, [event.id], [p.id for p in base]))
    shared: list[Proposal] = []
    if not event.replay and wanted:
        overlapping = select(ProposalSection.proposal_id).where(ProposalSection.section_id.in_(wanted))
        rows = session.scalars(
            select(Proposal).where(Proposal.target == target, Proposal.document_path == path,
                                   Proposal.replay.is_(False), Proposal.id.in_(overlapping))
            .order_by(Proposal.id).with_for_update()
        ).all()
        if any(p.state == ProposalState.APPLYING.value for p in rows):
            raise Postpone(f"a proposal for {target}:{path} that shares a section is being written")
        shared = [p for p in rows if p.state in _OPEN]

    event_ids = sorted({event.id, *base_events, *(e for p in shared for e in _events_of(session, p.id))})
    proposal = Proposal(target=target, document_path=path, state=ProposalState.DRAFT.value, replay=event.replay)
    session.add(proposal)
    session.flush()
    sections = _sections(session, target, path, event_ids, [p.id for p in base + shared])
    session.add_all(ProposalSection(proposal_id=proposal.id, section_id=s) for s in sections)
    session.add_all(ProposalChange(proposal_id=proposal.id, change_event_id=e) for e in event_ids)
    for old in shared:
        old.state = ProposalState.SUPERSEDED.value
    for old in base + shared:
        old.superseded_by_id = proposal.id
        old.revision += 1

    if result is None:
        result = DocumentResult(change_event_id=event.id, target=target, document_path=path)
        session.add(result)
    result.outcome, result.reason, result.proposal_id = None, None, proposal.id
    session.flush()
    return Reservation(proposal, sections, event_ids, new_section)


def reservation_of(session: Session, proposal: Proposal, *, new_section: bool) -> Reservation:
    """The sections and change events a proposal already has, for a new version of it."""
    event_ids = _events_of(session, proposal.id)
    sections = _sections(session, proposal.target, proposal.document_path, event_ids, [proposal.id])
    return Reservation(proposal, sections, event_ids, new_section)


def _events_of(session: Session, proposal_id: uuid.UUID) -> list[uuid.UUID]:
    return list(session.scalars(
        select(ProposalChange.change_event_id).where(ProposalChange.proposal_id == proposal_id)
        .order_by(ProposalChange.change_event_id)
    ))


def _affected(session: Session, event_ids: list[int], target: str, path: str) -> dict[str, list[str]]:
    """The sections the model marked as affected, with all the ways they were found, oldest event first."""
    rows = session.scalars(
        select(Candidate).where(Candidate.change_event_id.in_(event_ids), Candidate.target == target,
                                Candidate.document_path == path, Candidate.selected.is_(True))
        .order_by(Candidate.change_event_id, Candidate.id)
    )
    sections: dict[str, list[str]] = {}
    for row in rows:
        ways = sections.setdefault(row.section_id, [])
        ways.extend(w for w in row.found_by if w not in ways)
    return sections


def _sections(session: Session, target: str, path: str, event_ids: list[int],
              proposal_ids: list[int]) -> dict[str, list[str]]:
    sections = _affected(session, event_ids, target, path)
    reserved = session.scalars(
        select(ProposalSection.section_id).where(ProposalSection.proposal_id.in_(proposal_ids))
        .order_by(ProposalSection.id)
    )
    for section_id in reserved:
        if section_id not in sections:
            sections[section_id] = _last_link_sources(session, proposal_ids, section_id)
    return sections


def _last_link_sources(session: Session, proposal_ids: list[int], section_id: str) -> list[str]:
    """The link sources of a reserved section that no change event found, e.g. a hinted one."""
    found = session.scalars(
        select(SectionEdit.link_sources).join(ProposalVersion, ProposalVersion.id == SectionEdit.version_id)
        .where(ProposalVersion.proposal_id.in_(proposal_ids), SectionEdit.section_id == section_id)
        .order_by(SectionEdit.id.desc()).limit(1)
    ).first()
    return list(found or [])
