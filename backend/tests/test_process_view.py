"""The process of a change for the change history.

Requirements checked here, without a database:
- the trunk has steps 1-4; steps 1-3 are done for every stored change event;
- step 4 follows the job *resolve change* while the event has no outcome: queued, running, retried after
  an error (with the error), failed; an unprocessed event is failed with its reason unless the job is
  running again; the outcomes without a document end the trunk with the outcome and its reason;
- there is one branch per document, from the jobs *prepare proposal* and the document results; a new
  section for a gap is marked;
- steps 5-8 follow the step the job reported: the steps before it are done, the step itself
  waits for the job or is failed with the reason, the steps after it are not yet; a job without a step
  waits at step 5; the step carries its note and the attempt of the answer; a job that ended without a
  step shows its status on all four steps, because the place is unknown;
- a document without an edit ends after step 6; an unprocessed document fails the step where its job
  stopped, or steps 5-8 when it is unknown;
- the proposal states of section 5.4 give steps 9 and 10: waiting for the review of the routed team, for
  an answer, for a new version, for the deployment, or for the write; a failed write or generation is
  failed with the reason; final states end the branch, a superseded one with the newer proposal;
- the newest job of a kind counts;
- the process is active while a step waits for the worker, not while it waits for a person;
- every step carries the jobs that carry it out, oldest first: steps 2-3 the jobs that processed
  the trigger, step 4 the jobs that resolved the change, steps 5-8 the jobs that prepared the proposal for
  the same document, step 10 the writes of the proposal of the branch; the jobs of no step are listed
  apart, so that no job is hidden.

Failed or by hand:
- an unprocessed event or document whose reason is of the kind *by hand* is shown *by hand*, not failed;
  without a kind it is failed;
- a documentation gap is *by hand* at step 4 with its reason; the other outcomes without a document are done;
- an outdated proposal is *by hand* at step 10 with its reason;
- a step that follows a job names its attempt and the maximum.
"""

from __future__ import annotations

import uuid

import pytest

from ariadne_doc_assistant.api.process import derive_process
from ariadne_doc_assistant.storage.enums import (
    ChangeOutcome,
    DocumentOutcome,
    JobState,
    JobType,
    ProposalState,
    ReasonKind,
)
from ariadne_doc_assistant.storage.models import ChangeEvent, DocumentResult, Job, Proposal

EVENT_ID = uuid.uuid7()
PROPOSAL_ID = uuid.uuid7()
OTHER_PROPOSAL_ID = uuid.uuid7()
NEWER_ID = uuid.uuid7()
DOC = ("customer-docs", "guide/payments.md")
NAMES = ["receive", "extract", "mask", "resolve", "load", "generate", "check", "route", "review", "apply"]


def event(outcome: ChangeOutcome | None = None, reason: str | None = None,
          kind: ReasonKind | None = None) -> ChangeEvent:
    return ChangeEvent(id=EVENT_ID, outcome=None if outcome is None else outcome.value, outcome_reason=reason,
                       reason_kind=None if kind is None else kind.value)


def job(type: JobType, state: JobState, attempts: int = 0, error: str | None = None, doc=DOC,
        new_section: bool = False, max_attempts: int = 3, step: str | None = None, note: str | None = None,
        answer_attempt: int | None = None, answer_attempts: int | None = None) -> Job:
    payload = {"change_event_id": str(EVENT_ID)}
    if type == JobType.PREPARE_PROPOSAL:
        payload |= {"target": doc[0], "document_path": doc[1], "new_section": new_section}
    return Job(id=uuid.uuid7(), type=type.value, state=state.value, attempts=attempts, last_error=error,
               payload=payload, max_attempts=max_attempts, step=step, step_note=note,
               answer_attempt=answer_attempt, answer_attempts=answer_attempts)


def result(outcome: DocumentOutcome | None, reason: str | None = None, proposal_id: uuid.UUID | None = None,
           doc=DOC, kind: ReasonKind | None = None) -> DocumentResult:
    return DocumentResult(change_event_id=EVENT_ID, target=doc[0], document_path=doc[1],
                          outcome=None if outcome is None else outcome.value, reason=reason, proposal_id=proposal_id,
                          reason_kind=None if kind is None else kind.value)


def proposal(state: ProposalState, team: str | None = "team-a", failure: str | None = None,
             superseded_by: uuid.UUID | None = None) -> Proposal:
    return Proposal(id=PROPOSAL_ID, code="ARI-P50", target=DOC[0], document_path=DOC[1], state=state.value, owner_team=team,
                    failure_reason=failure, superseded_by_id=superseded_by)


