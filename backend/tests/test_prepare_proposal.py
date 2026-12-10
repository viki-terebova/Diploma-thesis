"""The job *prepare proposal*, steps 5-8.

Requirements checked here, with fake connectors and a fake model:
- the first version of the proposal is stored with its document fingerprint; every sent section with its
  old text, proposed text or reason for no edit, new heading, fingerprint, link sources, the ids of the
  key changes and the quality problems, markings, and value sources; hints and questions with the
  version;
- step 7: an answer that fails a blocking check is retried with the reason; warnings are stored with the
  section edit, and values without lexical support get markings *added by check*;
- step 8: the owner team is the last matching entry of the documentation catalog, otherwise the default
  team; the proposal moves to `needs_context` with a question, otherwise to `ready_for_review`; the result
  of the document is *proposal*;
- if no section needs an edit, the proposal ends as `not_needed` and the document as *no edit needed*;
- an invalid documentation catalog makes the document unprocessed before the model is asked;
- a section left out in step 5 is stored with its reason and without a proposed text;
- the new section of a gap is identified by its heading, has no old text and no fingerprint;
- the request contains the key changes and the file changes of every change event of the proposal;
- every request to the model is stored with the job, the change event, and, once it exists, the version;
- a rejected answer, a request that is too large, or a document that cannot be prepared leaves the `draft`
  with the reason; the result of the document is *unprocessed* with the reason and the proposal; another attempt reuses the draft and clears the reason; when that attempt's job fails for the
  last time, the draft carries the reason again, like its document;
- a document that is already finished is not prepared again; an unconfigured target makes the
  document unprocessed; an unreachable model and a postponement are left to the job runner;
- an unprocessed document has the kind of its reason: *by hand* for a request that is too large and
  for a document that cannot be prepared, *failed* otherwise; a document prepared later has no kind;
- *process again*: a new `draft` is reserved with the sections and change events of the outdated proposal
  and prepared from the current text; the outdated proposal stays `outdated` and names the new proposal; an open
  proposal that shares a section is superseded as in step 5; a finished run is not repeated;
- a document named by the reviewer: its sections keep the mark *named by the reviewer*, and so does the new
  section of a gap there;
- a replayed change is prepared, with its round of hints, on the documentation version of its trigger, not
  on the head; without a version of the target the document is unprocessed *by hand*;
- the round of hints: the hinted sections are sent with the original ones in one more request with the
  guidelines, and the second answer replaces the first; a hinted section is reserved with the link source *hint*
  and its hint is *added*; a hinted section answered *no edit needed* is stored but released; a section of another
  open proposal is not added and its hint names that proposal; a section with a secret is neither sent nor
  reserved and its hint *could not be prepared*; a second request that fails keeps the first answer, releases the
  hinted sections, and their hints *could not be prepared*; hints of the second answer are *only shown*; a gap runs
  no round; an unreachable model during the round is left to the job runner; every request is stored with the
  version;
- the running step: the job reports load, generate, check, and route in this order; generating again
  after a rejected answer names the rejection and the attempt of the answer; the round of hints is named.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ariadne_doc_assistant.configuration import AriadneConfig, Limits, ModelConfig, SourceConfig, TargetConfig
from ariadne_doc_assistant.jobs import progress
from ariadne_doc_assistant.jobs.queue import Postpone
from ariadne_doc_assistant.model import ModelAnswer, ModelUnavailable
from ariadne_doc_assistant.sections import parse_sections
from ariadne_doc_assistant.storage.enums import ProposalState
from ariadne_doc_assistant.storage.models import (
    Candidate,
    ChangeEvent,
    CheckWarning,
    DocumentResult,
    FileChange,
    Hint,
    KeyChange,
    Marking,
    ModelRequest,
    Proposal,
    ProposalChange,
    ProposalSection,
    ProposalVersion,
    Question,
    SectionEdit,
    SourceRepository,
    Trigger,
    ValueSource,
)
from ariadne_doc_assistant.workflow.load import SECRET_REASON, document_fingerprint, fingerprint
from ariadne_doc_assistant.workflow.prepare_proposal import fail_document, prepare_proposal

TARGET, PATH = "customer-docs", "guide/payments.md"

DOCUMENT = """# Payments

## Payment time limit

Unpaid orders are cancelled after 30 seconds.

## Keys

aws_access_key_id = AKIAIOSFODNN7EXAMPLE

## Support

Write to support.
"""

CATALOG = """products:
  - name: Payments
    functionalities:
      - name: Payment time limit
        keys: [payment.timeout_seconds]
        documents: [customer-docs:guide/payments.md]
