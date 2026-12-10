"""The job *process trigger*: steps 1-3 and the transaction of step 3.

Everything is done in the caller's transaction. Either the trigger gets its final result, or the change
event with its masked key changes is stored, L becomes X, and the job *resolve change* is created, all
at once. Raw values exist only in memory between reading the files and masking them.
A Git failure is raised, so that the job is retried. An invalid catalog fails the trigger, because another
attempt would give the same result and masking needs the catalog (fail closed). A watched file that
cannot be read is only noted; the other files are processed. Step 2 is the configuration extractor
and the diff extractor. Every changed watched file becomes a file change. A configuration file that
cannot be read in one of the two versions gives no file change and no snippets, because the raw values of
its sensitive keys cannot be found and masked (fail closed). A file change alone is enough for step 4.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from ariadne_doc_assistant.catalog import CatalogError, parse_source_catalog
from ariadne_doc_assistant.compare import ParsedFile, ParseError, parse_file
from ariadne_doc_assistant.configuration import AriadneConfig, SourceConfig
from ariadne_doc_assistant.connectors import SourceConnector
from ariadne_doc_assistant.extractors.configuration import COULD_NOT_BE_READ, ConfigurationExtractor, is_configuration
from ariadne_doc_assistant.extractors.diff import DiffExtractor, FileChangeData
from ariadne_doc_assistant.jobs import queue
from ariadne_doc_assistant.masking import Masker
from ariadne_doc_assistant.storage.enums import ChangeOutcome, JobType, ReasonKind, TriggerResult
from ariadne_doc_assistant.storage.models import ChangeEvent, FileChange, KeyChange, SourceRepository, Trigger
from ariadne_doc_assistant.workflow.receive import receive


def serial_key_of_source(name: str) -> str:
    """Jobs of one source repository run one at a time, in order."""
    return f"source:{name}"


def _configurations(
    sources: SourceConnector, repository: SourceConfig, before: str, after: str, changed: list[str]
) -> tuple[list[ParsedFile], set[str]]:
    """The readable configuration files of both versions, and the files that cannot be read in one of them."""
    texts = [(f, t) for f, t in sources.read_watched_files(repository, after).items() if is_configuration(f)]
    for file in changed:
        if is_configuration(file):
            texts.append((file, sources.read_file(repository, before, file)))
    parsed, unreadable = [], set()
    for file, text in texts:
        if text is None:
            continue
        try:
            parsed.append(parse_file(file, text))
        except ParseError:
            unreadable.add(file)
    return parsed, unreadable


def _file_changes(
    sources: SourceConnector, repository: SourceConfig, before: str, after: str, masker: Masker
) -> list[FileChangeData]:
    changes = DiffExtractor().extract(sources, repository, before, after).items
    configurations, unreadable = _configurations(sources, repository, before, after, [c.file for c in changes])
    kept = []
    for change in changes:
        if change.file not in unreadable:
            change.snippets = [s for s in change.snippets if s["file"] not in unreadable]
            kept.append(change)
    return masker.mask_file_changes(kept, configurations)


def process_trigger(
    session: Session,
    trigger_id: uuid.UUID,
    config: AriadneConfig,
    sources: SourceConnector,
) -> None:
    trigger = session.get(Trigger, trigger_id, with_for_update=True)
    if trigger is None or trigger.result != TriggerResult.WAITING:
        return  # already finished by an earlier run of this job

    comparison = receive(session, trigger_id, config, sources)
    if comparison is None:
        return
    repository = session.get(SourceRepository, trigger.source_repository_id, with_for_update=True)
    source_config = config.source(repository.name)

    try:
        catalog = parse_source_catalog(sources.read_catalog(source_config, comparison.after))
    except CatalogError as error:  # the catalog stays strict: without it, masking is incomplete
        trigger.result = TriggerResult.FAILED.value
        trigger.reason = str(error)
        session.flush()
        return
    extraction = ConfigurationExtractor().extract(sources, source_config, comparison.before, comparison.after)

    masker = Masker(sensitive=catalog.sensitive_keys, harmless=catalog.harmless_keys)
    masked = masker.mask_changes(extraction.items)
    extraction.items = []  # no raw value is kept after masking
    files = _file_changes(sources, source_config, comparison.before, comparison.after, masker)
    description = masker.mask_text(sources.change_description(source_config, comparison.before, comparison.after))

    if masked or files:
        outcome, reason = None, None  # decided in step 4
    elif extraction.unreadable:  # nothing could be extracted and a file could not be read
        outcome = ChangeOutcome.UNPROCESSED.value
        reason = "could not be read: " + "; ".join(
            n["detail"] for n in extraction.notes if n["kind"] == COULD_NOT_BE_READ
        )
    else:
        outcome, reason = ChangeOutcome.NO_KEY_CHANGE.value, None

    event = ChangeEvent(
        source_repository_id=repository.id,
        version_before=comparison.before,
        version_after=comparison.after,
        changed_files=sources.changed_files(source_config, comparison.before, comparison.after),
        description_masked=description,
        file_notes=extraction.notes,
        outcome=outcome,
        outcome_reason=reason,
        reason_kind=ReasonKind.FAILED.value if outcome == ChangeOutcome.UNPROCESSED.value else None,
        diverged=comparison.diverged,
        replay=comparison.replay,
    )
    session.add(event)
    session.flush()
    for position, change in enumerate(masked):
        session.add(
            KeyChange(
                change_event_id=event.id,
                position=position,
                file=change.file,
                key_path=change.key_path,
                type=change.type.value,
                old_value_masked=change.old_value,
                new_value_masked=change.new_value,
                comment_masked=change.comment,
                masked=change.masked,
            )
        )
    for position, change in enumerate(files):
        session.add(
            FileChange(
                change_event_id=event.id,
                position=position,
                file=change.file,
                diff_masked=change.diff,
                blocks_masked=change.blocks,
                snippets_masked=change.snippets,
                names_masked=change.names,
            )
        )
    if not comparison.replay:
        repository.last_processed_version = comparison.after
    trigger.result = TriggerResult.PROCESSED.value
    trigger.change_event_id = event.id
    if masked or files:
        queue.enqueue(
            session,
            JobType.RESOLVE_CHANGE,
            {"change_event_id": event.id},
            serial_key=serial_key_of_source(repository.name),
            max_attempts=config.limits.job_max_attempts,
        )
    session.flush()