def statuses(steps) -> list[tuple[str, str]]:
    return [(s.name, s.status) for s in steps]


def resolved() -> tuple[ChangeEvent, list[Job]]:
    return event(ChangeOutcome.DOCUMENTS_PROCESSED), [job(JobType.RESOLVE_CHANGE, JobState.DONE, attempts=1)]


# --- the trunk ---------------------------------------------------------------------------------


def test_the_trunk_has_steps_1_to_4_and_1_to_3_are_done() -> None:
    process = derive_process(event(), [job(JobType.RESOLVE_CHANGE, JobState.WAITING)], [], {})
    assert [(s.step, s.name) for s in process.trunk] == list(enumerate(NAMES[:4], start=1))
    assert [s.status for s in process.trunk[:3]] == ["done"] * 3


@pytest.mark.parametrize(("state", "attempts", "error", "waiting_for"), [
    (JobState.WAITING, 0, None, "job_queued"),
    (JobState.TAKEN, 1, None, "job_running"),
    (JobState.WAITING, 1, "model unavailable", "job_retry"),
])
def test_step_4_waits_for_its_job(state, attempts, error, waiting_for) -> None:
    process = derive_process(event(), [job(JobType.RESOLVE_CHANGE, state, attempts, error)], [], {})
    step = process.trunk[3]
    assert (step.status, step.waiting_for, step.reason) == ("waiting", waiting_for, error)
    assert process.active is True


def test_step_4_failed_with_the_reason_of_the_unprocessed_event() -> None:
    process = derive_process(event(ChangeOutcome.UNPROCESSED, "the answer of the model is not valid JSON"),
                             [job(JobType.RESOLVE_CHANGE, JobState.FAILED, 3, "model unavailable")], [], {})
    step = process.trunk[3]
    assert (step.status, step.reason) == ("failed", "the answer of the model is not valid JSON")
    assert process.active is False


def test_a_retried_unprocessed_event_waits_for_the_new_job() -> None:
    jobs = [job(JobType.RESOLVE_CHANGE, JobState.FAILED, 3, "old"), job(JobType.RESOLVE_CHANGE, JobState.WAITING)]
    process = derive_process(event(ChangeOutcome.UNPROCESSED, "old"), jobs, [], {})
    assert (process.trunk[3].status, process.trunk[3].waiting_for) == ("waiting", "job_queued")


def test_a_failed_job_without_an_outcome_is_failed_with_its_error() -> None:
    process = derive_process(event(), [job(JobType.RESOLVE_CHANGE, JobState.FAILED, 3, "no handler")], [], {})
    assert (process.trunk[3].status, process.trunk[3].reason) == ("failed", "no handler")


@pytest.mark.parametrize("outcome", [
    ChangeOutcome.NO_KEY_CHANGE, ChangeOutcome.NO_DOCUMENTATION_CHANGE_NEEDED, ChangeOutcome.DOCUMENTATION_GAP,
])
def test_outcomes_without_a_document_end_the_trunk(outcome) -> None:
    process = derive_process(event(outcome, "Only a comment changed."), [], [], {})
    assert (process.end, process.end_reason) == (outcome.value, "Only a comment changed.")
    assert process.branches == []
    assert process.active is False


@pytest.mark.parametrize("outcome", [ChangeOutcome.NO_KEY_CHANGE, ChangeOutcome.NO_DOCUMENTATION_CHANGE_NEEDED])
def test_outcomes_that_need_nothing_are_done_at_step_4(outcome) -> None:
    assert derive_process(event(outcome), [], [], {}).trunk[3].status == "done"


def test_a_documentation_gap_is_by_hand_at_step_4() -> None:
    step = derive_process(event(ChangeOutcome.DOCUMENTATION_GAP, "Retries are new."), [], [], {}).trunk[3]
    assert (step.status, step.reason) == ("by_hand", "Retries are new.")


def test_an_unprocessed_event_of_the_kind_by_hand_is_by_hand() -> None:
    process = derive_process(event(ChangeOutcome.UNPROCESSED, "too large", ReasonKind.BY_HAND),
                             [job(JobType.RESOLVE_CHANGE, JobState.DONE, 1)], [], {})
    assert (process.trunk[3].status, process.trunk[3].reason) == ("by_hand", "too large")


