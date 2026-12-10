"""Generation of the new text of one document, step 6.

Requirements checked here, with a fake model:
- the request has four parts from the most stable to the most variable: the
  instructions with the documentation guidelines (loaded from the guidelines file); the products and
  functionalities of the catalog whose keys changed (`cat`); the outline (`o1`, ...) and the sections
  (`s1`, ...); the change: the key changes of every change event of the proposal in event order (`k1`,
  ...) and the descriptions (`d`); a repeated request keeps them and adds the previous answer and error;
- a new version keeps the four parts and adds a last one with the previous proposed text of every
  sent section and the questions with the answers of the reviewer (`a1`, ...); a value source may name an
  answer only then;
- a section left out in step 5 is never sent; masked values stay `***`;
- for a gap no section is sent and the model is asked for one new section `new`;
- the answer follows the schema of section 6.5 with `changes` and `problems`; every sent section has
  exactly one answer; answers about references that were not sent are discarded;
- `no_edit_needed` has a reason, no text, and no changes or problems; an edit has a text, at least one key
  change that was sent, and at least one quality problem (rule 9 of the guidelines);
- every marked text occurs in the new text; every value source names an input that was sent; every hint
  names an outline entry that was sent; a gap has exactly one section `new` with a heading;
- references in the result are resolved: sections to their identifiers, key changes to their ids, hints
  to section identifiers, value sources to readable inputs;
- a value source whose input does not contain the value is noted for check 4 of step 7;
- an answer that fails a blocking check of step 7 is treated like an invalid answer;
- an invalid answer is retried with the error up to `retries` times; every attempt is recorded; then the
  generation is rejected with the last error; a request over the limit is not sent; an
  unreachable model is not retried here;
- file changes are part of the change after the key changes as `f1`, ...: the file, the diff, the
  changed blocks and the uses; an edit names key changes, file changes or both; only the key changes are
  resolved to key change ids; a value source may name a file change.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from ariadne_doc_assistant.catalog import parse_source_catalog
from ariadne_doc_assistant.model import ModelAnswer, ModelUnavailable
from ariadne_doc_assistant.storage.models import FileChange, KeyChange
from ariadne_doc_assistant.workflow.generate import (
    GENERATION_SCHEMA,
    NEW,
    ChangeInput,
    Previous,
    build_request,
    generate,
)
from ariadne_doc_assistant.workflow.load import Material, OutlineEntry, SectionMaterial
from ariadne_doc_assistant.workflow.select_sections import AnswerRejected, RequestTooLarge

GUIDELINES = Path(__file__).resolve().parents[1] / "src/ariadne_doc_assistant/guidelines/documentation_best_practices.md"

TIME_LIMIT = SectionMaterial("#Payment time limit", "Payment time limit", 2,
                             "Unpaid orders are cancelled after 30 seconds.\n", "f1", ["catalog", "search"])
CURRENCY = SectionMaterial("#Currency", "Currency", 2, "All prices are in EUR.\n", "f2", ["search"])
SECRET = SectionMaterial("#Keys", "Keys", 2, "aws_access_key_id = AKIAIOSFODNN7EXAMPLE\n", "f3", ["search"],
                         "contains a value that looks like a secret; edit by hand")
OUTLINE = [OutlineEntry("#Payments", "Payments", 1), OutlineEntry("#Support", "Support", 2)]
MATERIAL = Material("h1", [TIME_LIMIT, CURRENCY, SECRET], OUTLINE, "doc-fingerprint")
GAP_MATERIAL = Material("h1", [], OUTLINE + [OutlineEntry("#Currency", "Currency", 2)], "doc-fingerprint")

FIRST = ChangeInput("payment-config", "Give customers more time to pay", [
    KeyChange(id=11, file="config/payment.yaml", key_path=["payment", "timeout_seconds"], type="modified",
              old_value_masked="30", new_value_masked="45", comment_masked="Seconds before an unpaid order is cancelled.",
              masked=False, position=0),
])
SECOND = ChangeInput("payment-config", "Even more time", [
    KeyChange(id=21, file="config/payment.yaml", key_path=["payment", "timeout_seconds"], type="modified",
              old_value_masked="45", new_value_masked="60", comment_masked=None, masked=False, position=0),
    KeyChange(id=22, file="config/payment.yaml", key_path=["database", "password"], type="modified",
              old_value_masked="***", new_value_masked="***", comment_masked=None, masked=True, position=1),
])
CATALOG = parse_source_catalog("""
products:
  - name: Payments
    functionalities:
      - name: Payment time limit
        keys: [payment.timeout_seconds]
      - name: Refunds
        keys: [payment.refund_days]
  - name: Shipping
    functionalities:
      - name: Delivery
        keys: [shipping.days]