"""


DOCS_CATALOG = """owners:
  - path: guide/**
    team: team-b
  - path: guide/payments.md
    team: team-c
"""


class FakeDocs:
    def __init__(self, text: str | None = DOCUMENT, catalog: str | None = DOCS_CATALOG) -> None:
        self.text, self.catalog = text, catalog
        self.catalog_versions: list[str] = []

    def fetch(self, target):
        return "h1"

    def read_catalog(self, target, version):
        self.catalog_versions.append(version)
        return self.catalog

    def read_sections(self, target, path, version):
        return parse_sections(self.text) if self.text is not None and path == PATH else []


class FakeSources:
    def fetch(self, repository):
        pass

    def read_catalog(self, repository, version):
        return CATALOG


class FakeModel:
    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.requests: list[list[str]] = []

    def complete(self, parts, response_schema) -> ModelAnswer:
        self.requests.append(list(parts))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return ModelAnswer(text=answer if isinstance(answer, str) else json.dumps(answer), model="fake-model",
                           settings={"temperature": 0}, input_tokens=100, cached_input_tokens=50, output_tokens=20)


def edit(ref: str, text: str = "Unpaid orders are cancelled after 60 seconds.\n", **extra) -> dict:
    return {"ref": ref, "no_edit_needed": False, "no_edit_reason": None, "new_text": text, "new_heading": None,
            "changes": ["k1"], "problems": ["correctness"],
            "markings": [{"kind": "observation", "text": "60 seconds", "justification": "New value of k1."}],
            "value_sources": [{"value": "60", "input": "k1"}], **extra}


GOOD = {"sections": [edit("s1")], "questions": ["Does it apply to bank transfers?"], "hints": []}


@pytest.fixture
def config(tmp_path) -> AriadneConfig:
    return AriadneConfig(
        clones_dir=tmp_path,
        sources=[SourceConfig(name="payment-config", url="u", branch="main", watched_files=["*.yaml"])],
        documentation_targets=[TargetConfig(name=TARGET, url="u", branch="main")],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
        limits=Limits(model_answer_retries=1),
    )


def add_event(session: Session, *sections: str, old="30", new="60") -> ChangeEvent:
    source = session.scalars(select(SourceRepository).where(SourceRepository.name == "payment-config")).one_or_none()
    if source is None:
        source = SourceRepository(name="payment-config", tracked_branch="main")
        session.add(source)
        session.flush()
    event = ChangeEvent(source_repository_id=source.id, version_before="a" * 40, version_after="b" * 40,
                        description_masked=f"Set the limit to {new}")
    session.add(event)
    session.flush()
    session.add(KeyChange(change_event_id=event.id, position=0, file="config/payment.yaml",
                          key_path=["payment", "timeout_seconds"], type="modified", old_value_masked=old,
                          new_value_masked=new))
    for section_id in sections:
        session.add(Candidate(change_event_id=event.id, target=TARGET, document_path=PATH, section_id=section_id,
                              found_by=["catalog", "search"], selected=True, reason="affected"))
    session.flush()
    return event


def run(session, config, event, model, docs=None, new_section=False):
    session.info["job_id"] = None
    payload = {"change_event_id": event.id, "target": TARGET, "document_path": PATH, "new_section": new_section}
    prepare_proposal(session, payload, config, FakeSources(), docs or FakeDocs(), model)


def result_of(session, event) -> DocumentResult:
    return session.scalars(select(DocumentResult).where(DocumentResult.change_event_id == event.id)).one()


def test_the_first_version_is_stored_with_every_section(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    run(session, config, event, FakeModel(GOOD))

    result = result_of(session, event)
    proposal = session.get(Proposal, result.proposal_id)
    assert (proposal.state, proposal.failure_reason, result.outcome) == (ProposalState.NEEDS_CONTEXT, None, "proposal")
    assert proposal.owner_team == "team-c"
    [version] = session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == proposal.id)).all()
    assert (version.number, version.reason) == (1, "first")
    assert version.document_fingerprint == document_fingerprint(parse_sections(DOCUMENT))
    [section] = session.scalars(select(SectionEdit).where(SectionEdit.version_id == version.id)).all()
    key_change = session.scalars(select(KeyChange).where(KeyChange.change_event_id == event.id)).one()
    assert (section.section_id, section.heading) == ("#Payment time limit", "Payment time limit")
    assert section.old_text == "\nUnpaid orders are cancelled after 30 seconds.\n\n"
    assert section.proposed_text == "Unpaid orders are cancelled after 60 seconds.\n"
    assert section.final_text is None
    assert section.section_fingerprint == fingerprint(section.old_text)
    assert section.link_sources == ["catalog", "search"]
    assert (section.key_change_ids, section.problems) == ([key_change.id], ["correctness"])
    assert [(m.kind, m.text) for m in session.scalars(select(Marking).where(Marking.section_edit_id == section.id))] == [
        ("observation", "60 seconds")]
    assert [(v.value, v.input) for v in session.scalars(select(ValueSource).where(ValueSource.section_edit_id == section.id))] == [
        ("60", "key change config/payment.yaml payment.timeout_seconds")]
    assert [q.text for q in session.scalars(select(Question).where(Question.version_id == version.id))] == [
        "Does it apply to bank transfers?"]


def test_a_section_found_by_query_expansion_is_stored_with_that_link_source(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    candidate = session.scalars(select(Candidate).where(Candidate.change_event_id == event.id)).one()
    candidate.found_by = ["search", "expansion"]
    session.flush()
    run(session, config, event, FakeModel(GOOD))
    section = session.scalars(select(SectionEdit)).one()
    assert section.link_sources == ["search", "expansion"]


def test_a_section_with_a_secret_is_stored_with_its_reason_and_never_sent(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit", "#Keys")
    model = FakeModel({"sections": [edit("s1")], "questions": [], "hints": []})
    run(session, config, event, model)
    assert not any("AKIAIOSFODNN7EXAMPLE" in part for part in model.requests[0])
    keys = session.scalars(select(SectionEdit).where(SectionEdit.section_id == "#Keys")).one()
    assert keys.excluded_reason == SECRET_REASON
    assert keys.proposed_text is None


def test_the_new_section_of_a_gap_is_identified_by_its_heading(session: Session, config) -> None:
    event = add_event(session)
    new = edit("new", text="Unpaid orders are cancelled after 60 seconds.\n", new_heading="Payment window")
    run(session, config, event, FakeModel({"sections": [new], "questions": [], "hints": []}), new_section=True)
    section = session.scalars(select(SectionEdit)).one()
    assert (section.section_id, section.new_heading, section.old_text, section.section_fingerprint) == (
        "#Payment window", "Payment window", None, None)
    assert section.link_sources == ["catalog"]


def test_the_request_has_the_key_changes_of_every_change_event_of_the_proposal(session: Session, config) -> None:
    first = add_event(session, "#Payment time limit", old="30", new="45")
    run(session, config, first, FakeModel(GOOD))
    session.get(Proposal, result_of(session, first).proposal_id).state = ProposalState.READY_FOR_REVIEW.value
    second = add_event(session, "#Payment time limit", old="45", new="60")
    model = FakeModel(GOOD)
    run(session, config, second, model)
    change = model.requests[0][3]
    k1, k2 = change.index("k1"), change.index("k2")
    assert k1 < k2 and "30" in change[k1:k2] and "60" in change[k2:]


def test_the_request_has_the_file_changes_of_the_change_event(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    session.add(FileChange(change_event_id=event.id, position=0, file="src/payment/retry.py",
                           diff_masked="-    return 2 * attempt\n+    return 5 * attempt\n",
                           blocks_masked=[{"name": "retry_delay", "before": "return 2 * attempt",
                                           "after": "return 5 * attempt"}],
                           snippets_masked=[]))
    session.flush()
    model = FakeModel(GOOD)
    run(session, config, event, model)
    change = model.requests[0][3]
    f1 = change.index("f1")
    assert "src/payment/retry.py" in change[f1:] and "5 * attempt" in change[f1:]


def test_every_request_is_stored_with_the_job_the_event_and_the_version(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    run(session, config, event, FakeModel("not JSON", GOOD))
    version = session.scalars(select(ProposalVersion)).one()
    requests = session.scalars(select(ModelRequest).order_by(ModelRequest.id)).all()
    assert [(r.purpose, r.change_event_id, r.proposal_version_id) for r in requests] == [
        ("generate", event.id, version.id), ("generate", event.id, version.id)]
    assert "JSON" in requests[0].validation_error and requests[1].validation_error is None
    assert (requests[1].model, requests[1].input_tokens, requests[1].cached_input_tokens) == ("fake-model", 100, 50)
    assert len(requests[0].request["parts"]) == 4 and len(requests[1].request["parts"]) == 5


def test_a_rejected_answer_leaves_the_draft_with_the_reason(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    run(session, config, event, FakeModel("x", "y"))
    result = result_of(session, event)
    proposal = session.get(Proposal, result.proposal_id)
    assert proposal.state == ProposalState.DRAFT
    assert "failed validation" in proposal.failure_reason
    assert (result.outcome, result.reason) == ("unprocessed", proposal.failure_reason)
    assert result.reason_kind == "failed"
    assert session.scalars(select(ProposalVersion)).all() == []
    assert len(session.scalars(select(ModelRequest)).all()) == 2


def test_another_attempt_reuses_the_draft_and_clears_the_reason(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    run(session, config, event, FakeModel("x", "y"))
    first = result_of(session, event).proposal_id
    run(session, config, event, FakeModel(GOOD))
    result = result_of(session, event)
    proposal = session.get(Proposal, result.proposal_id)
    assert proposal.id == first
    assert (proposal.state, proposal.failure_reason, result.outcome, result.reason) == ("needs_context", None, "proposal", None)
    assert result.reason_kind is None
    assert session.scalars(select(ProposalVersion)).one().number == 1


def test_a_job_that_fails_for_the_last_time_leaves_the_draft_of_its_document_with_the_reason(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    run(session, config, event, FakeModel("x", "y"))
    result = result_of(session, event)
    draft = session.get(Proposal, result.proposal_id)
    draft.failure_reason, result.outcome, result.reason = None, None, None
    session.flush()
    payload = {"change_event_id": str(event.id), "target": TARGET, "document_path": PATH, "new_section": False}
    fail_document(session, payload, "ModelUnavailable: connection refused")
    assert (draft.state, draft.failure_reason) == ("draft", "ModelUnavailable: connection refused")
    assert (result.outcome, result.reason, result.reason_kind) == ("unprocessed", draft.failure_reason, "failed")


def test_a_request_that_is_too_large_leaves_the_draft_with_the_reason(session: Session, config) -> None:
    small = config.model_copy(update={"models": [ModelConfig(name="m", max_request_tokens=10)]})
    event = add_event(session, "#Payment time limit")
    model = FakeModel(GOOD)
    run(session, small, event, model)
    result = result_of(session, event)
    assert model.requests == []
    assert result.outcome == "unprocessed" and "too large" in result.reason
    assert result.reason_kind == "by_hand"
    assert session.get(Proposal, result.proposal_id).failure_reason == result.reason


def test_a_document_that_cannot_be_prepared_leaves_the_draft_with_the_reason(session: Session, config) -> None:
    event = add_event(session, "#Refunds")
    model = FakeModel(GOOD)
    run(session, config, event, model)
    result = result_of(session, event)
    assert model.requests == []
    assert result.outcome == "unprocessed" and "#Refunds" in result.reason
    assert result.reason_kind == "by_hand"
    assert session.get(Proposal, result.proposal_id).failure_reason == result.reason


def test_a_finished_document_is_not_prepared_again(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    session.add(DocumentResult(change_event_id=event.id, target=TARGET, document_path=PATH, outcome="proposal"))
    session.flush()
    model = FakeModel(GOOD)
    run(session, config, event, model)
    assert model.requests == []
    assert session.scalars(select(Proposal)).all() == []


def test_an_unconfigured_target_makes_the_document_unprocessed(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    other = config.model_copy(update={"documentation_targets": []})
    run(session, other, event, FakeModel(GOOD))
    result = result_of(session, event)
    assert (result.outcome, result.proposal_id) == ("unprocessed", None)
    assert "customer-docs" in result.reason
    assert result.reason_kind == "failed"


def test_an_unreachable_model_and_a_postponement_are_left_to_the_job_runner(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    with pytest.raises(ModelUnavailable):
        run(session, config, event, FakeModel(ModelUnavailable("connection refused")))
    session.rollback()
    event = add_event(session, "#Payment time limit")
    run(session, config, event, FakeModel(GOOD))
    session.get(Proposal, result_of(session, event).proposal_id).state = ProposalState.APPLYING.value
    later = add_event(session, "#Payment time limit")
    with pytest.raises(Postpone):
        run(session, config, later, FakeModel(GOOD))


NO_QUESTION = {"sections": [edit("s1")], "questions": [], "hints": []}


def test_a_proposal_without_a_question_is_ready_for_review_by_the_owner_team(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    docs = FakeDocs()
    run(session, config, event, FakeModel(NO_QUESTION), docs=docs)
    result = result_of(session, event)
    proposal = session.get(Proposal, result.proposal_id)
    assert (proposal.state, proposal.owner_team, proposal.revision) == ("ready_for_review", "team-c", 1)
    assert (result.outcome, result.reason) == ("proposal", None)
    assert docs.catalog_versions == ["h1"]


def test_a_document_without_an_owner_goes_to_the_default_team(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    run(session, config, event, FakeModel(NO_QUESTION), docs=FakeDocs(catalog=None))
    assert session.get(Proposal, result_of(session, event).proposal_id).owner_team == "team-docs"


def test_no_edit_needed_ends_the_proposal_as_not_needed(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    unchanged = {"ref": "s1", "no_edit_needed": True, "no_edit_reason": "The limit is not stated here.",
                 "new_text": None, "new_heading": None, "changes": [], "problems": [], "markings": [], "value_sources": []}
    run(session, config, event, FakeModel({"sections": [unchanged], "questions": [], "hints": []}))
    result = result_of(session, event)
    proposal = session.get(Proposal, result.proposal_id)
    assert proposal.state == "not_needed"
    assert (result.outcome, result.reason) == ("no_edit_needed", "The limit is not stated here.")
    assert session.scalars(select(SectionEdit)).one().no_edit_needed is True


def test_an_invalid_documentation_catalog_makes_the_document_unprocessed_before_the_model(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    model = FakeModel(NO_QUESTION)
    run(session, config, event, model, docs=FakeDocs(catalog="owners: [{path: a.md}]"))
    result = result_of(session, event)
    assert model.requests == []
    assert result.outcome == "unprocessed" and ".ariadne/catalog.yaml" in result.reason
    assert result.reason_kind == "failed"
    assert session.get(Proposal, result.proposal_id).state == "draft"


def test_an_answer_that_fails_a_blocking_check_is_retried_with_the_reason(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    leaky = {"sections": [edit("s1", text="The password is ***.\n", markings=[], value_sources=[])],
             "questions": [], "hints": []}
    model = FakeModel(leaky, NO_QUESTION)
    run(session, config, event, model)
    assert "check 8" in model.requests[1][4]
    errors = [r.validation_error for r in session.scalars(select(ModelRequest).order_by(ModelRequest.id))]
    assert "check 8" in errors[0] and errors[1] is None
    assert session.get(Proposal, result_of(session, event).proposal_id).state == "ready_for_review"


def test_warnings_and_markings_of_step_7_are_stored_with_the_section(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    text = "Unpaid orders are cancelled after 60 seconds, not 30 seconds; at most 3 attempts.\n"
    run(session, config, event, FakeModel({"sections": [edit("s1", text=text)], "questions": [], "hints": []}))
    section = session.scalars(select(SectionEdit)).one()
    warnings = [(w.check, w.detail) for w in session.scalars(select(CheckWarning).where(CheckWarning.section_edit_id == section.id))]
    assert any(c == 3 and "30" in d and "payment.timeout_seconds" in d for c, d in warnings)
    added = [(m.kind, m.text) for m in session.scalars(select(Marking).where(Marking.section_edit_id == section.id))]
    assert ("added_by_check", "3") in added and ("observation", "60 seconds") in added


# --- processing an outdated proposal again ------------------------------------------------


def outdated_proposal(session: Session, config) -> tuple[ChangeEvent, Proposal]:
    """An outdated proposal as the action *process again* leaves it: its document is in progress again."""
    event = add_event(session, "#Payment time limit")
    run(session, config, event, FakeModel(NO_QUESTION))
    result = result_of(session, event)
    proposal = session.get(Proposal, result.proposal_id)
    proposal.state = ProposalState.OUTDATED.value
    proposal.failure_reason = "edited outside Ariadne since the proposal was prepared: Payment time limit was changed"
    result.outcome = None
    session.flush()
    return event, proposal


def run_again(session, config, event, proposal, model, docs=None) -> None:
    session.info["job_id"] = None
    payload = {"proposal_id": str(proposal.id), "change_event_id": str(event.id), "target": TARGET,
               "document_path": PATH, "new_section": False}
    prepare_proposal(session, payload, config, FakeSources(), docs or FakeDocs(), model)


def proposal_events(session, proposal: Proposal) -> set:
    return set(session.scalars(select(ProposalChange.change_event_id).where(ProposalChange.proposal_id == proposal.id)))


def test_processing_again_prepares_a_new_proposal_from_the_current_text(session: Session, config) -> None:
    event, old = outdated_proposal(session, config)
    hinted = ProposalVersion(proposal_id=old.id, number=2, reason="answer", document_fingerprint="f")
    session.add_all([hinted, ProposalSection(proposal_id=old.id, section_id="#Support")])
    session.flush()
    session.add(SectionEdit(version_id=hinted.id, section_id="#Support", heading="Support", link_sources=["hint"],
                            old_text="\nWrite to support.\n", proposed_text="Write to support soon.\n",
                            section_fingerprint=fingerprint("\nWrite to support.\n")))
    session.flush()
    revision = old.revision
    current = FakeDocs(text=DOCUMENT.replace("after 30 seconds", "after 45 seconds"))
    both = {"sections": [edit("s1"), edit("s2", text="Write to support within 60 seconds.\n")], "questions": [],
            "hints": []}
    model = FakeModel(both)
    run_again(session, config, event, old, model, current)

    result = result_of(session, event)
    new = session.get(Proposal, result.proposal_id)
    assert new.id != old.id
    assert (new.state, result.outcome) == ("ready_for_review", "proposal")
    assert (old.state, old.superseded_by_id, old.revision) == ("outdated", new.id, revision + 1)
    reserved = set(session.scalars(select(ProposalSection.section_id).where(ProposalSection.proposal_id == new.id)))
    assert reserved == {"#Payment time limit", "#Support"}
    assert proposal_events(session, new) == {event.id}
    version = session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == new.id)).one()
    edits = {e.section_id: e for e in session.scalars(select(SectionEdit).where(SectionEdit.version_id == version.id))}
    assert "45 seconds" in edits["#Payment time limit"].old_text
    assert edits["#Support"].proposed_text == "Write to support within 60 seconds.\n"


def test_processing_again_keeps_every_change_event_of_the_outdated_proposal(session: Session, config) -> None:
    first = add_event(session, "#Payment time limit", old="30", new="45")
    run(session, config, first, FakeModel(NO_QUESTION))
    second = add_event(session, "#Payment time limit", old="45", new="60")
    run(session, config, second, FakeModel(NO_QUESTION))
    result = result_of(session, second)
    old = session.get(Proposal, result.proposal_id)
    assert proposal_events(session, old) == {first.id, second.id}
    old.state, result.outcome = ProposalState.OUTDATED.value, None
    session.flush()
    run_again(session, config, second, old, FakeModel(NO_QUESTION))
    new = session.get(Proposal, result_of(session, second).proposal_id)
    assert new.id != old.id
    assert proposal_events(session, new) == {first.id, second.id}


def test_a_proposal_processed_again_is_not_processed_again(session: Session, config) -> None:
    event, old = outdated_proposal(session, config)
    run_again(session, config, event, old, FakeModel(NO_QUESTION))
    model = FakeModel(NO_QUESTION)
    run_again(session, config, event, old, model)
    assert model.requests == []
    assert len(session.scalars(select(Proposal)).all()) == 2


def test_processing_again_supersedes_an_open_proposal_of_a_shared_section(session: Session, config) -> None:
    first, old = outdated_proposal(session, config)
    second = add_event(session, "#Payment time limit", old="60", new="90")
    run(session, config, second, FakeModel(NO_QUESTION))
    open_one = session.get(Proposal, result_of(session, second).proposal_id)
    assert open_one.state == "ready_for_review"
    run_again(session, config, first, old, FakeModel(NO_QUESTION))
    new = session.get(Proposal, result_of(session, first).proposal_id)
    assert (open_one.state, open_one.superseded_by_id) == ("superseded", new.id)
    assert proposal_events(session, new) == {first.id, second.id}
    assert old.superseded_by_id == new.id


# --- a document named by the reviewer -----------------------------------------------------


def test_the_sections_of_a_document_named_by_the_reviewer_keep_the_mark(session: Session, config) -> None:
    event = add_event(session)
    session.add(Candidate(change_event_id=event.id, target=TARGET, document_path=PATH, section_id="#Payment time limit",
                          found_by=["search", "reviewer"], selected=True, reason="affected"))
    session.flush()
    session.info["job_id"] = None
    payload = {"change_event_id": event.id, "target": TARGET, "document_path": PATH, "new_section": False,
               "named_in": str(uuid.uuid7())}
    prepare_proposal(session, payload, config, FakeSources(), FakeDocs(), FakeModel(NO_QUESTION))
    section = session.scalars(select(SectionEdit)).one()
    assert set(section.link_sources) == {"search", "reviewer"}


def test_the_new_section_of_a_gap_in_a_document_named_by_the_reviewer_is_marked_so(session: Session, config) -> None:
    event = add_event(session)
    new = edit("new", text="Unpaid orders are cancelled after 60 seconds.\n", new_heading="Payment window")
    session.info["job_id"] = None
    payload = {"change_event_id": event.id, "target": TARGET, "document_path": PATH, "new_section": True,
               "named_in": str(uuid.uuid7())}
    prepare_proposal(session, payload, config, FakeSources(), FakeDocs(),
                     FakeModel({"sections": [new], "questions": [], "hints": []}))
    section = session.scalars(select(SectionEdit)).one()
    assert (section.section_id, section.link_sources) == ("#Payment window", ["reviewer"])


# --- a replayed change ----------------------------------------------------------------------


class VersionedDocs(FakeDocs):
    def __init__(self, texts: dict[str, str]) -> None:
        super().__init__()
        self.texts = texts

    def resolve(self, target, version):
        return version

    def read_sections(self, target, path, version):
        return parse_sections(self.texts[version]) if path == PATH else []


HEAD_DOCUMENT = DOCUMENT.replace("after 30 seconds", "after 60 seconds").replace(
    "Write to support.", "Write to support within 60 seconds.")


def add_replayed_event(session: Session, documentation_versions: dict[str, str]) -> ChangeEvent:
    event = add_event(session, "#Payment time limit")
    event.replay = True
    session.add(Trigger(source_repository_id=event.source_repository_id, version=event.version_after,
                        documentation_versions=documentation_versions, result="processed", change_event_id=event.id))
    session.flush()
    return event


def test_a_replayed_change_is_prepared_on_the_documentation_version_of_its_trigger(session: Session, config) -> None:
    event = add_replayed_event(session, {TARGET: "old"})
    model = FakeModel(NO_QUESTION)
    run(session, config, event, model, docs=VersionedDocs({"h1": HEAD_DOCUMENT, "old": DOCUMENT}))

    request = "\n".join(model.requests[0])
    assert "Unpaid orders are cancelled after 30 seconds." in request
    assert "cancelled after 60 seconds" not in request
    proposal = session.get(Proposal, result_of(session, event).proposal_id)
    assert "cancelled after 30 seconds" in edits_of(session, proposal.id)["#Payment time limit"].old_text


def test_the_round_of_hints_of_a_replayed_change_uses_the_same_documentation_version(session: Session, config) -> None:
    event = add_replayed_event(session, {TARGET: "old"})
    model = FakeModel(hinting(), BOTH)
    run(session, config, event, model, docs=VersionedDocs({"h1": HEAD_DOCUMENT, "old": DOCUMENT}))

    assert "within 60 seconds" not in "\n".join(model.requests[1][1:])
    proposal = session.get(Proposal, result_of(session, event).proposal_id)
    assert edits_of(session, proposal.id)["#Support"].old_text == "\nWrite to support.\n"


def test_a_replayed_change_without_a_version_of_the_target_is_left_by_hand(session: Session, config) -> None:
    event = add_replayed_event(session, {"other-docs": "old"})
    model = FakeModel(NO_QUESTION)
    run(session, config, event, model, docs=VersionedDocs({"h1": HEAD_DOCUMENT, "old": DOCUMENT}))

    assert model.requests == []
    result = result_of(session, event)
    assert (result.outcome, result.reason_kind) == ("unprocessed", "by_hand")


# --- the round of hints -------------------------------------------------------------------


def hinting(ref: str = "o3") -> dict:
    return {"sections": [edit("s1")], "questions": [], "hints": [{"ref": ref, "reason": "May mention the limit."}]}


SUPPORT = "Write to support within 60 seconds.\n"
BOTH = {"sections": [edit("s1"), edit("s2", text=SUPPORT)], "questions": [],
        "hints": [{"ref": "o1", "reason": "The title may name the limit."}]}


def hints_of(session: Session, proposal_id) -> list[tuple]:
    version = session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == proposal_id)).one()
    return sorted((h.section_id, h.reason, h.outcome, h.other_proposal_id)
                  for h in session.scalars(select(Hint).where(Hint.version_id == version.id)))


def reserved_of(session: Session, proposal_id) -> set[str]:
    return set(session.scalars(select(ProposalSection.section_id).where(ProposalSection.proposal_id == proposal_id)))


def edits_of(session: Session, proposal_id) -> dict[str, SectionEdit]:
    version = session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == proposal_id)).one()
    return {e.section_id: e for e in session.scalars(select(SectionEdit).where(SectionEdit.version_id == version.id))}


def test_hinted_sections_are_edited_with_the_original_ones_in_one_more_request(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    model = FakeModel(hinting(), BOTH)
    run(session, config, event, model)

    assert len(model.requests) == 2
    first, second = model.requests
    assert second[0] == first[0]
    assert "Write to support." in second[2] and "Unpaid orders are cancelled after 30 seconds." in second[2]
    proposal = session.get(Proposal, result_of(session, event).proposal_id)
    assert (proposal.state, result_of(session, event).outcome) == ("ready_for_review", "proposal")
    edits = edits_of(session, proposal.id)
    assert set(edits) == {"#Payment time limit", "#Support"}
    assert (edits["#Support"].proposed_text, edits["#Support"].link_sources) == (SUPPORT, ["hint"])
    assert edits["#Support"].old_text == "\nWrite to support.\n"
    assert reserved_of(session, proposal.id) == {"#Payment time limit", "#Support"}
    assert hints_of(session, proposal.id) == [("#Payments", "The title may name the limit.", "only_shown", None),
                                              ("#Support", "May mention the limit.", "added", None)]
    version = session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == proposal.id)).one()
    assert version.reason == "first"
    assert [r.proposal_version_id for r in session.scalars(select(ModelRequest))] == [version.id, version.id]


def test_a_hinted_section_that_needs_no_edit_is_stored_and_released(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    unchanged = {"ref": "s2", "no_edit_needed": True, "no_edit_reason": "Says nothing about time.", "new_text": None,
                 "new_heading": None, "changes": [], "problems": [], "markings": [], "value_sources": []}
    run(session, config, event, FakeModel(hinting(), {"sections": [edit("s1"), unchanged], "questions": [], "hints": []}))
    proposal = session.get(Proposal, result_of(session, event).proposal_id)
    assert proposal.state == "ready_for_review"
    support = edits_of(session, proposal.id)["#Support"]
    assert (support.no_edit_needed, support.no_edit_reason) == (True, "Says nothing about time.")
    assert reserved_of(session, proposal.id) == {"#Payment time limit"}
    assert hints_of(session, proposal.id) == [("#Support", "May mention the limit.", "added", None)]


def test_a_hinted_section_of_another_open_proposal_is_not_added(session: Session, config) -> None:
    support = add_event(session, "#Support")
    run(session, config, support, FakeModel({"sections": [edit("s1", text=SUPPORT)], "questions": [], "hints": []}))
    other = session.get(Proposal, result_of(session, support).proposal_id)
    event = add_event(session, "#Payment time limit")
    model = FakeModel(hinting())
    run(session, config, event, model)
    proposal = session.get(Proposal, result_of(session, event).proposal_id)
    assert len(model.requests) == 1
    assert (other.state, other.superseded_by_id) == ("ready_for_review", None)
    assert reserved_of(session, proposal.id) == {"#Payment time limit"}
    assert set(edits_of(session, proposal.id)) == {"#Payment time limit"}
    assert hints_of(session, proposal.id) == [("#Support", "May mention the limit.", "in_another_proposal", other.id)]


def test_a_hinted_section_with_a_secret_is_neither_sent_nor_reserved(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    model = FakeModel(hinting("o2"))
    run(session, config, event, model)
    proposal = session.get(Proposal, result_of(session, event).proposal_id)
    assert not any("AKIAIOSFODNN7EXAMPLE" in part for request in model.requests for part in request)
    assert proposal.state == "ready_for_review"
    assert reserved_of(session, proposal.id) == {"#Payment time limit"}
    assert set(edits_of(session, proposal.id)) == {"#Payment time limit"}
    assert hints_of(session, proposal.id) == [("#Keys", "May mention the limit.", "could_not_be_prepared", None)]


def test_a_hinted_section_with_a_secret_stays_out_of_the_round_of_the_others(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    first = {"sections": [edit("s1")], "questions": [],
             "hints": [{"ref": "o2", "reason": "Keys of the limit."}, {"ref": "o3", "reason": "May mention the limit."}]}
    run(session, config, event, FakeModel(first, BOTH | {"hints": []}))
    proposal = session.get(Proposal, result_of(session, event).proposal_id)
    assert set(edits_of(session, proposal.id)) == {"#Payment time limit", "#Support"}
    assert reserved_of(session, proposal.id) == {"#Payment time limit", "#Support"}
    assert hints_of(session, proposal.id) == [("#Keys", "Keys of the limit.", "could_not_be_prepared", None),
                                              ("#Support", "May mention the limit.", "added", None)]


def test_a_failed_second_request_keeps_the_first_answer(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    run(session, config, event, FakeModel(hinting(), "x", "y"))
    result = result_of(session, event)
    proposal = session.get(Proposal, result.proposal_id)
    assert (proposal.state, proposal.failure_reason, result.outcome) == ("ready_for_review", None, "proposal")
    edits = edits_of(session, proposal.id)
    assert set(edits) == {"#Payment time limit"}
    assert edits["#Payment time limit"].proposed_text == "Unpaid orders are cancelled after 60 seconds.\n"
    assert reserved_of(session, proposal.id) == {"#Payment time limit"}
    assert hints_of(session, proposal.id) == [("#Support", "May mention the limit.", "could_not_be_prepared", None)]
    version = session.scalars(select(ProposalVersion).where(ProposalVersion.proposal_id == proposal.id)).one()
    assert [r.proposal_version_id for r in session.scalars(select(ModelRequest))] == [version.id] * 3


def test_a_gap_runs_no_round(session: Session, config) -> None:
    event = add_event(session)
    new = edit("new", text="Unpaid orders are cancelled after 60 seconds.\n", new_heading="Payment window")
    model = FakeModel({"sections": [new], "questions": [],
                       "hints": [{"ref": "o4", "reason": "May mention the limit."}]})
    run(session, config, event, model, new_section=True)
    proposal = session.get(Proposal, result_of(session, event).proposal_id)
    assert len(model.requests) == 1
    assert hints_of(session, proposal.id) == [("#Support", "May mention the limit.", "only_shown", None)]
    assert "#Support" not in reserved_of(session, proposal.id)


def test_an_unreachable_model_during_the_round_is_left_to_the_job_runner(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    with pytest.raises(ModelUnavailable):
        run(session, config, event, FakeModel(hinting(), ModelUnavailable("connection refused")))


# --- the running step ---------------------------------------------------------------------


def listening(session: Session) -> list[tuple]:
    reported: list[tuple] = []
    progress.listen(session, lambda *step: reported.append(step))
    return reported


def test_the_steps_are_reported_in_order(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    reported = listening(session)
    run(session, config, event, FakeModel(GOOD))
    assert [r[0] for r in reported] == ["load", "generate", "check", "route"]


def test_generating_again_names_the_rejected_answer_and_the_attempt(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    reported = listening(session)
    run(session, config, event, FakeModel("not JSON", GOOD))
    assert [r for r in reported if r[0] == "generate"][-1] == ("generate", "answer_rejected", 2, 2)
    assert reported[-1][0] == "route"


def test_the_round_of_hints_is_named(session: Session, config) -> None:
    event = add_event(session, "#Payment time limit")
    reported = listening(session)
    run(session, config, event, FakeModel(hinting(), BOTH))
    assert [(r[0], r[1]) for r in reported] == [("load", None), ("generate", None), ("check", None),
                                                ("generate", "round_of_hints"), ("check", None), ("route", None)]