def test_an_unprocessed_event_of_the_kind_failed_is_failed() -> None:
    process = derive_process(event(ChangeOutcome.UNPROCESSED, "no answer", ReasonKind.FAILED),
                             [job(JobType.RESOLVE_CHANGE, JobState.DONE, 1)], [], {})
    assert process.trunk[3].status == "failed"


@pytest.mark.parametrize(("state", "attempts"), [(JobState.TAKEN, 2), (JobState.WAITING, 1), (JobState.FAILED, 3)])
def test_a_step_that_follows_a_job_names_its_attempt(state, attempts) -> None:
    process = derive_process(event(), [job(JobType.RESOLVE_CHANGE, state, attempts, "error", max_attempts=4)], [], {})
    assert (process.trunk[3].attempt, process.trunk[3].max_attempts) == (attempts, 4)


def test_a_change_with_documents_does_not_end_the_trunk() -> None:
    ev, jobs = resolved()
    process = derive_process(ev, jobs + [job(JobType.PREPARE_PROPOSAL, JobState.WAITING)], [], {})
    assert process.trunk[3].status == "done"
    assert process.end is None


# --- the branches: steps 5-8 -------------------------------------------------------------------


def test_one_branch_per_document_in_the_order_of_the_jobs() -> None:
    ev, jobs = resolved()
    other = ("customer-docs", "guide/limits.md")
    jobs += [job(JobType.PREPARE_PROPOSAL, JobState.WAITING),
             job(JobType.PREPARE_PROPOSAL, JobState.WAITING, doc=other, new_section=True)]
    process = derive_process(ev, jobs, [], {})
    assert [(b.target, b.document_path, b.new_section) for b in process.branches] == [
        (*DOC, False), (*other, True),
    ]
    assert [(s.step, s.name) for s in process.branches[0].steps] == list(enumerate(NAMES[4:], start=5))


def prepared(process) -> list[tuple]:
    return [(s.name, s.status, s.waiting_for, s.reason) for s in process.branches[0].steps[:4]]


@pytest.mark.parametrize(("state", "attempts", "waiting_for"), [
    (JobState.WAITING, 0, "job_queued"),
    (JobState.TAKEN, 1, "job_running"),
])
def test_a_job_without_a_step_waits_at_step_5(state, attempts, waiting_for) -> None:
    ev, jobs = resolved()
    process = derive_process(ev, jobs + [job(JobType.PREPARE_PROPOSAL, state, attempts)], [], {})
    assert prepared(process) == [("load", "waiting", waiting_for, None), ("generate", "not_yet", None, None),
                                 ("check", "not_yet", None, None), ("route", "not_yet", None, None)]
    assert statuses(process.branches[0].steps[4:]) == [("review", "not_yet"), ("apply", "not_yet")]
    assert process.active is True


def test_only_the_step_of_the_running_job_waits_and_the_steps_before_it_are_done() -> None:
    ev, jobs = resolved()
    process = derive_process(ev, jobs + [job(JobType.PREPARE_PROPOSAL, JobState.TAKEN, 1, step="generate")], [], {})
    assert prepared(process) == [("load", "done", None, None), ("generate", "waiting", "job_running", None),
                                 ("check", "not_yet", None, None), ("route", "not_yet", None, None)]
    assert process.active is True


def test_a_retried_job_waits_at_the_step_where_it_stopped_with_the_error() -> None:
    ev, jobs = resolved()
    retried = job(JobType.PREPARE_PROPOSAL, JobState.WAITING, 2, "model unavailable", step="check")
    process = derive_process(ev, jobs + [retried], [], {})
    assert prepared(process) == [("load", "done", None, None), ("generate", "done", None, None),
                                 ("check", "waiting", "job_retry", "model unavailable"),
                                 ("route", "not_yet", None, None)]


def test_the_running_step_carries_its_note_and_the_attempt_of_the_answer() -> None:
    ev, jobs = resolved()
    running = job(JobType.PREPARE_PROPOSAL, JobState.TAKEN, 1, step="generate", note="answer_rejected",
                  answer_attempt=2, answer_attempts=3)
    step = derive_process(ev, jobs + [running], [], {}).branches[0].steps[1]
    assert (step.name, step.note, step.answer_attempt, step.answer_attempts) == ("generate", "answer_rejected", 2, 3)


