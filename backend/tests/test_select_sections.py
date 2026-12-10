"""Selection of affected sections by the model, points 4 and 5 of step 4.

Requirements checked here, with a fake model:
- the request has the parts in this order: instructions with the documentation guidelines (loaded
  from the guidelines file), then the candidates, then the change; a repeated request keeps these parts
  unchanged and adds the previous answer and the error as the last part;
- candidates and key changes get short references (c1, c2, ..., k1, k2, ...); each candidate shows its
  document, heading, the ways it was found, and its text;
- the candidate text is checked for secrets before it is sent;
- masked values stay `***`; the change description is included;
- without candidates the model is asked only about a gap;
- the answer must follow the schema of section 6.5; every sent candidate needs exactly one decision;
  decisions about candidates that were not sent are discarded;
- an invalid answer is retried with the error, at most `retries` times after the first request; every
  attempt is recorded; after the last one the selection is rejected with the last error;
- a request larger than the limit is not sent;
- an unreachable model is not retried here; the job is retried;
- file changes are part of the change as f1, f2, ...: each with its file, diff, changed blocks before
  and after, and the uses in other watched files; a change with file changes only has no key change line.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ariadne_doc_assistant.model import ModelAnswer, ModelUnavailable
from ariadne_doc_assistant.storage.models import FileChange, KeyChange
from ariadne_doc_assistant.workflow.candidates import CandidateSection
from ariadne_doc_assistant.workflow.select_sections import (
    SELECTION_SCHEMA,
    AnswerRejected,
    RequestTooLarge,
    build_request,
    select_sections,
)

GUIDELINES = (Path(__file__).resolve().parents[1] / "src/ariadne_doc_assistant/guidelines/documentation_best_practices.md")


class FakeModel:
    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.requests: list[list[str]] = []

    def complete(self, parts, response_schema) -> ModelAnswer:
        self.requests.append(list(parts))
        assert response_schema == SELECTION_SCHEMA
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return ModelAnswer(text=text, model="fake", settings={}, input_tokens=10, output_tokens=2)


def candidate(n: int, text: str = "Orders are cancelled after timeout_seconds.", found_by=("search",)) -> CandidateSection:
    return CandidateSection("customer-docs", f"guide/doc{n}.md", f"#Section {n}", f"Section {n}", text, 1.0 / n,
                            list(found_by))


CHANGES = [
    KeyChange(file="config/payment.yaml", key_path=["payment", "timeout_seconds"], type="modified",
              old_value_masked="30", new_value_masked="60", comment_masked="Seconds before an unpaid order is cancelled.",
              masked=False, position=0),
    KeyChange(file="config/payment.yaml", key_path=["database", "password"], type="modified",
              old_value_masked="***", new_value_masked="***", comment_masked=None, masked=True, position=1),
]
DESCRIPTION = "Give customers more time to pay"
CODE = FileChange(
    file="src/pay/limits.py", position=0,
    diff_masked="--- a/src/pay/limits.py\n+++ b/src/pay/limits.py\n@@ -5 +5 @@\n-    base = 2\n+    base = 5",
    blocks_masked=[{"name": "retry_delay", "before": "def retry_delay(attempt):\n    base = 2",
                    "after": "def retry_delay(attempt):\n    base = 5"}],
    snippets_masked=[{"file": "src/pay/scheduler.py", "line": 3, "text": "WAIT = retry_delay(2)"}],
)


def answer(*decisions, gap=False, gap_reason="Covered by the candidates.") -> dict:
    return {
        "candidates": [{"ref": ref, "affected": affected, "reason": f"reason for {ref}"} for ref, affected in decisions],
        "gap": {"is_gap": gap, "reason": gap_reason},
    }


def run(model, candidates, retries=2, limit=30000, records=None):
    records = [] if records is None else records
    result = select_sections(model, candidates, CHANGES, "payment-config", DESCRIPTION, retries=retries,
                             max_request_tokens=limit, record=lambda parts, reply, error: records.append((parts, reply, error)))
    return result, records


# --- the request -------------------------------------------------------------------------------


def test_parts_in_the_order_of_d23() -> None:
    parts = build_request([candidate(1), candidate(2, found_by=("catalog", "search"))], CHANGES, "payment-config", DESCRIPTION)
    assert len(parts) == 3
    instructions, context, change = parts
    assert GUIDELINES.read_text(encoding="utf-8").strip() in instructions
    assert "c1" in context and "c2" in context
    assert "customer-docs:guide/doc1.md" in context and "Section 2" in context
    assert "catalog, search" in context
    assert "Orders are cancelled after timeout_seconds." in context
    assert "k1" in change and "k2" in change
    assert "payment.timeout_seconds" in change and "30" in change and "60" in change
    assert "Seconds before an unpaid order is cancelled." in change
    assert "database.password" in change and "***" in change
    assert DESCRIPTION in change
    assert "payment-config" in change
    assert context.index("c1") < context.index("c2")


def test_instructions_describe_the_answer() -> None:
    """Some servers enforce the schema without showing it to the model, so the instructions describe it."""
    instructions = build_request([candidate(1)], CHANGES, "payment-config", DESCRIPTION)[0]
    for field in ('"candidates"', '"ref"', '"affected"', '"reason"', '"gap"', '"is_gap"'):
        assert field in instructions


def test_instructions_are_the_same_for_every_request() -> None:
    a = build_request([candidate(1)], CHANGES, "payment-config", DESCRIPTION)
    b = build_request([candidate(5, text="Other text.")], CHANGES[:1], "other-config", "Other description")
    assert a[0] == b[0]


def test_candidate_text_is_checked_for_secrets() -> None:
    leaked = candidate(1, text='Connect with password: "hunter2-Xq9!vB7#rT4" to the database.')
    parts = build_request([leaked], CHANGES, "payment-config", DESCRIPTION)
    assert "hunter2-Xq9!vB7#rT4" not in "".join(parts)
    assert "***" in parts[1]


def test_without_candidates_only_the_gap_is_asked() -> None:
    parts = build_request([], CHANGES, "payment-config", DESCRIPTION)
    assert "c1" not in parts[1]
    assert "no candidate" in parts[1].lower()


# --- the answer --------------------------------------------------------------------------------


def test_a_valid_answer() -> None:
    model = FakeModel(answer(("c1", True), ("c2", False)))
    selection, records = run(model, [candidate(1), candidate(2)])
    assert [(c.path, d.affected, d.reason) for c, d in selection.decisions] == [
        ("guide/doc1.md", True, "reason for c1"), ("guide/doc2.md", False, "reason for c2"),
    ]
    assert (selection.is_gap, selection.gap_reason) == (False, "Covered by the candidates.")
    assert len(model.requests) == 1
    assert records[0][2] is None and records[0][1].text.startswith("{")


def test_decisions_about_candidates_that_were_not_sent_are_discarded() -> None:
    model = FakeModel(answer(("c1", True), ("c7", True)))
    selection, _ = run(model, [candidate(1)])
    assert [c.path for c, _ in selection.decisions] == ["guide/doc1.md"]
    assert selection.discarded == ["c7"]


def test_a_gap_without_candidates() -> None:
    model = FakeModel(answer(gap=True, gap_reason="A new option users must know about."))
    selection, _ = run(model, [])
    assert selection.decisions == []
    assert (selection.is_gap, selection.gap_reason) == (True, "A new option users must know about.")


@pytest.mark.parametrize(("bad", "error_part"), [
    ("not json", "JSON"),
    (json.dumps({"candidates": []}), "gap"),
    (json.dumps({**answer(("c1", True)), "extra": 1}), "extra"),
    (json.dumps(answer(("c1", "yes"))), "affected"),
    (json.dumps(answer()), "c1"),  # no decision about a sent candidate
    (json.dumps(answer(("c1", True), ("c1", False))), "c1"),  # two decisions
])
def test_an_invalid_answer_is_retried_with_the_error(bad, error_part) -> None:
    model = FakeModel(bad, answer(("c1", True)))
    selection, records = run(model, [candidate(1)])
    assert [d.affected for _, d in selection.decisions] == [True]
    assert len(model.requests) == 2
    first, second = model.requests
    assert second[:3] == first  # the stable parts stay the same, so prompt caching can reuse them
    assert bad in second[3]
    assert error_part in second[3]
    assert records[0][2] is not None and error_part in records[0][2]
    assert records[1][2] is None


def test_after_the_last_retry_the_selection_is_rejected() -> None:
    model = FakeModel("bad 1", "bad 2", "bad 3")
    records = []
    with pytest.raises(AnswerRejected) as error:
        run(model, [candidate(1)], retries=2, records=records)
    assert len(model.requests) == 3
    assert len(records) == 3 and all(r[2] for r in records)
    assert "JSON" in str(error.value)


def test_an_unreachable_model_is_not_retried_here() -> None:
    model = FakeModel(ModelUnavailable("down"))
    with pytest.raises(ModelUnavailable):
        run(model, [candidate(1)])
    assert len(model.requests) == 1


def test_a_request_larger_than_the_limit_is_not_sent() -> None:
    model = FakeModel(answer(("c1", True)))
    with pytest.raises(RequestTooLarge):
        run(model, [candidate(1, text="word " * 5000)], limit=1000)
    assert model.requests == []


# --- file changes -----------------------------------------------------------------------


def test_file_changes_are_part_of_the_change() -> None:
    parts = build_request([candidate(1)], CHANGES, "payment-config", DESCRIPTION, file_changes=[CODE])
    instructions, context, change = parts
    assert "k1" in change and "f1" in change
    assert "src/pay/limits.py" in change
    assert "-    base = 2" in change and "+    base = 5" in change
    assert "retry_delay" in change and "def retry_delay(attempt):" in change
    assert "src/pay/scheduler.py" in change and "3" in change and "WAIT = retry_delay(2)" in change


def test_a_change_with_file_changes_only_has_no_key_change() -> None:
    parts = build_request([candidate(1)], [], "payment-config", DESCRIPTION, file_changes=[CODE])
    change = parts[-1]
    assert "f1" in change
    assert "k1" not in change


def test_a_selection_for_file_changes_only() -> None:
    model = FakeModel(answer(("c1", True)))
    result = select_sections(model, [candidate(1)], [], "payment-config", DESCRIPTION, retries=0,
                             max_request_tokens=30000, record=lambda *_: None, file_changes=[CODE])
    assert [(c.path, d.affected) for c, d in result.decisions] == [("guide/doc1.md", True)]
    assert "f1" in model.requests[0][-1]
