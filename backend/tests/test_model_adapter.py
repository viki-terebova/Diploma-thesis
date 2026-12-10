"""Model adapter for OpenAI-compatible servers.

Requirements checked here, against a small HTTP server in the test (never a real model):
- the request goes to `<base URL>/chat/completions` with the model, the temperature, the output limit,
  and the JSON schema of the answer as strict structured output;
- the ordered parts of the request become the messages: the first part is the system message (the
  instructions, the same for all requests, so that prompt caching can reuse it), the rest the user message;
- the key is sent as a bearer token only when one is configured;
- the answer text and the usage in tokens (with cached input tokens when reported) are returned;
- the adapter does not validate the answer (section 6.3);
- an unreachable server, an HTTP error, or a reply without an answer raises ModelUnavailable,
  and no error message contains the key;
- the timeout of a request comes from `timeout_seconds` of the model.
"""

from __future__ import annotations

import time
from collections.abc import Iterator

import pytest

from ariadne_doc_assistant.configuration import ModelConfig
from ariadne_doc_assistant.model import ModelUnavailable, OpenAICompatibleAdapter
from tests.modelserver import ANSWER, FakeModelServer

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
KEY = "test-key-value-123"


@pytest.fixture
def server() -> Iterator[tuple[FakeModelServer, str]]:
    state = FakeModelServer()
    try:
        yield state, state.url
    finally:
        state.close()


def model(**settings) -> ModelConfig:
    return ModelConfig(name="test-model", temperature=0, max_output_tokens=500, **settings)


def test_request_format(server) -> None:
    state, url = server
    adapter = OpenAICompatibleAdapter(model(), base_url=url, api_key=KEY)
    adapter.complete(["Instructions.", "Context part.", "Key changes part."], SCHEMA)
    request = state.requests[0]
    assert request["path"] == "/v1/chat/completions"
    assert request["headers"]["Authorization"] == f"Bearer {KEY}"
    body = request["body"]
    assert body["model"] == "test-model"
    assert body["temperature"] == 0
    assert body["max_tokens"] == 500
    assert body["messages"] == [
        {"role": "system", "content": "Instructions."},
        {"role": "user", "content": "Context part.\n\nKey changes part."},
    ]
    assert body["response_format"] == {
        "type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": SCHEMA},
    }
    assert "stream" not in body or body["stream"] is False


def test_no_key_no_authorization_header(server) -> None:
    state, url = server
    OpenAICompatibleAdapter(model(), base_url=url, api_key=None).complete(["I.", "U."], SCHEMA)
    assert "Authorization" not in state.requests[0]["headers"]


def test_trailing_slash_of_the_base_url(server) -> None:
    state, url = server
    OpenAICompatibleAdapter(model(), base_url=url + "/", api_key=None).complete(["I.", "U."], SCHEMA)
    assert state.requests[0]["path"] == "/v1/chat/completions"


def test_answer_and_usage(server) -> None:
    _, url = server
    answer = OpenAICompatibleAdapter(model(), base_url=url, api_key=None).complete(["I.", "U."], SCHEMA)
    assert answer.text == '{"ok": true}'
    assert (answer.input_tokens, answer.cached_input_tokens, answer.output_tokens) == (120, 64, 7)
    assert answer.settings == {"temperature": 0, "max_output_tokens": 500}


def test_usage_without_cached_tokens(server) -> None:
    state, url = server
    state.reply = (200, {"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 1}})
    answer = OpenAICompatibleAdapter(model(), base_url=url, api_key=None).complete(["I.", "U."], SCHEMA)
    assert (answer.input_tokens, answer.cached_input_tokens, answer.output_tokens) == (5, None, 1)


def test_the_answer_is_not_validated(server) -> None:
    state, url = server
    state.reply = (200, {"choices": [{"message": {"content": "not json at all"}}]})
    answer = OpenAICompatibleAdapter(model(), base_url=url, api_key=None).complete(["I.", "U."], SCHEMA)
    assert answer.text == "not json at all"
    assert answer.input_tokens is None


@pytest.mark.parametrize("reply", [
    (500, {"error": {"message": "internal"}}),
    (401, {"error": {"message": "invalid key"}}),
    (200, "<html>not json</html>"),
    (200, {"choices": []}),
    (200, {"choices": [{"message": {"content": None}}]}),
])
def test_server_problems_raise_model_unavailable_without_the_key(server, reply) -> None:
    state, url = server
    state.reply = reply
    with pytest.raises(ModelUnavailable) as error:
        OpenAICompatibleAdapter(model(), base_url=url, api_key=KEY).complete(["I.", "U."], SCHEMA)
    assert KEY not in str(error.value)


def test_unreachable_server_raises_model_unavailable() -> None:
    adapter = OpenAICompatibleAdapter(model(), base_url="http://127.0.0.1:9/v1", api_key=KEY)
    with pytest.raises(ModelUnavailable) as error:
        adapter.complete(["I.", "U."], SCHEMA)
    assert KEY not in str(error.value)


def test_from_environment(server) -> None:
    state, url = server
    config = model(api_key_env="ARIADNE_MODEL_API_KEY")
    adapter = OpenAICompatibleAdapter.from_environment(
        config, {"ARIADNE_MODEL_BASE_URL": url, "ARIADNE_MODEL_API_KEY": KEY}
    )
    adapter.complete(["I.", "U."], SCHEMA)
    assert state.requests[0]["headers"]["Authorization"] == f"Bearer {KEY}"


def test_the_timeout_comes_from_the_model_configuration(server) -> None:
    state, url = server

    def slow(body):
        time.sleep(1.0)
        return ANSWER

    state.reply = slow
    adapter = OpenAICompatibleAdapter.from_environment(model(timeout_seconds=0.2), {"ARIADNE_MODEL_BASE_URL": url})
    with pytest.raises(ModelUnavailable, match="Timeout"):  # with the default timeout, the slow answer would arrive
        adapter.complete(["I.", "U."], SCHEMA)