def test_a_failed_job_fails_the_step_where_it_stopped() -> None:
    ev, jobs = resolved()
    failed = job(JobType.PREPARE_PROPOSAL, JobState.FAILED, 3, "no handler", step="check")
    process = derive_process(ev, jobs + [failed], [], {})
    assert prepared(process) == [("load", "done", None, None), ("generate", "done", None, None),
                                 ("check", "failed", None, "no handler"), ("route", "not_yet", None, None)]
    assert process.active is False


def test_a_failed_job_without_a_step_fails_steps_5_to_8() -> None:
    ev, jobs = resolved()
    process = derive_process(ev, jobs + [job(JobType.PREPARE_PROPOSAL, JobState.FAILED, 3, "no handler")], [], {})
    assert {(s.status, s.reason) for s in process.branches[0].steps[:4]} == {("failed", "no handler")}


def test_a_document_result_without_an_outcome_still_follows_the_job() -> None:
    ev, jobs = resolved()
    running = job(JobType.PREPARE_PROPOSAL, JobState.TAKEN, 1, step="route")
    process = derive_process(ev, jobs + [running], [result(None)], {})
    assert [s.status for s in process.branches[0].steps[:4]] == ["done", "done", "done", "waiting"]


def test_an_unprocessed_document_fails_the_step_where_its_job_stopped() -> None:
    ev, jobs = resolved()
    jobs.append(job(JobType.PREPARE_PROPOSAL, JobState.DONE, 1, step="check"))
    process = derive_process(ev, jobs, [result(DocumentOutcome.UNPROCESSED, "the answer failed validation")], {})
    assert prepared(process) == [("load", "done", None, None), ("generate", "done", None, None),
                                 ("check", "failed", None, "the answer failed validation"),
                                 ("route", "not_yet", None, None)]


def test_an_unprocessed_document_without_a_step_fails_steps_5_to_8_with_its_reason() -> None:
    ev, jobs = resolved()
    jobs.append(job(JobType.PREPARE_PROPOSAL, JobState.DONE, 1))
    process = derive_process(ev, jobs, [result(DocumentOutcome.UNPROCESSED, "the section is reserved")], {})
    assert {(s.status, s.reason) for s in process.branches[0].steps[:4]} == {("failed", "the section is reserved")}


def test_an_unprocessed_document_of_the_kind_by_hand_is_by_hand() -> None:
    ev, jobs = resolved()
    jobs.append(job(JobType.PREPARE_PROPOSAL, JobState.DONE, 1, step="generate"))
    process = derive_process(ev, jobs, [result(DocumentOutcome.UNPROCESSED, "looks like a secret",
                                               kind=ReasonKind.BY_HAND)], {})
    assert prepared(process) == [("load", "done", None, None), ("generate", "by_hand", None, "looks like a secret"),
                                 ("check", "not_yet", None, None), ("route", "not_yet", None, None)]


def test_a_retried_unprocessed_document_waits_for_the_new_job() -> None:
    ev, jobs = resolved()
    jobs += [job(JobType.PREPARE_PROPOSAL, JobState.DONE, 1, step="check"), job(JobType.PREPARE_PROPOSAL, JobState.WAITING)]
    process = derive_process(ev, jobs, [result(DocumentOutcome.UNPROCESSED, "old")], {})
    assert [(s.status, s.waiting_for) for s in process.branches[0].steps[:4]] == [
        ("waiting", "job_queued"), ("not_yet", None), ("not_yet", None), ("not_yet", None)]
    assert len(process.branches) == 1


def test_a_document_without_an_edit_ends_after_step_6() -> None:
    ev, jobs = resolved()
    jobs.append(job(JobType.PREPARE_PROPOSAL, JobState.DONE, 1))
    process = derive_process(ev, jobs, [result(DocumentOutcome.NO_EDIT_NEEDED, "The section is still correct.")], {})
    branch = process.branches[0]
    assert statuses(branch.steps) == [("load", "done"), ("generate", "done")]
    assert (branch.end, branch.end_reason) == ("no_edit_needed", "The section is still correct.")


def test_a_branch_from_a_document_result_alone() -> None:
    ev, jobs = resolved()
    process = derive_process(ev, jobs, [result(DocumentOutcome.NO_EDIT_NEEDED)], {})
    assert [(b.target, b.document_path) for b in process.branches] == [DOC]


# --- the branches: steps 9-10 from the proposal state ------------------------------------------


def with_proposal(p: Proposal, *others: Proposal):
    ev, jobs = resolved()
    jobs.append(job(JobType.PREPARE_PROPOSAL, JobState.DONE, 1))
    return derive_process(ev, jobs, [result(DocumentOutcome.PROPOSAL, proposal_id=p.id)],
                          {q.id: q for q in (p, *others)})


