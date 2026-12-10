"""Rows for the sources and targets of the configuration file."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.configuration import AriadneConfig
from ariadne_doc_assistant.storage.models import DocumentationTarget, SourceRepository


def sync_configuration(session: Session, config: AriadneConfig) -> None:
    """Create missing rows and update branches. Rows of removed sources and targets are kept for the history.

    The last processed version is kept when the branch changes; the next comparison handles it.
    """
    sources = {s.name: s for s in session.scalars(select(SourceRepository).with_for_update())}
    for source in config.sources:
        row = sources.get(source.name)
        if row is None:
            session.add(SourceRepository(name=source.name, tracked_branch=source.branch))
        elif row.tracked_branch != source.branch:
            row.tracked_branch = source.branch
    targets = {t.name: t for t in session.scalars(select(DocumentationTarget).with_for_update())}
    for target in config.documentation_targets:
        row = targets.get(target.name)
        if row is None:
            session.add(DocumentationTarget(name=target.name, branch=target.branch))
        elif row.branch != target.branch:
            row.branch = target.branch
    session.flush()
