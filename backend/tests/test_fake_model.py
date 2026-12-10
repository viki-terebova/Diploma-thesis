"""The fake model of the demo.

Requirements checked here:
- it serves the OpenAI-compatible `POST /v1/chat/completions` and answers only to the model `demo-fake`;
- it recognizes step 4, its wordings for the search, and step 6 by the schema of the requested
  answer; any other schema is refused;
- wordings: for each key change that is not masked, its key in words;
- the requests are built with the real functions of steps 4 and 6, and its answers pass the real
  validation and, in step 6, the blocking checks of step 7;
- step 4: a candidate is affected when its text contains an old value or the last part of a changed key;
  without an affected candidate it reports a gap;
- step 6: old values are replaced by the new ones, with the key change as the value source and a marking
  *suggestion to verify*; a section without an old value needs no edit; a gap gets one new section;
- masked values are never used;
- every reason and justification starts with "Demo fake model:".
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from ariadne_doc_assistant.devtools import fake_model
from ariadne_doc_assistant.model import SCHEMA_NAME, ModelAnswer
from ariadne_doc_assistant.storage.models import KeyChange
from ariadne_doc_assistant.workflow import generate as step6
from ariadne_doc_assistant.workflow import select_sections as step4
from ariadne_doc_assistant.workflow.candidates import CandidateSection
from ariadne_doc_assistant.workflow.checks import Context, blocking
from ariadne_doc_assistant.workflow.expand_query import expand_query
from ariadne_doc_assistant.workflow.generate import ChangeInput
from ariadne_doc_assistant.workflow.load import Material, OutlineEntry, SectionMaterial

PREFIX = "Demo fake model:"

TIMEOUT = KeyChange(id=11, file="config/payment.yaml", key_path=["payment", "timeout_seconds"], type="modified",
                    old_value_masked="30", new_value_masked="60", comment_masked=None, masked=False, position=0)
CURRENCY = KeyChange(id=12, file="config/payment.yaml", key_path=["payment", "currency"], type="modified",
                     old_value_masked='"EUR"', new_value_masked='"CZK"', comment_masked=None, masked=False, position=1)
SECRET = KeyChange(id=13, file="config/payment.yaml", key_path=["database", "password"], type="modified",
                   old_value_masked="***", new_value_masked="***", comment_masked=None, masked=True, position=2)
KEYS = [TIMEOUT, CURRENCY, SECRET]


def body(parts: list[str], schema: dict, model: str = "demo-fake") -> dict:
    return {
        "model": model,
        "messages": [{"role": "system", "content": parts[0]}, {"role": "user", "content": "\n\n".join(parts[1:])}],
        "response_format": {"type": "json_schema", "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": schema}},
    }


def content(reply: dict) -> str:
    return reply["choices"][0]["message"]["content"]


class ThroughFake:
    """The model adapter of the steps, answered by the fake model as the worker would be."""

    def complete(self, parts: list[str], response_schema: dict) -> ModelAnswer:
        return ModelAnswer(text=content(fake_model.answer(body(parts, response_schema))), model=fake_model.MODEL)


def candidate(n: int, text: str, found_by=("search",)) -> CandidateSection:
    return CandidateSection("customer-docs", f"guide/doc{n}.md", f"#S{n}", f"Section {n}", text, 1.0, list(found_by))


def select(candidates: list[CandidateSection]) -> step4.Selection:
    # No retries: an answer that the real validation refuses fails the test.
    return step4.select_sections(ThroughFake(), candidates, KEYS, "payment-config", "More time to pay",
                                 retries=0, max_request_tokens=100_000, record=lambda *_: None)


TIME_LIMIT = SectionMaterial("#Payment time limit", "Payment time limit", 2,
                             "Unpaid orders are cancelled after 30 seconds.\n", "f1", ["catalog"])
PRICES = SectionMaterial("#Currency", "Currency", 2, "All prices are shown in EUR.\n", "f2", ["search"])
FAILED = SectionMaterial("#Failed payments", "Failed payments", 2, "The customer can try again.\n", "f3", ["search"])
OUTLINE = [OutlineEntry("#Payments", "Payments", 1)]
CHANGES = [ChangeInput("payment-config", "More time to pay", KEYS)]


def generated(material: Material, new_section: bool = False) -> tuple[step6.Generation, Context]:
    parts = step6.build_request(material, "customer-docs", "guide/payments.md", CHANGES, None, new_section)
    context = Context(material=material, changes=CHANGES, changelog=False, inputs="\n\n".join(parts[1:]))
    # No retries: an answer refused by the real validation or by a blocking check fails the test.
    generation = step6.generate(ThroughFake(), material, "customer-docs", "guide/payments.md", CHANGES, None, new_section,
                                retries=0, max_request_tokens=100_000, record=lambda *_: None,
                                check=lambda answer: blocking(answer, context))
    return generation, context


# --- step 4 ----------------------------------------------------------------------------------------


def test_a_candidate_with_an_old_value_or_a_changed_key_is_affected() -> None:
    selection = select([
        candidate(1, "Unpaid orders are cancelled after 30 seconds."),
        candidate(2, "Set timeout_seconds to change the limit."),
        candidate(3, "Orders are shipped within two working days."),
    ])
    assert [d.affected for _, d in selection.decisions] == [True, True, False]
    assert all(d.reason.startswith(PREFIX) for _, d in selection.decisions)
    assert selection.is_gap is False
    assert selection.gap_reason.startswith(PREFIX)


def test_a_quoted_string_value_is_found_without_its_quotes() -> None:
    selection = select([candidate(1, "All prices are shown in EUR.")])
    assert selection.decisions[0][1].affected is True


def test_a_masked_value_never_makes_a_candidate_affected() -> None:
    selection = select([candidate(1, "The default password is *** for now.")])
    assert selection.decisions[0][1].affected is False


def test_without_an_affected_candidate_it_reports_a_gap() -> None:
    selection = select([candidate(1, "Orders are shipped within two working days.")])
    assert selection.is_gap is True
    assert selection.gap_reason.startswith(PREFIX)
    assert select([]).is_gap is True


def test_a_value_inside_another_number_is_not_an_old_value() -> None:
    selection = select([candidate(1, "Returns are accepted for 300 days.")])
    assert selection.decisions[0][1].affected is False


# --- step 6 ----------------------------------------------------------------------------------------


def test_old_values_are_replaced_with_the_key_change_as_their_source() -> None:
    generation, context = generated(Material("h", [TIME_LIMIT, PRICES], OUTLINE, "d"))
    time_limit, prices = generation.sections
    assert time_limit.new_text == "Unpaid orders are cancelled after 60 seconds.\n"
    assert time_limit.key_change_ids == [11]
    assert time_limit.value_sources == [("60", "key change config/payment.yaml payment.timeout_seconds")]
    assert time_limit.markings == [("suggestion_to_verify", "60", time_limit.markings[0][2])]
    assert time_limit.markings[0][2].startswith(PREFIX)
    assert time_limit.problems == ["correctness", "up_to_dateness"]
    assert prices.new_text == "All prices are shown in CZK.\n"
    assert prices.key_change_ids == [12]
    assert blocking(generation, context) is None
    assert (generation.questions, generation.hints) == ([], [])


def test_a_section_without_an_old_value_needs_no_edit() -> None:
    generation, context = generated(Material("h", [FAILED], OUTLINE, "d"))
    [section] = generation.sections
    assert (section.no_edit_needed, section.new_text) == (True, None)
    assert section.no_edit_reason.startswith(PREFIX)
    assert blocking(generation, context) is None


def test_a_gap_gets_one_new_section_with_the_key_and_its_new_value() -> None:
    generation, context = generated(Material("h", [], OUTLINE, "d"), new_section=True)
    [section] = generation.sections
    assert section.section_id == step6.NEW
    assert section.new_heading
    assert "payment.timeout_seconds" in section.new_text and "60" in section.new_text
    assert "***" not in section.new_text and "database.password" not in section.new_text
    assert blocking(generation, context) is None


# --- wordings for the search of step 4 ------------------------------------------------------


def test_it_gives_wordings_for_the_key_changes_without_masked_values() -> None:
    expansion = expand_query(ThroughFake(), KEYS, wordings=3, max_request_tokens=100_000, record=lambda *_: None)
    assert expansion.error is None
    assert expansion.wordings
    assert not any("password" in w or "***" in w for w in expansion.wordings)


# --- the server ------------------------------------------------------------------------------------


@pytest.fixture
def client() -> TestClient:
    return TestClient(fake_model.create_app())


def test_the_server_answers_in_the_openai_format(client) -> None:
    parts = step4.build_request([candidate(1, "After 30 seconds.")], KEYS, "payment-config", None)
    reply = client.post("/v1/chat/completions", json=body(parts, step4.SELECTION_SCHEMA))
    assert reply.status_code == 200
    data = reply.json()
    assert data["model"] == "demo-fake"
    assert json.loads(data["choices"][0]["message"]["content"])["candidates"][0]["affected"] is True
    assert set(data["usage"]) >= {"prompt_tokens", "completion_tokens"}


def test_the_server_answers_only_to_the_model_demo_fake(client) -> None:
    parts = step4.build_request([], KEYS, "payment-config", None)
    reply = client.post("/v1/chat/completions", json=body(parts, step4.SELECTION_SCHEMA, model="qwen/qwen3.8-27b"))
    assert reply.status_code == 400
    assert "demo-fake" in reply.text


def test_the_server_refuses_an_unknown_kind_of_request(client) -> None:
    reply = client.post("/v1/chat/completions", json=body(["system", "user"], {"type": "object", "properties": {}}))
    assert reply.status_code == 400
