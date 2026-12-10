"""The schema of section 8: the migration matches the models, and the database enforces the rules it can."""

from __future__ import annotations

import re
import uuid

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, func, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ariadne_doc_assistant.storage.base import Base
from ariadne_doc_assistant.storage.enums import ProposalState, TriggerResult, VersionReason
from ariadne_doc_assistant.storage.models import (
    CODES,
    Candidate,
    ChangeEvent,
    Decision,
    DocumentationTarget,
    Job,
    Proposal,
    ProposalVersion,
    SectionEdit,
    SectionIndex,
    SourceRepository,
    Trigger,
)
from tests.conftest import alembic_config


def _assert_rejected(session: Session, row: object) -> None:
    session.add(row)
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def _source(session: Session) -> SourceRepository:
    source = SourceRepository(name="payment-config", tracked_branch="main")
    session.add(source)
    session.flush()
    return source


def _event(session: Session) -> ChangeEvent:
    event = ChangeEvent(source_repository_id=_source(session).id, version_before="a1", version_after="b2")
    session.add(event)
    session.flush()
    return event


def test_migration_matches_models(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    assert differences == []


def test_the_database_gives_the_codes_the_models_declare(migrated_engine: Engine) -> None:
    """The comparison above leaves out server defaults, so the code prefixes are compared here."""
    found = inspect(migrated_engine)
    for table, prefix in CODES.items():
        default = next(c["default"] for c in found.get_columns(table) if c["name"] == "code")
        assert f"'{prefix}'" in default and f"{table}_code_seq" in default, (table, default)


def test_all_core_tables_exist(migrated_engine: Engine) -> None:
    tables = set(inspect(migrated_engine).get_table_names())
    assert set(Base.metadata.tables) <= tables


def test_search_uses_simple_configuration_without_stemming(session: Session) -> None:
    target = DocumentationTarget(name="customer-docs", branch="main")
    session.add(target)
    session.flush()
    session.add(
        SectionIndex(
            target_id=target.id,
            path="customer-guide/payments.md",
            section_id="payment-limit",
            heading="Payment time limit",
            text="You have 30 seconds to pay.",
            file_version="c3",
        )
    )
    session.flush()

    def hits(query: str) -> int:
        condition = SectionIndex.search_vector.op("@@")(func.plainto_tsquery("simple", query))
        return session.scalar(select(func.count()).select_from(SectionIndex).where(condition))

    assert hits("30 seconds") == 1
    assert hits("payment limit") == 1  # the heading is indexed as well
    assert hits("second") == 0  # no stemming


def test_identifiers_are_uuids_of_version_7_in_the_order_of_creation(session: Session) -> None:
    first = _source(session)
    second = SourceRepository(name="shipping-config", tracked_branch="main")
    session.add(second)
    session.flush()
    assert (first.id.version, second.id.version) == (7, 7)
    assert first.id < second.id


def _numbers(codes: list[str], prefix: str) -> list[int]:
    matches = [re.fullmatch(rf"{prefix}(\d+)", code) for code in codes]
    assert all(matches), codes
    return [int(m.group(1)) for m in matches]


def _proposal_numbered(session: Session, number: int) -> str:
    session.execute(text("SELECT setval('proposal_code_seq', :n, false)"), {"n": number})
    proposal = Proposal(target="customer-docs", document_path=f"{number}.md", state=ProposalState.DRAFT.value)
    session.add(proposal)
    session.flush()
    return proposal.code


def test_the_codes_of_a_type_have_one_length_padded_with_zeros(session: Session) -> None:
    """E.g. ARI-P00001 and ARI-P04321; the width is set in the migration."""
    small, large = _proposal_numbered(session, 1), _proposal_numbered(session, 4321)
    assert len(small) == len(large)
    assert _numbers([small, large], "ARI-P") == [1, 4321]
    assert small.removeprefix("ARI-P").startswith("0")


def test_a_number_longer_than_the_padding_is_kept_whole(session: Session) -> None:
    code = _proposal_numbered(session, 10**12)
    assert _numbers([code], "ARI-P") == [10**12]


def test_items_a_person_refers_to_get_consecutive_codes_of_their_type(session: Session) -> None:
    """ARI-T for triggers, ARI-C for change events, ARI-P for proposals, ARI-J for jobs."""
    event = _event(session)
    other = ChangeEvent(source_repository_id=event.source_repository_id, version_before="b2", version_after="c3")
    triggers = [Trigger(source_repository_id=event.source_repository_id, version=v, result=TriggerResult.WAITING.value)
                for v in ("c3", "d4")]
    proposals = [Proposal(target="customer-docs", document_path=p, state=ProposalState.DRAFT.value)
                 for p in ("a.md", "b.md")]
    jobs = [Job(type="process_trigger", payload={}), Job(type="process_trigger", payload={})]
    session.add_all([other, *triggers, *proposals, *jobs])
    session.flush()
    for rows, prefix in (([event, other], "ARI-C"), (triggers, "ARI-T"), (proposals, "ARI-P"), (jobs, "ARI-J")):
        first, second = _numbers([row.code for row in rows], prefix)
        assert second == first + 1


def test_two_items_never_share_a_code(session: Session) -> None:
    event = _event(session)
    _assert_rejected(session, ChangeEvent(source_repository_id=event.source_repository_id, version_before="b2",
                                          version_after="c3", code=event.code))


def test_unknown_proposal_state_is_rejected(session: Session) -> None:
    _assert_rejected(session, Proposal(target="customer-docs", document_path="a.md", state="approved"))


def test_processed_trigger_needs_its_change_event(session: Session) -> None:
    source = _source(session)
    _assert_rejected(
        session, Trigger(source_repository_id=source.id, version="b2", result=TriggerResult.PROCESSED.value)
    )


def test_already_processed_trigger_has_no_change_event(session: Session) -> None:
    event = _event(session)
    _assert_rejected(
        session,
        Trigger(
            source_repository_id=event.source_repository_id,
            version="b2",
            result=TriggerResult.ALREADY_PROCESSED.value,
            change_event_id=event.id,
        ),
    )


def test_wrong_text_version_needs_a_comment(session: Session) -> None:
    proposal = Proposal(target="customer-docs", document_path="a.md")
    session.add(proposal)
    session.flush()
    _assert_rejected(
        session,
        ProposalVersion(
            proposal_id=proposal.id, number=2, reason=VersionReason.WRONG_TEXT.value, document_fingerprint="f"
        ),
    )


def test_rejection_needs_a_reason_and_acceptance_has_none(session: Session) -> None:
    proposal = Proposal(target="customer-docs", document_path="a.md", state=ProposalState.REJECTED.value)
    session.add(proposal)
    session.flush()
    _assert_rejected(session, Decision(proposal_id=proposal.id, action="reject"))

    proposal = Proposal(target="customer-docs", document_path="a.md", state=ProposalState.ACCEPTED.value)
    session.add(proposal)
    session.flush()
    _assert_rejected(session, Decision(proposal_id=proposal.id, action="accept", reason="wrong_place"))


def test_a_proposal_keeps_its_acceptance_when_it_is_cancelled_later(session: Session) -> None:
    proposal = Proposal(target="customer-docs", document_path="a.md", state=ProposalState.REJECTED.value)
    session.add(proposal)
    session.flush()
    session.add_all([Decision(proposal_id=proposal.id, action="accept"),
                     Decision(proposal_id=proposal.id, action="reject", reason="could_not_be_written")])
    session.flush()
    assert session.query(Decision).filter_by(proposal_id=proposal.id).count() == 2


def test_wrong_text_is_not_a_rejection_reason(session: Session) -> None:
    proposal = Proposal(target="customer-docs", document_path="a.md", state=ProposalState.REJECTED.value)
    session.add(proposal)
    session.flush()
    _assert_rejected(session, Decision(proposal_id=proposal.id, action="reject", reason="wrong_text"))


def test_found_by_accepts_only_known_ways_and_not_an_empty_list(session: Session) -> None:
    event = _event(session)
    common = dict(change_event_id=event.id, target="customer-docs", document_path="a.md", section_id="s")
    _assert_rejected(session, Candidate(**common, found_by=["guess"]))
    event = _event(session)
    common["change_event_id"] = event.id
    _assert_rejected(session, Candidate(**common, found_by=[]))


def test_section_without_edit_needs_a_reason(session: Session) -> None:
    proposal = Proposal(target="customer-docs", document_path="a.md")
    session.add(proposal)
    session.flush()
    version = ProposalVersion(
        proposal_id=proposal.id, number=1, reason=VersionReason.FIRST.value, document_fingerprint="f"
    )
    session.add(version)
    session.flush()
    _assert_rejected(
        session,
        SectionEdit(version_id=version.id, section_id="s", link_sources=["search"], no_edit_needed=True),
    )


def test_an_edit_names_only_known_quality_problems(session: Session) -> None:
    proposal = Proposal(target="customer-docs", document_path="a.md")
    session.add(proposal)
    session.flush()
    version = ProposalVersion(
        proposal_id=proposal.id, number=1, reason=VersionReason.FIRST.value, document_fingerprint="f"
    )
    session.add(version)
    session.flush()
    edit = SectionEdit(version_id=version.id, section_id="s1", link_sources=["search"], proposed_text="new",
                       key_change_ids=[uuid.uuid7()], problems=["correctness", "up_to_dateness"])
    session.add(edit)
    session.flush()
    unchanged = SectionEdit(version_id=version.id, section_id="s2", link_sources=["search"], no_edit_needed=True,
                            no_edit_reason="still correct")
    session.add(unchanged)
    session.flush()
    assert (unchanged.key_change_ids, unchanged.problems) == ([], [])
    _assert_rejected(
        session,
        SectionEdit(version_id=version.id, section_id="s3", link_sources=["search"], proposed_text="new",
                    problems=["style"]),
    )


def test_downgrade_and_upgrade_again(database_url: str, migrated_engine: Engine) -> None:
    config = alembic_config(database_url)
    command.downgrade(config, "base")
    assert set(inspect(migrated_engine).get_table_names()) <= {"alembic_version"}
    command.upgrade(config, "head")
    assert set(Base.metadata.tables) <= set(inspect(migrated_engine).get_table_names())