@pytest.mark.parametrize(("state", "review", "apply", "active"), [
    (ProposalState.READY_FOR_REVIEW, ("waiting", "review"), ("not_yet", None), False),
    (ProposalState.NEEDS_CONTEXT, ("waiting", "answer"), ("not_yet", None), False),
    (ProposalState.DRAFT, ("waiting", "new_version"), ("not_yet", None), True),
    (ProposalState.WAITING_FOR_DEPLOYMENT, ("done", None), ("waiting", "deployment"), False),
    (ProposalState.APPLYING, ("done", None), ("waiting", "write"), True),
])
def test_open_proposals_wait_at_step_9_or_10(state, review, apply, active) -> None:
    process = with_proposal(proposal(state))
    branch = process.branches[0]
    assert [s.status for s in branch.steps[:4]] == ["done"] * 4
    assert (branch.steps[4].status, branch.steps[4].waiting_for) == review
    assert (branch.steps[5].status, branch.steps[5].waiting_for) == apply
    assert (branch.proposal_id, branch.proposal_code) == (PROPOSAL_ID, "ARI-P50")
    assert branch.end is None
    assert process.active is active


def test_the_review_names_the_routed_team() -> None:
    assert with_proposal(proposal(ProposalState.READY_FOR_REVIEW, team="team-b")).branches[0].steps[4].team == "team-b"


def test_a_draft_whose_generation_failed_is_failed_at_step_9() -> None:
    process = with_proposal(proposal(ProposalState.DRAFT, failure="the answer of the model is not valid JSON"))
    step = process.branches[0].steps[4]
    assert (step.status, step.reason) == ("failed", "the answer of the model is not valid JSON")
    assert process.active is False


def test_a_failed_write_is_failed_at_step_10() -> None:
    step = with_proposal(proposal(ProposalState.APPLY_FAILED, failure="push rejected")).branches[0].steps[5]
    assert (step.status, step.reason) == ("failed", "push rejected")


def test_an_accepted_proposal_ends_after_step_10() -> None:
    branch = with_proposal(proposal(ProposalState.ACCEPTED)).branches[0]
    assert [s.status for s in branch.steps] == ["done"] * 6
    assert branch.end == "accepted"


@pytest.mark.parametrize(("state", "last_step"), [
    (ProposalState.REJECTED, "review"),
    (ProposalState.SUPERSEDED, "route"),
    (ProposalState.NOT_NEEDED, "generate"),
])
def test_final_proposals_end_the_branch(state, last_step) -> None:
    branch = with_proposal(proposal(state, failure="Rejected: wrong value.", superseded_by=NEWER_ID)).branches[0]
    assert branch.steps[-1].name == last_step
    assert {s.status for s in branch.steps} == {"done"}
    assert branch.end == state.value
    assert branch.end_reason == "Rejected: wrong value."


def test_an_outdated_proposal_is_by_hand_at_step_10() -> None:
    branch = with_proposal(proposal(ProposalState.OUTDATED, failure="the section was edited")).branches[0]
    assert [s.status for s in branch.steps[:5]] == ["done"] * 5
    assert (branch.steps[5].status, branch.steps[5].reason) == ("by_hand", "the section was edited")
    assert (branch.end, branch.end_reason) == ("outdated", "the section was edited")


def test_a_superseded_proposal_names_the_newer_one_by_its_code() -> None:
    newer = Proposal(id=NEWER_ID, code="ARI-P61", target=DOC[0], document_path=DOC[1],
                     state=ProposalState.READY_FOR_REVIEW.value)
    superseded = proposal(ProposalState.SUPERSEDED, superseded_by=NEWER_ID)
    assert with_proposal(superseded, newer).branches[0].superseded_by == "ARI-P61"


# --- the jobs of every step ---------------------------------------------------------------------


def any_job(type: JobType, **payload) -> Job:
    return Job(id=uuid.uuid7(), type=type.value, state=JobState.DONE.value, attempts=1, last_error=None,
               payload={"change_event_id": str(EVENT_ID)} | {k: str(v) for k, v in payload.items()})


