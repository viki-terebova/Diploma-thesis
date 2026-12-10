"""Step 10: write an accepted proposal into the documentation repository.

1. A replayed proposal is never written.
2. The worker fetches the tracked branch and takes its head H.
3. A commit with the trailer of this version means an earlier attempt succeeded.
4. Every edited section must still have the fingerprint of step 5; a new section's identifier must be free.
5. Only the edited sections are replaced, or the new section appended, in one commit on H.
6. The push is made without force; a moved branch repeats from point 3, up to `push_retries`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.configuration import AriadneConfig, ConfigError
from ariadne_doc_assistant.connectors.interfaces import DocumentationConnector, TargetMoved
from ariadne_doc_assistant.jobs import queue
from ariadne_doc_assistant.sections import Section, parse_sections
from ariadne_doc_assistant.storage.enums import DecisionAction, ProposalState
from ariadne_doc_assistant.storage.models import (
    ChangeEvent,
    Decision,
    Proposal,
    ProposalChange,
    ProposalVersion,
    Revision,
    SectionEdit,
    SourceRepository,
)
from ariadne_doc_assistant.workflow.load import fingerprint

REPLAY_REASON = "a replayed proposal is never written"


@dataclass(frozen=True)
class Replacement:
    section_id: str
    body: str
    heading: str | None  # a new heading, or None to keep it


@dataclass(frozen=True)
class NewSection:
    heading: str
    body: str


def _lines(text: str) -> list[str]:
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def _body(old: str, new: str) -> str:
    """The new text with the blank lines at the start and end of the old body."""
    lead = old[: len(old) - len(old.lstrip("\n"))]
    trail = old[len(old.rstrip("\n")):]
    return lead + new.strip("\n") + trail


def _new_section_level(sections: list[Section]) -> int:
    levels = [s.level for s in sections[1:] if s.level is not None]
    return min(levels) if levels else 2


def render(text: str, replacements: list[Replacement], new: NewSection | None) -> str:
    """The document with the edited sections replaced from the end, and the new section appended."""
    lines = _lines(text)
    sections = parse_sections(text)
    by_id = {s.id: s for s in sections}
    for replacement in sorted(replacements, key=lambda r: by_id[r.section_id].start_line, reverse=True):
        section = by_id[replacement.section_id]
        heading = lines[section.start_line:section.body_line]
        if replacement.heading is not None and section.level is not None:
            heading = [line for line in heading if not line.strip()] + [f"{'#' * section.level} {replacement.heading}\n"]
        body = _body("".join(lines[section.body_line:section.end_line]), replacement.body)
        lines[section.start_line:section.end_line] = heading + _lines(body)
    result = "".join(lines)
    if new is not None:
        level = _new_section_level(sections)
        result = result.rstrip("\n") + f"\n\n{'#' * level} {new.heading}\n\n{new.body.strip(chr(10))}\n"
    return result


def _name(edit: SectionEdit) -> str:
    return edit.heading or edit.new_heading or edit.section_id.lstrip("#")


def _outdated(text: str | None, path: str, edits: list[SectionEdit]) -> str | None:
    if text is None:
        return f"the document {path} no longer exists"
    sections = {s.id: s for s in parse_sections(text)}
    problems = []
    for edit in edits:
        current = sections.get(edit.section_id)
        if edit.old_text is None:
            if current is not None:
                problems.append(f"a section {_name(edit)} exists already")
        elif current is None:
            problems.append(f"{_name(edit)} was removed")
        elif fingerprint(current.text) != edit.section_fingerprint:
            problems.append(f"{_name(edit)} was changed")
    if not problems:
        return None
    return "edited outside Ariadne since the proposal was prepared: " + "; ".join(problems)


def _message(session: Session, proposal: Proposal, version: ProposalVersion, edits: list[SectionEdit]) -> str:
    changes = session.execute(
        select(SourceRepository.name, ChangeEvent.version_after)
        .join(ChangeEvent, ChangeEvent.source_repository_id == SourceRepository.id)
        .join(ProposalChange, ProposalChange.change_event_id == ChangeEvent.id)
        .where(ProposalChange.proposal_id == proposal.id).order_by(ChangeEvent.id)
    ).all()
    automatic = session.scalar(
        select(Decision.automatic).where(Decision.proposal_id == proposal.id,
                                         Decision.action == DecisionAction.ACCEPT.value)
        .order_by(Decision.decided_at.desc(), Decision.id.desc()).limit(1))
    return "\n".join([
        f"Update {proposal.document_path}: {', '.join(_name(e) for e in edits)}",
        "",
        "Approved automatically in Ariadne." if automatic else "Approved in Ariadne.",
        f"Proposal {proposal.code}, version {version.number}.",
        "",
        "Changes:",
        *(f"- {repository} {commit}" for repository, commit in changes),
        "",
        _trailer(proposal, version),
        "",
    ])


def _trailer(proposal: Proposal, version: ProposalVersion) -> str:
    return f"Ariadne-Proposal: {proposal.code} v{version.number}"


def _close(proposal: Proposal, state: ProposalState, reason: str | None) -> None:
    proposal.state = state.value
    proposal.failure_reason = reason
    proposal.revision += 1


def _accept(session: Session, proposal: Proposal, commit: str) -> None:
    if session.scalar(select(Revision).where(Revision.proposal_id == proposal.id)) is None:
        session.add(Revision(proposal_id=proposal.id, commit=commit))
    _close(proposal, ProposalState.ACCEPTED, None)


def write_proposal(session: Session, payload: dict[str, Any], config: AriadneConfig, docs: DocumentationConnector) -> None:
    proposal = session.get(Proposal, queue.reference(payload, "proposal_id"), with_for_update=True)
    if proposal is None or proposal.state != ProposalState.APPLYING.value:
        return  # written, or closed, by an earlier run
    if proposal.replay:
        return _close(proposal, ProposalState.APPLY_FAILED, REPLAY_REASON)
    target = config.target(proposal.target)
    if target is None:
        raise ConfigError(f"{proposal.target} is no longer a configured documentation target")
    version = session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == proposal.id)
                              .order_by(ProposalVersion.number.desc()).limit(1)).one()
    edits = [e for e in session.scalars(select(SectionEdit).where(SectionEdit.version_id == version.id)
                                        .order_by(SectionEdit.id)) if e.final_text is not None]
    trailer = _trailer(proposal, version)
    message = _message(session, proposal, version, edits)
    for attempt in range(config.limits.push_retries + 1):
        head = docs.fetch(target)
        written = docs.find_trailer(target, head, trailer)
        if written is not None:
            return _accept(session, proposal, written)
        text = docs.read_document(target, proposal.document_path, head)
        problem = _outdated(text, proposal.document_path, edits)
        if problem is not None:
            return _close(proposal, ProposalState.OUTDATED, problem)
        replacements = [Replacement(e.section_id, e.final_text, e.new_heading) for e in edits if e.old_text is not None]
        new = next((NewSection(e.new_heading or _name(e), e.final_text) for e in edits if e.old_text is None), None)
        content = render(text, replacements, new)
        try:
            commit = docs.write(target, head, proposal.document_path, content, message)
        except TargetMoved:
            if attempt == config.limits.push_retries:
                raise
            continue
        return _accept(session, proposal, commit)


def fail_write(session: Session, payload: dict[str, Any], error: str) -> None:
    """The job failed for the last time: the proposal can be retried or cancelled."""
    if queue.reference(payload, "proposal_id") is None:
        return
    proposal = session.get(Proposal, queue.reference(payload, "proposal_id"), with_for_update=True)
    if proposal is not None and proposal.state == ProposalState.APPLYING.value:
        _close(proposal, ProposalState.APPLY_FAILED, error)
