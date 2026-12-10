"""Refresh of the search index of a documentation target, point 1 of step 4.

Runs in the caller's transaction, with the target row locked, so that two workers never index the same
target at once.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.configuration import TargetConfig
from ariadne_doc_assistant.connectors import DocumentationConnector
from ariadne_doc_assistant.storage.models import ChangeEvent, DocumentationTarget, SectionIndex, Trigger


def replay_versions(session: Session, event: ChangeEvent) -> dict[str, str] | None:
    """The documentation versions of the trigger of a replayed change; None for a change that is not
    replayed, which uses the head of every target."""
    if not event.replay:
        return None
    trigger = session.scalars(select(Trigger).where(Trigger.change_event_id == event.id)).first()
    return (trigger.documentation_versions if trigger is not None else None) or {}


def refresh_index(
    session: Session,
    target: DocumentationTarget,
    docs: DocumentationConnector,
    documentation: TargetConfig,
    version: str | None = None,
) -> str:
    """Bring the index of the target to `version` (a replayed change) or to the head of its branch."""
    session.refresh(target, with_for_update=True)
    head = docs.fetch(documentation)
    if version is not None:
        head = docs.resolve(documentation, version)
    indexed = session.scalars(select(SectionIndex.path).where(SectionIndex.target_id == target.id).distinct())
    excluded = [path for path in indexed if documentation.excludes(path)]
    if excluded:
        session.execute(delete(SectionIndex).where(SectionIndex.target_id == target.id, SectionIndex.path.in_(excluded)))
    if target.index_version == head:
        session.flush()
        return head
    if target.index_version is not None and docs.is_ancestor(documentation, target.index_version, head):
        paths = docs.changed_files(documentation, target.index_version, head)
        session.execute(delete(SectionIndex).where(SectionIndex.target_id == target.id, SectionIndex.path.in_(paths)))
    else:
        paths = docs.documents(documentation, head)
        session.execute(delete(SectionIndex).where(SectionIndex.target_id == target.id))
    for path in paths:
        for section in docs.read_sections(documentation, path, head):
            session.add(SectionIndex(
                target_id=target.id,
                path=path,
                section_id=section.id,
                heading=section.heading,
                level=section.level,
                text=section.text,
                file_version=head,
            ))
    target.index_version = head
    session.flush()
    return head