""")


class FakeModel:
    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.requests: list[list[str]] = []

    def complete(self, parts, response_schema) -> ModelAnswer:
        self.requests.append(list(parts))
        assert response_schema == GENERATION_SCHEMA
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return ModelAnswer(text=text, model="fake", settings={}, input_tokens=10, output_tokens=2)


def edit(ref: str, text: str = "Unpaid orders are cancelled after 60 seconds.\n", **extra) -> dict:
    return {"ref": ref, "no_edit_needed": False, "no_edit_reason": None, "new_text": text, "new_heading": None,
            "changes": ["k2"], "problems": ["correctness", "up_to_dateness"],
            "markings": [{"kind": "suggestion_to_verify", "text": "60 seconds", "justification": "New value of k2."}],
            "value_sources": [{"value": "60", "input": "k2"}], **extra}


def unchanged(ref: str) -> dict:
    return {"ref": ref, "no_edit_needed": True, "no_edit_reason": "Says nothing about the time limit.",
            "new_text": None, "new_heading": None, "changes": [], "problems": [], "markings": [], "value_sources": []}


def answer(*sections, questions=(), hints=()) -> dict:
    return {"sections": list(sections), "questions": list(questions), "hints": list(hints)}


GOOD = answer(edit("s1"), unchanged("s2"), questions=["Does the limit apply to bank transfers?"],
              hints=[{"ref": "o2", "reason": "May mention the time limit."}])


def run(model, material=MATERIAL, changes=(FIRST, SECOND), catalog=CATALOG, new_section=False, retries=2,
        limit=30000, records=None, previous=None):
    records = [] if records is None else records
    result = generate(model, material, "customer-docs", "guide/payments.md", list(changes), catalog, new_section,
                      retries=retries, max_request_tokens=limit, previous=previous,
                      record=lambda parts, ans, error: records.append((parts, ans.text, error)))
    return result, records


# --- the request ------------------------------------------------------------------------------------


def test_the_request_has_four_parts_from_the_most_stable() -> None:
    parts = build_request(MATERIAL, "customer-docs", "guide/payments.md", [FIRST, SECOND], CATALOG, False)
    assert len(parts) == 4
    instructions, catalog, document, change = parts
    assert GUIDELINES.read_text(encoding="utf-8").strip() in instructions
    assert "# Task" in instructions
    assert catalog.startswith("# Catalog (cat)")
    assert document.startswith("# Document")
    assert change.startswith("# The change")


def test_the_catalog_part_names_the_products_and_functionalities_of_the_changed_keys() -> None:
    catalog = build_request(MATERIAL, "customer-docs", "guide/payments.md", [FIRST, SECOND], CATALOG, False)[1]
    assert "Payments" in catalog and "Payment time limit" in catalog
    assert "Refunds" not in catalog and "Shipping" not in catalog
    empty = build_request(MATERIAL, "customer-docs", "guide/payments.md", [FIRST], None, False)[1]
    assert "Payments" not in empty and "Payment time limit" not in empty


def test_the_document_part_has_the_outline_and_the_sections_with_references() -> None:
    document = build_request(MATERIAL, "customer-docs", "guide/payments.md", [FIRST], CATALOG, False)[2]
    assert "customer-docs:guide/payments.md" in document
    for reference, heading in (("o1", "Payments"), ("o2", "Support"), ("s1", "Payment time limit"), ("s2", "Currency")):
        assert reference in document and heading in document
    assert "Unpaid orders are cancelled after 30 seconds." in document
    assert "catalog" in document and "search" in document
    assert "All prices are in EUR." in document


def test_a_section_left_out_in_step_5_is_never_sent() -> None:
    parts = build_request(MATERIAL, "customer-docs", "guide/payments.md", [FIRST], CATALOG, False)
    assert not any("AKIAIOSFODNN7EXAMPLE" in p or "s3" in p or "Keys" in p for p in parts[2:])


def test_the_change_part_has_the_key_changes_of_every_event_in_order_and_the_descriptions() -> None:
    change = build_request(MATERIAL, "customer-docs", "guide/payments.md", [FIRST, SECOND], CATALOG, False)[3]
    k1, k2, k3 = change.index("k1:"), change.index("k2:"), change.index("k3:")
    assert k1 < k2 < k3
    assert "30" in change[k1:k2] and "45" in change[k1:k2]
    assert "Seconds before an unpaid order is cancelled." in change[k1:k2]
    assert "45" in change[k2:k3] and "60" in change[k2:k3]
    assert "database.password" in change[k3:] and "***" in change[k3:]
    assert change.index("Give customers more time to pay") < change.index("Even more time")
    assert "(d)" in change


def test_a_gap_asks_for_one_new_section_and_sends_no_section() -> None:
    document = build_request(GAP_MATERIAL, "customer-docs", "guide/payments.md", [FIRST], CATALOG, True)[2]
    assert "s1" not in document
    assert "`new`" in document
    assert "o3" in document and "Currency" in document


PREVIOUS = Previous(
    texts={"#Payment time limit": "Unpaid orders are cancelled after 45 seconds.\n", "#Currency": None,
           "#Gone": "A section that is no longer sent.\n"},
    answers=[("Does the limit apply to bank transfers?", "Yes, bank transfers too."),
             ("Does it apply to cards?", "I do not know.")],
)


def test_a_new_version_adds_a_last_part_with_the_previous_version_and_the_answers() -> None:
    plain = build_request(MATERIAL, "customer-docs", "guide/payments.md", [FIRST, SECOND], CATALOG, False)
    parts = build_request(MATERIAL, "customer-docs", "guide/payments.md", [FIRST, SECOND], CATALOG, False,
                          previous=PREVIOUS)
    assert len(parts) == 5
    assert parts[:4] == plain
    last = parts[4]
    s1, s2 = last.index("s1"), last.index("s2")
    assert "Unpaid orders are cancelled after 45 seconds." in last[s1:s2]
    assert "A section that is no longer sent." not in last
    a1, a2 = last.index("a1"), last.index("a2")
    assert "Does the limit apply to bank transfers?" in last[a1:a2] and "Yes, bank transfers too." in last[a1:a2]
    assert "Does it apply to cards?" in last[a2:] and "I do not know." in last[a2:]


def test_the_previous_version_of_a_gap_is_its_new_section() -> None:
    previous = Previous(texts={NEW: "Prices are shown in EUR.\n"}, answers=[("Which currency?", "EUR")])
    last = build_request(GAP_MATERIAL, "customer-docs", "guide/payments.md", [FIRST], CATALOG, True,
                         previous=previous)[4]
    assert "Prices are shown in EUR." in last
    assert "s1" not in last


def test_a_value_source_may_name_an_answer_of_the_reviewer() -> None:
    model = FakeModel(answer(edit("s1", value_sources=[{"value": "bank transfers", "input": "a1"},
                                                       {"value": "60", "input": "a2"}]), unchanged("s2")))
    result, _ = run(model, previous=PREVIOUS)
    [(value, source), _] = result.sections[0].value_sources
    assert "Does the limit apply to bank transfers?" in source
    assert result.sections[0].sources_without_value == [("60", result.sections[0].value_sources[1][1])]
    assert len(model.requests[0]) == 5


def test_without_a_previous_version_an_answer_is_not_an_input() -> None:
    model = FakeModel(answer(edit("s1", value_sources=[{"value": "60", "input": "a1"}]), unchanged("s2")), GOOD)
    _, records = run(model)
    assert "a1" in records[0][2]


# --- the answer -------------------------------------------------------------------------------------


def test_a_valid_answer_is_returned_with_resolved_references() -> None:
    model = FakeModel(GOOD)
    result, records = run(model)
    edited, kept = result.sections
    assert (edited.section_id, edited.no_edit_needed, edited.new_text) == (
        "#Payment time limit", False, "Unpaid orders are cancelled after 60 seconds.\n")
    assert edited.key_change_ids == [21]
    assert edited.problems == ["correctness", "up_to_dateness"]
    assert edited.markings == [("suggestion_to_verify", "60 seconds", "New value of k2.")]
    assert edited.value_sources == [("60", "key change config/payment.yaml payment.timeout_seconds")]
    assert (kept.section_id, kept.no_edit_needed, kept.no_edit_reason) == ("#Currency", True, "Says nothing about the time limit.")
    assert result.questions == ["Does the limit apply to bank transfers?"]
    assert result.hints == [("#Support", "May mention the time limit.")]
    assert [error for _, _, error in records] == [None]


def test_value_sources_may_name_every_kind_of_input() -> None:
    sources = [{"value": "60", "input": "k1"}, {"value": "EUR", "input": "s2"}, {"value": "more time", "input": "d"},
               {"value": "Payments", "input": "cat"}]
    result, _ = run(FakeModel(answer(edit("s1", value_sources=sources, changes=["k1"]), unchanged("s2"))))
    assert [i for _, i in result.sections[0].value_sources] == [
        "key change config/payment.yaml payment.timeout_seconds", "section #Currency", "description", "catalog"]


def test_answers_about_references_that_were_not_sent_are_discarded() -> None:
    result, _ = run(FakeModel(answer(edit("s1"), unchanged("s2"), unchanged("s3"), unchanged("s9"))))
    assert [s.section_id for s in result.sections] == ["#Payment time limit", "#Currency"]
    assert result.discarded == ["s3", "s9"]


def test_a_gap_answer_has_one_new_section_with_a_heading() -> None:
    new = edit("new", text="Unpaid orders are cancelled after 60 seconds.\n", new_heading="Payment time limit")
    result, _ = run(FakeModel(answer(new)), material=GAP_MATERIAL, new_section=True)
    [section] = result.sections
    assert (section.section_id, section.new_heading) == ("new", "Payment time limit")


def _broken(change) -> dict:
    data = copy.deepcopy(GOOD)
    change(data)
    return data


INVALID = {
    "not-json": "this is not JSON",
    "missing-field": _broken(lambda d: d["sections"][0].pop("problems")),
    "unknown-problem": _broken(lambda d: d["sections"][0].update(problems=["style"])),
    "missing-section": _broken(lambda d: d["sections"].pop(1)),
    "duplicate-section": _broken(lambda d: d["sections"].append(unchanged("s2"))),
    "no-edit-with-text": _broken(lambda d: d["sections"][1].update(new_text="x")),
    "no-edit-without-reason": _broken(lambda d: d["sections"][1].update(no_edit_reason=None)),
    "no-edit-with-changes": _broken(lambda d: d["sections"][1].update(changes=["k1"])),
    "edit-without-text": _broken(lambda d: d["sections"][0].update(new_text="  ")),
    "edit-without-changes": _broken(lambda d: d["sections"][0].update(changes=[])),
    "edit-without-problems": _broken(lambda d: d["sections"][0].update(problems=[])),
    "unknown-key-change": _broken(lambda d: d["sections"][0].update(changes=["k9"])),
    "marking-not-in-text": _broken(lambda d: d["sections"][0]["markings"][0].update(text="90 seconds")),
    "unknown-input": _broken(lambda d: d["sections"][0]["value_sources"][0].update(input="s7")),
    "unknown-hint": _broken(lambda d: d["hints"][0].update(ref="o9")),
    "hint-to-a-section": _broken(lambda d: d["hints"][0].update(ref="s2")),
    "empty-question": _broken(lambda d: d.update(questions=[" "])),
}


@pytest.mark.parametrize("bad", INVALID.values(), ids=INVALID.keys())
def test_an_invalid_answer_is_retried_with_the_error(bad) -> None:
    model = FakeModel(bad, GOOD)
    result, records = run(model)
    assert result.sections[0].section_id == "#Payment time limit"
    assert len(model.requests) == 2
    assert model.requests[1][:4] == model.requests[0]
    retry = model.requests[1][4]
    assert "Previous answer" in retry and records[0][2] in retry
    assert records[0][2] is not None and records[1][2] is None


@pytest.mark.parametrize(("bad", "material"), [
    (answer(unchanged("s1")), GAP_MATERIAL),
    (answer(edit("new", new_heading=None)), GAP_MATERIAL),
    (answer(edit("new", new_heading="A"), edit("new", new_heading="B")), GAP_MATERIAL),
], ids=["gap-without-new", "gap-without-heading", "gap-twice"])
def test_an_invalid_gap_answer_is_rejected(bad, material) -> None:
    with pytest.raises(AnswerRejected):
        run(FakeModel(bad), material=material, new_section=True, retries=0)


def test_after_the_retries_the_generation_is_rejected_with_the_last_error() -> None:
    model = FakeModel("nope", INVALID["edit-without-changes"], INVALID["unknown-key-change"])
    with pytest.raises(AnswerRejected, match="k9") as error:
        run(model, retries=2)
    assert len(model.requests) == 3


def test_every_attempt_is_recorded() -> None:
    records: list = []
    with pytest.raises(AnswerRejected):
        run(FakeModel("x", "y"), retries=1, records=records)
    assert len(records) == 2 and all(error for _, _, error in records)


def test_a_request_over_the_limit_is_not_sent() -> None:
    model = FakeModel(GOOD)
    with pytest.raises(RequestTooLarge):
        run(model, limit=10)
    assert model.requests == []


def test_an_unreachable_model_is_not_retried_here() -> None:
    model = FakeModel(ModelUnavailable("connection refused"), GOOD)
    with pytest.raises(ModelUnavailable):
        run(model)
    assert len(model.requests) == 1


def test_a_value_source_whose_input_lacks_the_value_is_noted() -> None:
    sources = [{"value": "60", "input": "k2"}, {"value": "60", "input": "d"}, {"value": "EUR", "input": "s2"}]
    result, _ = run(FakeModel(answer(edit("s1", value_sources=sources), unchanged("s2"))))
    assert result.sections[0].sources_without_value == [("60", "description")]


def test_a_blocking_check_rejects_the_answer_and_is_retried_with_its_reason() -> None:
    model = FakeModel(GOOD, GOOD)
    seen = []

    def check(generation):
        seen.append(generation)
        return "check 8: the mask placeholder *** is used as a value" if len(seen) == 1 else None

    records: list = []
    result = generate(model, MATERIAL, "customer-docs", "guide/payments.md", [FIRST, SECOND], CATALOG, False,
                      retries=1, max_request_tokens=30000, record=lambda p, a, e: records.append(e), check=check)
    assert result.sections[0].section_id == "#Payment time limit"
    assert records == ["check 8: the mask placeholder *** is used as a value", None]
    assert "check 8" in model.requests[1][4]


def test_a_blocking_check_that_never_passes_rejects_the_generation() -> None:
    with pytest.raises(AnswerRejected, match="check 1"):
        generate(FakeModel(GOOD, GOOD), MATERIAL, "customer-docs", "guide/payments.md", [FIRST, SECOND], CATALOG, False,
                 retries=1, max_request_tokens=30000, record=lambda p, a, e: None, check=lambda g: "check 1: a secret")


# --- file changes ----------------------------------------------------------------------------

RETRY_CODE = FileChange(
    id=31, file="src/payment/retry.py", position=0,
    diff_masked="--- a/src/payment/retry.py\n+++ b/src/payment/retry.py\n@@ -2 +2 @@\n-    return 2 * attempt\n+    return 5 * attempt",
    blocks_masked=[{"name": "retry_delay", "before": "def retry_delay(attempt):\n    return 2 * attempt",
                    "after": "def retry_delay(attempt):\n    return 5 * attempt"}],
    snippets_masked=[{"file": "src/payment/scheduler.py", "line": 7, "text": "wait(retry_delay(attempt))"}],
)
CODE = ChangeInput("payment-config", "Wait longer before a retry", [], [RETRY_CODE])


def test_the_change_part_has_the_file_changes_after_the_key_changes() -> None:
    change = build_request(MATERIAL, "customer-docs", "guide/payments.md", [FIRST, CODE], CATALOG, False)[3]
    assert change.index("k1:") < change.index("f1")
    assert "src/payment/retry.py" in change[change.index("f1"):]
    assert "-    return 2 * attempt" in change and "+    return 5 * attempt" in change
    assert "retry_delay" in change
    assert "src/payment/scheduler.py" in change and "wait(retry_delay(attempt))" in change
    assert change.index("Give customers more time to pay") < change.index("Wait longer before a retry")


def test_a_change_with_file_changes_only_has_no_key_change() -> None:
    change = build_request(MATERIAL, "customer-docs", "guide/payments.md", [CODE], CATALOG, False)[3]
    assert "f1" in change
    assert "k1" not in change


def test_an_edit_may_name_a_file_change() -> None:
    section = edit("s1", text="A failed payment is tried again after 5 seconds per attempt.\n", changes=["f1"],
                   markings=[], value_sources=[{"value": "5", "input": "f1"}])
    result, _ = run(FakeModel(answer(section, unchanged("s2"))), changes=[CODE])
    [edited, _] = result.sections
    assert edited.key_change_ids == []
    [(value, source)] = edited.value_sources
    assert value == "5" and "src/payment/retry.py" in source
    assert edited.sources_without_value == []


def test_an_edit_may_name_key_changes_and_file_changes() -> None:
    section = edit("s1", changes=["k1", "f1"], value_sources=[{"value": "45", "input": "k1"}])
    result, _ = run(FakeModel(answer(section, unchanged("s2"))), changes=[FIRST, CODE])
    assert result.sections[0].key_change_ids == [11]


def test_an_unknown_file_change_is_rejected() -> None:
    sources = [{"value": "5", "input": "f1"}]
    bad = answer(edit("s1", changes=["f2"], value_sources=sources), unchanged("s2"))
    model = FakeModel(bad, answer(edit("s1", changes=["f1"], value_sources=sources), unchanged("s2")))
    _, records = run(model, changes=[CODE])
    assert "f2" in records[0][2]
    assert records[1][2] is None


# --- sections without a heading line ---------------------------------------------------------

LATER_PART = SectionMaterial("#Payment time limit (part 2)", "Payment time limit (part 2)", None,
                             "Unpaid orders are cancelled after 30 seconds.\n", "f4", ["search"])
PREAMBLE_PART = SectionMaterial("_preamble", None, None, "Unpaid orders are cancelled after 30 seconds.\n", "f5", ["search"])


@pytest.mark.parametrize("section", [LATER_PART, PREAMBLE_PART], ids=["later-part", "preamble"])
def test_a_new_heading_for_a_section_without_a_heading_line_is_rejected(section) -> None:
    material = Material("h1", [section], OUTLINE, "doc-fingerprint")
    with pytest.raises(AnswerRejected):
        run(FakeModel(answer(edit("s1", new_heading="Payment deadline"))), material=material, retries=0)
    result, _ = run(FakeModel(answer(edit("s1"))), material=material, retries=0)
    assert result.sections[0].section_id == section.section_id


def test_a_new_heading_for_a_section_with_a_heading_line_is_accepted() -> None:
    material = Material("h1", [TIME_LIMIT], OUTLINE, "doc-fingerprint")
    result, _ = run(FakeModel(answer(edit("s1", new_heading="Payment deadline"))), material=material, retries=0)
    assert result.sections[0].new_heading == "Payment deadline"
