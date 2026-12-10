"""Step 10: writing an accepted proposal.

Requirements checked here, with real Git repositories and a real PostgreSQL:
- the document text: the final text replaces the body of each edited section and keeps the blank lines at
  its start and end; a new heading replaces the heading line at the same level; the other sections stay
  byte for byte; a new section is appended after a blank line at the level of the other sections;
- the write: one commit on the head by Ariadne with the subject, "Approved in Ariadne.", the proposal and its
  version, the source repository with the commit of each change, and the trailer; pushed without force;
  the proposal becomes `accepted` with a revision that records the commit; a proposal
  accepted automatically says "Approved automatically in Ariadne." instead;
- a section changed or removed since step 5, or a new section whose identifier is taken, makes the proposal
  `outdated` with a reason that names the section, and nothing is written;
- an earlier successful write is recognized by its trailer: the proposal becomes `accepted` with that commit
  and nothing is written again;
- a write rejected because the target moved is repeated on the new head up to `push_retries`, whichever
  connector reports it; after that the job fails, and after its last attempt the proposal becomes
  `apply_failed` with the reason;
- a proposal that is no longer `applying` is left as it is; a replayed proposal is never written;
- every change of the state increases the revision.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.configuration import AriadneConfig, Limits, ModelConfig, SourceConfig, TargetConfig
from ariadne_doc_assistant.connectors import TargetMoved
from ariadne_doc_assistant.connectors.git_documentation import GitDocumentationConnector
from ariadne_doc_assistant.sections import parse_sections
from ariadne_doc_assistant.storage.models import (
    ChangeEvent,
    Decision,
    Proposal,
    ProposalChange,
    ProposalVersion,
    Revision,
    SectionEdit,
    SourceRepository,
    TeamSettingChange,
)
from ariadne_doc_assistant.workflow.load import fingerprint
from ariadne_doc_assistant.workflow.write_proposal import NewSection, Replacement, fail_write, render, write_proposal
from tests.gitrepo import GitRepo

PATH = "customer-guide/payments.md"
GUIDE = """# Payments

## Payment time limit

Unpaid orders are cancelled after 30 seconds.

## Currency

