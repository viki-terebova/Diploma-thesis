"""Checks of step 7.

Requirements checked here, without a model:
- blocking (the answer is discarded and step 6 retried):
  1 a secret in the new text or heading; 6 an unclosed code block, a heading inside the new text, a new
  heading of several lines; 8 `***` in the new text or heading; 9 a link or image with a scheme other than
  http, https, mailto (a relative link is allowed);
- warnings shown to the reviewer:
  3 the old value of a modified or removed key still occurs in the new text, unless masked or in a
  changelog; 5 less than half of the words of the old text kept; 7 a link that occurs in no input,
  or an anchor whose heading is not in the document; 9 raw HTML that is not in the old text;
- markings (check 4, lexical support): a number, inline code, or a name with a dot or underscore of
  the new text that occurs in no input and is not marked as a suggestion to verify; a value source whose
  stated input does not contain the value;
- a section answered "no edit needed" is not checked; the document needs no edit when every section is
  answered so or keeps its old text.
"""

from __future__ import annotations

import pytest

from ariadne_doc_assistant.storage.models import KeyChange
from ariadne_doc_assistant.workflow.checks import Context, blocking, needs_no_edit, review
from ariadne_doc_assistant.workflow.generate import NEW, ChangeInput, Generation, SectionAnswer
from ariadne_doc_assistant.workflow.load import Material, OutlineEntry, SectionMaterial

OLD = "Unpaid orders are cancelled after 30 seconds. See [the FAQ](https://example.com/faq).\n"
SECTION = SectionMaterial("#Payment time limit", "Payment time limit", 2, OLD, "f", ["search"])
MATERIAL = Material("h", [SECTION], [OutlineEntry("#Support", "Support", 2)], "d")
CHANGES = [ChangeInput("payment-config", "Give customers more time to pay", [
    KeyChange(id=1, file="config/payment.yaml", key_path=["payment", "timeout_seconds"], type="modified",
              old_value_masked="30", new_value_masked="60", comment_masked=None, masked=False, position=0),
    KeyChange(id=2, file="config/payment.yaml", key_path=["db", "password"], type="modified",
              old_value_masked="***", new_value_masked="***", comment_masked=None, masked=True, position=1),
])]
INPUTS = ("Section text: " + OLD + "\nOutline: Support\nk1: payment.timeout_seconds old value 30, new value 60\n"
          "Description: Give customers more time to pay\nCatalog: Payments\n")


def context(changelog: bool = False, material: Material = MATERIAL) -> Context:
    return Context(material=material, changes=CHANGES, inputs=INPUTS, changelog=changelog)


def answer(text: str | None, *, section_id: str = "#Payment time limit", heading: str | None = None,
           markings=(), no_edit: bool = False, sources_without_value=()) -> Generation:
    section = SectionAnswer(
        section_id=section_id, no_edit_needed=no_edit, no_edit_reason="fine" if no_edit else None, new_text=text,
        new_heading=heading, key_change_ids=[] if no_edit else [1], problems=[] if no_edit else ["correctness"],
        markings=list(markings), value_sources=[], sources_without_value=list(sources_without_value),
    )
    return Generation([section], [], [])


GOOD = "Unpaid orders are cancelled after 60 seconds. See [the FAQ](https://example.com/faq).\n"


def findings(text: str, **kwargs):
    return review(answer(text, **kwargs), context(**{k: v for k, v in kwargs.items() if k == "changelog"}))


# --- blocking -----------------------------------------------------------------------------------------


def test_a_good_answer_passes() -> None:
    assert blocking(answer(GOOD), context()) is None
    result = review(answer(GOOD), context())["#Payment time limit"]
    assert (result.warnings, result.markings) == ([], [])


@pytest.mark.parametrize(("text", "heading", "check"), [
    (GOOD + "aws_access_key_id = AKIAIOSFODNN7EXAMPLE\n", None, "check 1"),
    (GOOD, "Limit AKIAIOSFODNN7EXAMPLE", "check 1"),
    (GOOD + "```yaml\npayment:\n  timeout_seconds: 60\n", None, "check 6"),
    (GOOD + "## Retries\n\nThree attempts.\n", None, "check 6"),
    (GOOD + "Retries\n-------\n", None, "check 6"),
    (GOOD, "Payment\ntime limit", "check 6"),
    (GOOD + "The password is `***`.\n", None, "check 8"),
    (GOOD, "Limit ***", "check 8"),
    (GOOD + "[click](javascript:alert(1))\n", None, "check 9"),
    (GOOD + "![x](data:image/png;base64,AAAA)\n", None, "check 9"),
    (GOOD + "[x](vbscript:msgbox)\n", None, "check 9"),
], ids=["secret", "secret-heading", "open-fence", "atx-heading", "setext-heading", "multiline-heading",
        "mask", "mask-heading", "javascript", "data-image", "vbscript"])
def test_a_blocking_problem_names_its_check(text: str, heading: str | None, check: str) -> None:
    problem = blocking(answer(text, heading=heading), context())
    assert problem is not None and check in problem


