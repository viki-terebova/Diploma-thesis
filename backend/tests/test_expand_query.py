"""Wordings of the model for the search of step 4.

Requirements checked here:
- one request with the masked key changes only, and the number of wordings asked for each key change;
- at most that number of wordings is kept per key change; repeated wordings are kept once;
- a wording that contains a masked value, or no word at all, is discarded;
- an invalid answer, an unreachable model, or a request that is too large give no wordings and the reason,
  never an exception; an answer that was received is recorded, with its validation error;
- no wordings asked for, or no key change and no file change: no request;
- a file change is sent with its diff and the names of its changed blocks, as f1, f2, ...; its
  wordings are kept like the wordings of a key change; a file change alone is enough for a request.
"""

from __future__ import annotations

import json

from ariadne_doc_assistant.model import ModelAnswer, ModelUnavailable
from ariadne_doc_assistant.storage.models import FileChange, KeyChange
from ariadne_doc_assistant.workflow.expand_query import expand_query

TIMEOUT = KeyChange(file="config/payment.yaml", key_path=["payment", "timeout_seconds"], type="modified",
                    old_value_masked="30", new_value_masked="60", comment_masked="seconds to pay", position=0)
PASSWORD = KeyChange(file="config/payment.yaml", key_path=["database", "password"], type="modified",
                     old_value_masked="***", new_value_masked="***", position=1)
CODE = FileChange(
    file="src/pay/limits.py", position=0,
    diff_masked="--- a/src/pay/limits.py\n+++ b/src/pay/limits.py\n@@ -5 +5 @@\n-    base = 2\n+    base = 5",
    blocks_masked=[{"name": "retry_delay", "before": "def retry_delay(attempt):\n    base = 2",
                    "after": "def retry_delay(attempt):\n    base = 5"}],
    snippets_masked=[{"file": "src/pay/scheduler.py", "line": 3, "text": "WAIT = retry_delay(2)"}],
)


class Model:
    def __init__(self, reply) -> None:
        self.reply = reply
        self.requests: list[list[str]] = []

    def complete(self, parts, response_schema) -> ModelAnswer:
        self.requests.append(list(parts))
        if isinstance(self.reply, Exception):
            raise self.reply
        text = self.reply if isinstance(self.reply, str) else json.dumps(self.reply)
        return ModelAnswer(text=text, model="fake-model")


def keys(*items) -> dict:
    return {"keys": [{"ref": ref, "wordings": list(wordings)} for ref, wordings in items]}


def expand(model, changes=(TIMEOUT, PASSWORD), wordings=2, max_request_tokens=100_000, file_changes=()):
    records = []
    result = expand_query(model, list(changes), wordings=wordings, max_request_tokens=max_request_tokens,
                          record=lambda parts, answer, error: records.append((parts, answer, error)),
                          file_changes=list(file_changes))
    return result, records


def test_only_the_masked_key_changes_are_sent() -> None:
    model = Model(keys())
    expand(model, wordings=4)
    [request] = model.requests
    sent = "\n".join(request)
    assert "payment.timeout_seconds" in sent and "seconds to pay" in sent
    assert "database.password" in sent and "***" in sent
    assert "4" in request[-1]


def test_wordings_are_kept_up_to_the_number_asked_for() -> None:
    model = Model(keys(("k1", ["wait before pay", "time to pay", "unpaid order"]), ("k2", ["wait before pay"])))
    result, records = expand(model, wordings=2)
    assert result.wordings == ["wait before pay", "time to pay"]
    assert result.error is None
    assert [error for _, _, error in records] == [None]


def test_a_wording_with_a_masked_value_or_without_a_word_is_discarded() -> None:
    model = Model(keys(("k1", ["password ***", "...", "time to pay"])))
    result, _ = expand(model, wordings=3)
    assert result.wordings == ["time to pay"]


def test_an_invalid_answer_gives_no_wordings_and_the_reason() -> None:
    for reply in ("not json", {"keys": [{"ref": "k1"}]}):
        result, records = expand(Model(reply))
        assert result.wordings == []
        assert result.error
        [(_, answer, error)] = records
        assert error == result.error
    result, _ = expand(Model("not json"))
    assert "JSON" in result.error


def test_an_unreachable_model_gives_no_wordings_and_the_reason() -> None:
    result, records = expand(Model(ModelUnavailable("the model server cannot be reached")))
    assert (result.wordings, records) == ([], [])
    assert "cannot be reached" in result.error


def test_a_request_that_is_too_large_is_not_sent() -> None:
    model = Model(keys(("k1", ["time to pay"])))
    result, records = expand(model, max_request_tokens=1)
    assert (model.requests, records, result.wordings) == ([], [], [])
    assert "too large" in result.error


def test_no_request_without_wordings_or_without_key_changes() -> None:
    for changes, wordings in (((TIMEOUT,), 0), ((), 2)):
        model = Model(keys(("k1", ["time to pay"])))
        result, _ = expand(model, changes=changes, wordings=wordings)
        assert model.requests == []
        assert (result.wordings, result.error) == ([], None)


def test_a_file_change_is_sent_with_its_diff_and_changed_blocks() -> None:
    model = Model(keys())
    expand(model, changes=(TIMEOUT,), file_changes=(CODE,))
    [request] = model.requests
    sent = "\n".join(request)
    assert "f1" in sent and "src/pay/limits.py" in sent
    assert "base = 2" in sent and "base = 5" in sent
    assert "retry_delay" in sent
    assert "payment.timeout_seconds" in sent


def test_the_wordings_of_a_file_change_are_kept() -> None:
    model = Model(keys(("f1", ["retry delay", "wait between attempts", "backoff"])))
    result, _ = expand(model, changes=(), file_changes=(CODE,), wordings=2)
    assert len(model.requests) == 1
    assert result.wordings == ["retry delay", "wait between attempts"]