def test_steps_2_and_3_carry_the_jobs_that_processed_the_trigger_and_step_1_none() -> None:
    first = any_job(JobType.PROCESS_TRIGGER, trigger_id=uuid.uuid7())
    second = any_job(JobType.PROCESS_TRIGGER, trigger_id=uuid.uuid7())
    resolve = job(JobType.RESOLVE_CHANGE, JobState.WAITING)
    process = derive_process(event(), [second, resolve, first], [], {})
    receive, extract, mask, _ = process.trunk
    assert receive.job_ids == []
    assert extract.job_ids == [first.id, second.id]
    assert mask.job_ids == [first.id, second.id]


def test_step_4_carries_every_job_that_resolved_the_change_oldest_first() -> None:
    older = job(JobType.RESOLVE_CHANGE, JobState.FAILED, attempts=3, error="model unavailable")
    newer = job(JobType.RESOLVE_CHANGE, JobState.DONE, attempts=1)
    process = derive_process(event(ChangeOutcome.DOCUMENTS_PROCESSED), [newer, older], [], {})
    assert process.trunk[3].job_ids == [older.id, newer.id]


def test_steps_5_to_8_carry_the_jobs_of_their_own_document_only() -> None:
    other_doc = ("customer-docs", "guide/limits.md")
    mine = job(JobType.PREPARE_PROPOSAL, JobState.TAKEN, attempts=1)
    other = job(JobType.PREPARE_PROPOSAL, JobState.TAKEN, attempts=1, doc=other_doc)
    ev, jobs = resolved()
    process = derive_process(ev, jobs + [mine, other], [], {})
    by_doc = {(b.target, b.document_path): b for b in process.branches}
    steps = by_doc[DOC].steps
    assert [s.job_ids for s in steps[:4]] == [[mine.id]] * 4
    assert [s.job_ids for s in steps[4:]] == [[], []]
    assert by_doc[other_doc].steps[0].job_ids == [other.id]


def test_a_document_without_an_edit_carries_its_jobs_on_steps_5_and_6() -> None:
    prepare = job(JobType.PREPARE_PROPOSAL, JobState.DONE, attempts=1)
    ev, jobs = resolved()
    process = derive_process(ev, jobs + [prepare], [result(DocumentOutcome.NO_EDIT_NEEDED, "still correct")], {})
    assert [s.job_ids for s in process.branches[0].steps] == [[prepare.id], [prepare.id]]


def test_step_10_carries_the_writes_of_the_proposal_of_its_branch() -> None:
    prepare = job(JobType.PREPARE_PROPOSAL, JobState.DONE, attempts=1)
    write = any_job(JobType.WRITE_PROPOSAL, proposal_id=PROPOSAL_ID)
    foreign = any_job(JobType.WRITE_PROPOSAL, proposal_id=OTHER_PROPOSAL_ID)
    ev, jobs = resolved()
    process = derive_process(ev, jobs + [prepare, write, foreign],
                             [result(DocumentOutcome.PROPOSAL, proposal_id=PROPOSAL_ID)],
                             {PROPOSAL_ID: proposal(ProposalState.APPLYING)})
    review, apply = process.branches[0].steps[4:]
    assert review.job_ids == []
    assert apply.job_ids == [write.id]
    assert foreign.id in process.other_job_ids


def test_jobs_of_no_step_are_listed_apart_so_that_none_is_hidden() -> None:
    regenerate = any_job(JobType.REGENERATE, proposal_id=PROPOSAL_ID)
    ev, jobs = resolved()
    process = derive_process(ev, jobs + [regenerate], [], {})
    assert process.other_job_ids == [regenerate.id]
    assert all(regenerate.id not in s.job_ids for s in process.trunk)


def test_every_job_is_on_a_step_or_listed_apart() -> None:
    trigger = any_job(JobType.PROCESS_TRIGGER, trigger_id=uuid.uuid7())
    prepare = job(JobType.PREPARE_PROPOSAL, JobState.DONE, attempts=1)
    write = any_job(JobType.WRITE_PROPOSAL, proposal_id=PROPOSAL_ID)
    again = any_job(JobType.PROCESS_AGAIN)
    ev, jobs = resolved()
    everything = jobs + [trigger, prepare, write, again]
    process = derive_process(ev, everything, [result(DocumentOutcome.PROPOSAL, proposal_id=PROPOSAL_ID)],
                             {PROPOSAL_ID: proposal(ProposalState.ACCEPTED)})
    shown = {i for s in process.trunk + [s for b in process.branches for s in b.steps] for i in s.job_ids}
    assert shown | set(process.other_job_ids) == {j.id for j in everything}
    assert process.other_job_ids == [again.id]