@pytest.mark.parametrize("text", [
    GOOD + "```yaml\ntimeout_seconds: 60\n```\n",
    GOOD + "~~~\nx\n~~~\n",
    GOOD + "Write to [support](mailto:support@example.com) or read [more](../faq.md) and [above](#support).\n",
    GOOD + "    # an indented code line, not a heading\n",
])
def test_allowed_constructs_do_not_block(text: str) -> None:
    assert blocking(answer(text), context()) is None


def test_a_section_without_an_edit_is_not_checked() -> None:
    assert blocking(answer(None, no_edit=True), context()) is None
    assert review(answer(None, no_edit=True), context()) == {}


# --- warnings -----------------------------------------------------------------------------------------


def test_check_3_warns_about_an_old_value_left_in_the_text() -> None:
    result = findings("Unpaid orders are cancelled after 60 seconds, not 30 seconds.\n")["#Payment time limit"]
    assert [(c, d) for c, d in result.warnings if c == 3] == [
        (3, "the old value 30 of payment.timeout_seconds still occurs in the new text")]


def test_check_3_does_not_match_a_value_inside_a_longer_number_or_masked_values() -> None:
    result = findings("Unpaid orders are cancelled after 60 seconds, at most 300 per day.\n")["#Payment time limit"]
    assert not any(c == 3 for c, _ in result.warnings)


def test_check_3_is_skipped_for_a_changelog() -> None:
    text = "- payment.timeout_seconds changed from 30 to 60.\n" + OLD
    result = review(answer(text), context(changelog=True))["#Payment time limit"]
    assert not any(c == 3 for c, _ in result.warnings)


def test_check_5_warns_when_most_of_the_old_words_are_gone() -> None:
    rewritten = "Customers get one minute before an unpaid order is dropped. The [FAQ](https://example.com/faq) explains.\n"
    assert any(c == 5 for c, _ in findings(rewritten)["#Payment time limit"].warnings)
    assert not any(c == 5 for c, _ in findings(GOOD)["#Payment time limit"].warnings)


def test_check_5_does_not_apply_to_a_new_section() -> None:
    gap = Material("h", [], [OutlineEntry("#Support", "Support", 2)], "d")
    result = review(answer("Entirely new text about 60 seconds.\n", section_id=NEW, heading="Limit"), context(material=gap))
    assert not any(c == 5 for c, _ in result[NEW].warnings)


def test_check_7_warns_about_a_link_that_occurs_in_no_input() -> None:
    text = GOOD + "Details are on [the status page](https://status.example.com/payments).\n"
    assert any(c == 7 and "https://status.example.com/payments" in d for c, d in findings(text)["#Payment time limit"].warnings)
    bare = GOOD + "Details: https://status.example.com/x\n"
    assert any(c == 7 for c, _ in findings(bare)["#Payment time limit"].warnings)


def test_check_7_warns_about_an_anchor_without_a_heading() -> None:
    assert not any(c == 7 for c, _ in findings(GOOD + "See [support](#support).\n")["#Payment time limit"].warnings)
    result = findings(GOOD + "See [refunds](#refunds).\n")["#Payment time limit"]
    assert any(c == 7 and "#refunds" in d for c, d in result.warnings)


def test_check_9_warns_about_new_raw_html() -> None:
    result = findings(GOOD + '<img src="https://tracker.example/x.png">\n')["#Payment time limit"]
    assert any(c == 9 for c, _ in result.warnings)


# --- markings (check 4) -------------------------------------------------------------------------------


def test_check_4_marks_values_that_occur_in_no_input() -> None:
    text = "Unpaid orders are cancelled after 60 seconds; at most 3 attempts with `retry.max_attempts`.\n"
    marked = [t for t, _ in findings(text)["#Payment time limit"].markings]
    assert marked == ["3", "retry.max_attempts"]
    assert all(why for _, why in findings(text)["#Payment time limit"].markings)


def test_check_4_accepts_values_from_any_input_and_values_the_model_marked() -> None:
    text = "After 60 seconds (`payment.timeout_seconds`); at most 3 attempts.\n"
    marked = [t for t, _ in review(answer(text, markings=[("suggestion_to_verify", "at most 3 attempts", "guess")]),
                                   context())["#Payment time limit"].markings]
    assert marked == []


def test_check_4_marks_a_value_source_that_does_not_contain_the_value() -> None:
    result = review(answer(GOOD, sources_without_value=[("60", "description")]), context())["#Payment time limit"]
    assert ("60", "the stated source (description) does not contain this value") in result.markings


# --- no edit needed -----------------------------------------------------------------------------------


def test_the_document_needs_no_edit_when_every_section_keeps_its_text() -> None:
    assert needs_no_edit(answer(None, no_edit=True), MATERIAL) is True
    assert needs_no_edit(answer("  " + OLD.strip() + "\n\n"), MATERIAL) is True
    assert needs_no_edit(answer(GOOD), MATERIAL) is False
    gap = Material("h", [], [], "d")
    assert needs_no_edit(answer("New text.\n", section_id=NEW, heading="New"), gap) is False