All prices are shown in EUR.
"""
X = "c" * 40


# --- the document text ------------------------------------------------------------------------------


def test_the_final_text_replaces_the_body_and_keeps_its_blank_lines() -> None:
    result = render(GUIDE, [Replacement("#Payment time limit", "Unpaid orders are cancelled after 60 seconds.\n", None)], None)
    assert result == GUIDE.replace("30 seconds", "60 seconds")


def test_a_final_text_with_its_own_blank_lines_does_not_double_them() -> None:
    result = render(GUIDE, [Replacement("#Payment time limit", "\n\nUnpaid orders are cancelled after 60 seconds.\n\n\n", None)], None)
    assert result == GUIDE.replace("30 seconds", "60 seconds")


def test_a_new_heading_replaces_the_heading_line_at_the_same_level() -> None:
    result = render(GUIDE, [Replacement("#Payment time limit", "Unpaid orders are cancelled after 60 seconds.\n", "Payment window")], None)
    assert "## Payment window\n\nUnpaid orders are cancelled after 60 seconds.\n\n## Currency\n" in result
    assert "Payment time limit" not in result


def test_several_sections_are_replaced_and_the_others_stay_byte_for_byte() -> None:
    guide = GUIDE + "\n## Refunds\n\nRefunds take 14 days.\n"
    result = render(guide, [
        Replacement("#Payment time limit", "After 60 seconds.\n", None),
        Replacement("#Refunds", "Refunds take 7 days.\n", None),
    ], None)
    assert result == guide.replace("Unpaid orders are cancelled after 30 seconds.", "After 60 seconds.").replace("14 days", "7 days")
    assert "## Currency\n\nAll prices are shown in EUR.\n\n" in result


def test_a_new_section_is_appended_at_the_level_of_the_other_sections() -> None:
    result = render(GUIDE, [], NewSection("Payment methods", "Cards and transfers are accepted.\n"))
    assert result == GUIDE + "\n## Payment methods\n\nCards and transfers are accepted.\n"


def test_sections_are_replaced_from_the_end_when_a_text_gets_longer() -> None:
    guide = GUIDE + "\n## Refunds\n\nRefunds take 14 days.\n"
    result = render(guide, [
        Replacement("#Payment time limit", "After 60 seconds.\nThe limit applies to every order.\n", None),
        Replacement("#Refunds", "Refunds take 7 days.\n", None),
    ], None)
    assert result.endswith("## Currency\n\nAll prices are shown in EUR.\n\n## Refunds\n\nRefunds take 7 days.\n")
    assert "After 60 seconds.\nThe limit applies to every order.\n\n## Currency" in result


def test_a_new_section_of_a_document_with_top_level_sections_is_on_level_one() -> None:
    result = render("# Payments\n\nText.\n\n# Refunds\n\nMore.\n", [], NewSection("Fees", "None."))
    assert result.endswith("# Refunds\n\nMore.\n\n# Fees\n\nNone.\n")


def test_a_new_section_of_a_document_with_only_a_title_is_on_level_two() -> None:
    assert render("# Payments", [], NewSection("Limit", "After 60 seconds.")) == "# Payments\n\n## Limit\n\nAfter 60 seconds.\n"


# --- the job ------------------------------------------------------------------------------------------


@pytest.fixture
def origin(tmp_path: Path) -> GitRepo:
    repo = GitRepo(tmp_path / "customer-docs")
    repo.git("config", "receive.denyCurrentBranch", "updateInstead")
    repo.commit("Write the guide", {PATH: GUIDE})
    return repo


@pytest.fixture
def config(tmp_path: Path, origin: GitRepo) -> AriadneConfig:
    return AriadneConfig(
        clones_dir=tmp_path / "clones",
        sources=[SourceConfig(name="payment-config", url="u", branch="main", watched_files=["*.yaml"])],
        documentation_targets=[TargetConfig(name="customer-docs", url=origin.url, branch="main")],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
        limits=Limits(push_retries=2),
    )


def section_text(heading: str, text: str = GUIDE) -> str:
    return next(s.text for s in parse_sections(text) if s.heading == heading)


def add_proposal(session: Session, *, edits=None, replay: bool = False, state: str = "applying") -> Proposal:
    source = SourceRepository(name="payment-config", tracked_branch="main")
    session.add(source)
    session.flush()
    event = ChangeEvent(source_repository_id=source.id, version_before="a" * 40, version_after=X, replay=replay)
    session.add(event)
    session.flush()
    proposal = Proposal(target="customer-docs", document_path=PATH, state=state, owner_team="team-docs", revision=4,
                        replay=replay)
    session.add(proposal)
    session.flush()
    session.add(ProposalChange(proposal_id=proposal.id, change_event_id=event.id))
    session.add(ProposalVersion(proposal_id=proposal.id, number=1, reason="first", document_fingerprint="d1"))
    version = ProposalVersion(proposal_id=proposal.id, number=2, reason="wrong_text", reason_comment="Say 60.",
                              document_fingerprint="d2")
    session.add(version)
    session.flush()
    old = section_text("Payment time limit")
    for edit in edits if edits is not None else [
        SectionEdit(section_id="#Payment time limit", heading="Payment time limit", link_sources=["catalog"],
                    old_text=old, section_fingerprint=fingerprint(old), proposed_text="After 60 s.\n",
                    final_text="Unpaid orders are cancelled after 60 seconds.\n"),
        SectionEdit(section_id="#Currency", heading="Currency", link_sources=["search"], old_text=section_text("Currency"),
                    section_fingerprint=fingerprint(section_text("Currency")), no_edit_needed=True,
                    no_edit_reason="Not about time."),
    ]:
        edit.version_id = version.id
        session.add(edit)
    session.flush()
    return proposal


def run(session: Session, config: AriadneConfig, proposal: Proposal, docs=None) -> None:
    write_proposal(session, {"proposal_id": proposal.id}, config, docs or GitDocumentationConnector(config.clones_dir))
    session.flush()


def revisions(session: Session, proposal: Proposal) -> list[Revision]:
    return list(session.scalars(select(Revision).where(Revision.proposal_id == proposal.id)))


def test_an_accepted_proposal_is_written_as_one_commit(session, config, origin) -> None:
    before = origin.head()
    proposal = add_proposal(session)
    run(session, config, proposal)
    assert origin.git("rev-parse", f"{origin.head()}^") == before
    assert origin.git("show", f"HEAD:{PATH}") + "\n" == GUIDE.replace("30 seconds", "60 seconds")
    message = origin.git("log", "-1", "--format=%B")
    assert message.splitlines()[0] == f"Update {PATH}: Payment time limit"
    assert "Approved in Ariadne." in message
    assert f"Proposal {proposal.code}, version 2." in message
    assert f"payment-config {X}" in message
    assert message.strip().splitlines()[-1] == f"Ariadne-Proposal: {proposal.code} v2"
    assert origin.git("log", "-1", "--format=%an") == "Ariadne"
    assert (proposal.state, proposal.revision, proposal.failure_reason) == ("accepted", 5, None)
    assert [r.commit for r in revisions(session, proposal)] == [origin.head()]


def test_a_proposal_accepted_automatically_says_so_in_the_commit(session, config, origin) -> None:
    proposal = add_proposal(session)
    change = TeamSettingChange(owner_team=proposal.owner_team, old_auto_accept=False, new_auto_accept=True)
    session.add(change)
    session.flush()
    session.add(Decision(proposal_id=proposal.id, action="accept", automatic=True, setting_change_id=change.id))
    session.flush()
    run(session, config, proposal)
    message = origin.git("log", "-1", "--format=%B")
    assert "Approved automatically in Ariadne." in message
    assert "Approved in Ariadne." not in message


def test_a_new_section_is_appended(session, config, origin) -> None:
    proposal = add_proposal(session, edits=[
        SectionEdit(section_id="#Payment methods", heading=None, link_sources=["catalog"], old_text=None,
                    section_fingerprint=None, proposed_text="Cards are accepted.\n", new_heading="Payment methods",
                    final_text="Cards are accepted.\n"),
    ])
    run(session, config, proposal)
    assert origin.git("show", f"HEAD:{PATH}") + "\n" == GUIDE + "\n## Payment methods\n\nCards are accepted.\n"
    assert proposal.state == "accepted"


@pytest.mark.parametrize("change", ["changed", "removed"])
def test_a_section_changed_since_step_5_makes_the_proposal_outdated(session, config, origin, change: str) -> None:
    proposal = add_proposal(session)
    new = GUIDE.replace("30 seconds", "45 seconds") if change == "changed" else GUIDE.replace(
        "## Payment time limit\n\nUnpaid orders are cancelled after 30 seconds.\n\n", "")
    edited = origin.commit("Edited by hand", {PATH: new})
    run(session, config, proposal)
    assert origin.head() == edited
    assert (proposal.state, proposal.revision) == ("outdated", 5)
    assert "Payment time limit" in proposal.failure_reason
    assert revisions(session, proposal) == []


def test_a_new_section_whose_identifier_is_taken_makes_the_proposal_outdated(session, config, origin) -> None:
    proposal = add_proposal(session, edits=[
        SectionEdit(section_id="#Currency", heading=None, link_sources=["catalog"], old_text=None, section_fingerprint=None,
                    proposed_text="X.\n", new_heading="Currency", final_text="X.\n"),
    ])
    before = origin.head()
    run(session, config, proposal)
    assert origin.head() == before
    assert proposal.state == "outdated"
    assert "Currency" in proposal.failure_reason


def test_an_earlier_write_is_recognized_and_not_repeated(session, config, origin) -> None:
    proposal = add_proposal(session)
    run(session, config, proposal)
    written = origin.head()
    proposal.state, proposal.revision = "applying", 4  # the database was not committed after the push (a crash)
    session.query(Revision).filter(Revision.proposal_id == proposal.id).delete()
    run(session, config, proposal)
    assert origin.head() == written
    assert (proposal.state, proposal.revision) == ("accepted", 5)
    assert [r.commit for r in revisions(session, proposal)] == [written]


class MovingDocs(GitDocumentationConnector):
    """Someone pushes to the branch right before each of the first `moves` writes."""

    def __init__(self, clones_dir: Path, origin: GitRepo, moves: int) -> None:
        super().__init__(clones_dir)
        self.origin, self.moves, self.writes = origin, moves, 0

    def write(self, target, parent, path, content, message):
        self.writes += 1
        if self.writes <= self.moves:
            self.origin.commit(f"Someone else {self.writes}", {"other.md": f"# Other {self.writes}\n"})
        return super().write(target, parent, path, content, message)


class OtherSystemDocs(GitDocumentationConnector):
    """A connector of another system: its first write reports only the exception of the interface."""

    def __init__(self, clones_dir: Path) -> None:
        super().__init__(clones_dir)
        self.writes = 0

    def write(self, target, parent, path, content, message):
        self.writes += 1
        if self.writes == 1:
            raise TargetMoved("the target moved")
        return super().write(target, parent, path, content, message)


def test_a_moved_target_reported_by_any_connector_is_repeated(session, config, origin) -> None:
    proposal = add_proposal(session)
    docs = OtherSystemDocs(config.clones_dir)
    run(session, config, proposal, docs)
    assert docs.writes == 2
    assert proposal.state == "accepted"


def test_a_rejected_push_is_repeated_on_the_new_head(session, config, origin) -> None:
    proposal = add_proposal(session)
    docs = MovingDocs(config.clones_dir, origin, moves=1)
    run(session, config, proposal, docs)
    assert docs.writes == 2
    assert origin.git("log", "-1", "--format=%s", "HEAD^") == "Someone else 1"
    assert proposal.state == "accepted"


def test_a_push_rejected_too_often_fails_the_job(session, config, origin) -> None:
    proposal = add_proposal(session)
    docs = MovingDocs(config.clones_dir, origin, moves=10)
    with pytest.raises(TargetMoved):
        run(session, config, proposal, docs)
    assert docs.writes == 1 + config.limits.push_retries
    assert proposal.state == "applying"


def test_after_the_last_attempt_the_proposal_is_apply_failed(session, config) -> None:
    proposal = add_proposal(session)
    fail_write(session, {"proposal_id": proposal.id}, "PushRejected: the branch moved")
    assert (proposal.state, proposal.revision) == ("apply_failed", 5)
    assert "the branch moved" in proposal.failure_reason


@pytest.mark.parametrize("state", ["accepted", "rejected", "outdated"])
def test_a_proposal_that_is_no_longer_applying_is_left_as_it_is(session, config, origin, state: str) -> None:
    proposal = add_proposal(session, state=state)
    before = origin.head()
    run(session, config, proposal)
    assert origin.head() == before
    assert (proposal.state, proposal.revision) == (state, 4)


def test_a_replayed_proposal_is_never_written(session, config, origin) -> None:
    proposal = add_proposal(session, replay=True)
    before = origin.head()
    run(session, config, proposal)
    assert origin.head() == before
    assert (proposal.state, proposal.revision) == ("apply_failed", 5)
    assert "replayed" in proposal.failure_reason
