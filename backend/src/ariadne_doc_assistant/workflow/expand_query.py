"""Wordings of the model for the search of step 4.

One request per change event with the masked key changes and the masked file changes (the diff and the
names of the changed blocks) only, no documentation and no description. The model answers short wordings that
a documentation may use for each change; they are only searched, never shown as facts. A failure never stops step 4: the search uses
its own search terms alone, and the reason is kept.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from pydantic import BaseModel, ConfigDict, ValidationError

from ariadne_doc_assistant.masking import MASK
from ariadne_doc_assistant.model import ModelAdapter
from ariadne_doc_assistant.storage.models import FileChange, KeyChange
from ariadne_doc_assistant.workflow.select_sections import (
    CHARACTERS_PER_TOKEN,
    Record,
    file_blocks,
    key_lines,
    validation_problems,
)

EXPANSION_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["keys"],
    "properties": {
        "keys": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["ref", "wordings"],
            "properties": {
                "ref": {"type": "string"},
                "wordings": {"type": "array", "items": {"type": "string"}}}}},
    },
}


@dataclass
class Expansion:
    wordings: list[str]
    error: str | None  # why no wordings could be used


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _KeyAnswer(_Strict):
    ref: str
    wordings: list[str]


class _Answer(_Strict):
    keys: list[_KeyAnswer]


@cache
def _instructions() -> str:
    return files("ariadne_doc_assistant").joinpath("prompts/expand_query.md").read_text(encoding="utf-8").strip()


def build_request(changes: list[KeyChange], wordings: int, file_changes: list[FileChange] = ()) -> list[str]:
    text = f"# The changes\n\nWrite at most {wordings} wordings for each key change and each file change."
    if changes:
        text += "\n\n## Key changes\n\n" + "\n".join(key_lines(changes))
    if file_changes:
        text += "\n\n## File changes\n\n" + "\n\n".join(file_blocks(list(file_changes), context=False))
    return [_instructions(), text]


def expand_query(
    model: ModelAdapter,
    changes: list[KeyChange],
    wordings: int,
    max_request_tokens: int,
    record: Record,
    file_changes: list[FileChange] = (),
) -> Expansion:
    file_changes = list(file_changes)
    if wordings <= 0 or not (changes or file_changes):
        return Expansion([], None)
    parts = build_request(changes, wordings, file_changes)
    if sum(len(p) for p in parts) / CHARACTERS_PER_TOKEN > max_request_tokens:
        return Expansion([], f"the request would exceed {max_request_tokens} tokens; it was too large to send")
    try:
        answer = model.complete(parts, EXPANSION_SCHEMA)
    except Exception as error:  # noqa: BLE001 - any failure of the model falls back to the search terms
        return Expansion([], str(error) or type(error).__name__)
    refs = ({f"k{number}" for number in range(1, len(changes) + 1)}
            | {f"f{number}" for number in range(1, len(file_changes) + 1)})
    try:
        found = _validate(answer.text, refs, wordings)
    except ValueError as problem:
        record(parts, answer, str(problem))
        return Expansion([], str(problem))
    record(parts, answer, None)
    return Expansion(found, None)


def _validate(text: str, refs: set[str], wordings: int) -> list[str]:
    try:
        data = json.loads(text)
    except ValueError:
        raise ValueError("the answer is not valid JSON") from None
    try:
        parsed = _Answer.model_validate(data)
    except ValidationError as error:
        raise ValueError(validation_problems(error)) from None
    found: list[str] = []
    for item in parsed.keys:
        if item.ref not in refs:
            continue
        kept = [w.strip() for w in item.wordings if MASK not in w and re.search(r"\w", w)]
        found += kept[:wordings]
    return list(dict.fromkeys(found))
