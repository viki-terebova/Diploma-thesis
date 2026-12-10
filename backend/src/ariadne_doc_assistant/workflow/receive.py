"""Step 1 in the worker: what does a trigger mean?.

The result is either a final result of the trigger (recorded here), or the pair of versions to compare
in step 2. The last processed version L is not moved here: it moves in step 3, in the same transaction
that stores the change event. A Git failure is raised, so that the job is retried.
"""

from __future__ import annotations

import uuid

from dataclasses import dataclass

from sqlalchemy.orm import Session

from ariadne_doc_assistant.configuration import AriadneConfig
from ariadne_doc_assistant.connectors import Relation, SourceConnector
from ariadne_doc_assistant.storage.enums import TriggerResult
from ariadne_doc_assistant.storage.models import SourceRepository, Trigger


@dataclass(frozen=True)
class Comparison:
    """The change to process: compare the watched files at `before` and at `after`."""

    before: str
    after: str
    diverged: bool
    replay: bool


def receive(
    session: Session,
    trigger_id: uuid.UUID,
    config: AriadneConfig,
    sources: SourceConnector,
) -> Comparison | None:
    trigger = session.get(Trigger, trigger_id, with_for_update=True)
    repository = session.get(SourceRepository, trigger.source_repository_id, with_for_update=True)
    source_config = config.source(repository.name)
    if source_config is None:
        return _finish(session, trigger, TriggerResult.FAILED, f"{repository.name} is no longer a configured source")

    sources.fetch(source_config)
    if not sources.on_branch(source_config, trigger.version):
        return _finish(
            session,
            trigger,
            TriggerResult.NOT_ON_TRACKED_BRANCH,
            f"{trigger.version} is not reachable from the tracked branch {source_config.branch}",
        )
    new = sources.resolve(source_config, trigger.version)

    if source_config.replay:  # each replayed commit against its first parent; L is not used
        parent = sources.first_parent(source_config, new)
        if parent is None:
            return _finish(session, trigger, TriggerResult.FAILED, f"the replayed commit {new} has no parent")
        return Comparison(before=parent, after=new, diverged=False, replay=True)

    last = repository.last_processed_version
    if last is None:  # the first trigger only records the starting version
        repository.last_processed_version = new
        return _finish(session, trigger, TriggerResult.STARTING_VERSION_RECORDED, None)

    relation = sources.relation(source_config, last, new)
    if relation in (Relation.SAME, Relation.ANCESTOR):
        return _finish(session, trigger, TriggerResult.ALREADY_PROCESSED, None)
    return Comparison(before=last, after=new, diverged=relation is Relation.DIVERGED, replay=False)


def _finish(session: Session, trigger: Trigger, result: TriggerResult, reason: str | None) -> None:
    trigger.result = result.value
    trigger.reason = reason
    session.flush()
    return None
