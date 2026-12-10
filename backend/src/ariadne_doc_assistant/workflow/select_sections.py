"""Selection of affected sections by the model, points 4 and 5 of step 4.

The request is built by Ariadne, never by a user: the instructions with the documentation
guidelines, the candidates, and the change. Each candidate text is checked for secrets first.
The change has the key changes and the file changes, both masked.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files

from pydantic import BaseModel, ConfigDict, ValidationError

from ariadne_doc_assistant.keypaths import format_path
from ariadne_doc_assistant.masking import Masker
from ariadne_doc_assistant.model import ModelAdapter, ModelAnswer
from ariadne_doc_assistant.storage.models import FileChange, KeyChange
from ariadne_doc_assistant.workflow.candidates import CandidateSection

CHARACTERS_PER_TOKEN = 3  # a conservative estimate for every provider

SELECTION_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["candidates", "gap"],
    "properties": {
        "candidates": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["ref", "affected", "reason"],
            "properties": {
                "ref": {"type": "string"},
                "affected": {"type": "boolean"},
                "reason": {"type": "string"}}}},
        "gap": {
            "type": "object", "additionalProperties": False,
            "required": ["is_gap", "reason"],
            "properties": {
                "is_gap": {"type": "boolean"},
                "reason": {"type": "string"}}},
    },
}

Record = Callable[[list[str], ModelAnswer, str | None], None]


class AnswerRejected(Exception):
    """No answer passed validation within the retries."""


class RequestTooLarge(Exception):
    """The request would exceed `max_request_tokens`."""


@dataclass(frozen=True)
class Decision:
    affected: bool
    reason: str


@dataclass
class Selection:
    decisions: list[tuple[CandidateSection, Decision]]
    is_gap: bool
    gap_reason: str
    discarded: list[str] = field(default_factory=list)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _CandidateAnswer(_Strict):
    ref: str
    affected: bool
    reason: str


class _Gap(_Strict):
    is_gap: bool
    reason: str


class _Answer(_Strict):
    candidates: list[_CandidateAnswer]
    gap: _Gap


@cache
def _instructions() -> str:
    package = files("ariadne_doc_assistant")
    task = package.joinpath("prompts/select_sections.md").read_text(encoding="utf-8").strip()
    guidelines = package.joinpath("guidelines/documentation_best_practices.md").read_text(encoding="utf-8").strip()
    return f"{task}\n\n---\n\n{guidelines}"


def build_request(
    candidates: list[CandidateSection], changes: list[KeyChange], repository: str, description: str | None,
    named: str | None = None, file_changes: list[FileChange] = (),
) -> list[str]:
    """`named` is the document (`target:path`) a reviewer named as the place of the change."""
    masker = Masker(sensitive=[], harmless=[])
    if named is not None:
        scope = (f"A reviewer named the document {named} as the place where this change belongs. All candidates are "
                 "sections of this document; a gap means a new section in it.\n\n")
    else:
        scope = ""
    if candidates:
        blocks = []
        for number, c in enumerate(candidates, start=1):
            blocks.append(
                f"### c{number}\n"
                f"Document: {c.target}:{c.path}\n"
                f"Section: {c.heading if c.heading is not None else '(text before the first heading)'}\n"
                f"Found by: {', '.join(c.found_by)}\n"
                f"Text:\n<<<\n{masker.mask_text(c.text).strip()}\n>>>"
            )
        context = "# Candidate sections\n\n" + scope + "\n\n".join(blocks)
    else:
        context = "# Candidate sections\n\n" + scope + "No candidate section was found. Answer only whether there is a gap."
    change = (
        f"# The change\n\nRepository: {repository}\n\n"
        f"Description (commit messages):\n<<<\n{(description or '').strip()}\n>>>"
    )
    if changes:
        change += "\n\nKey changes:\n" + "\n".join(key_lines(changes))
    if file_changes:
        change += "\n\nFile changes:\n\n" + "\n\n".join(file_blocks(list(file_changes)))
    return [_instructions(), context, change]


def key_lines(changes: list[KeyChange]) -> list[str]:
    """One line per masked key change, `k1`, `k2`, ... in order."""
    lines = []
    for number, k in enumerate(changes, start=1):
        line = (f"- k{number}: file {k.file}, key {format_path(k.key_path)}, {k.type.replace('_', ' ')}, "
                f"old value {_value(k.old_value_masked)}, new value {_value(k.new_value_masked)}")
        if k.comment_masked:
            line += f", comment: {k.comment_masked}"
        lines.append(line)
    return lines


def file_blocks(file_changes: list[FileChange], context: bool = True) -> list[str]:
    """One block per masked file change, `f1`, `f2`, ... in order, with the diff and the changed blocks; with
    `context`, also the code of the changed blocks and the uses in other watched files."""
    blocks = []
    for number, f in enumerate(file_changes, start=1):
        lines = [f"### f{number}", f"File: {f.file}", f"Diff:\n<<<\n{f.diff_masked.strip()}\n>>>"]
        for block in f.blocks_masked or []:
            if context:
                lines.append(f"Changed block {block.get('name')}, before:\n{_code(block.get('before'))}\n"
                             f"after:\n{_code(block.get('after'))}")
            else:
                lines.append(f"Changed block: {block.get('name')}")
        if context:
            for snippet in f.snippets_masked or []:
                lines.append(f"Use in {snippet.get('file')}, line {snippet.get('line')}:\n{_code(snippet.get('text'))}")
        blocks.append("\n".join(lines))
    return blocks


def _code(text: str | None) -> str:
    return "(none)" if text is None else f"<<<\n{text.rstrip()}\n>>>"


def validation_problems(error: ValidationError) -> str:
    return "; ".join(f"{'.'.join(str(p) for p in e['loc']) or '(top level)'}: {e['msg']}" for e in error.errors())


def select_sections(
    model: ModelAdapter,
    candidates: list[CandidateSection],
    changes: list[KeyChange],
    repository: str,
    description: str | None,
    retries: int,
    max_request_tokens: int,
    record: Record,
    named: str | None = None,
    file_changes: list[FileChange] = (),
) -> Selection:
    parts = build_request(candidates, changes, repository, description, named, file_changes)
    if sum(len(p) for p in parts) / CHARACTERS_PER_TOKEN > max_request_tokens:
        raise RequestTooLarge(f"the request would exceed {max_request_tokens} tokens")
    refs = {f"c{number}": c for number, c in enumerate(candidates, start=1)}
    request = parts
    error = "no request was sent"
    for _ in range(retries + 1):
        answer = model.complete(request, SELECTION_SCHEMA)
        try:
            selection = _validate(answer.text, refs)
        except ValueError as problem:
            error = str(problem)
            record(request, answer, error)
            request = parts + [_retry_part(answer.text, error)]
            continue
        record(request, answer, None)
        return selection
    raise AnswerRejected(f"the answer of the model failed validation: {error}")


def _value(value: str | None) -> str:
    return "(none)" if value is None else value


def _retry_part(previous: str, error: str) -> str:
    return (
        "# Your previous answer was rejected\n\n"
        f"Previous answer:\n<<<\n{previous}\n>>>\n\n"
        f"Error: {error}\n\n"
        "Answer again, following the schema and the rules."
    )


def _validate(text: str, refs: dict[str, CandidateSection]) -> Selection:
    try:
        data = json.loads(text)
    except ValueError:
        raise ValueError("the answer is not valid JSON") from None
    try:
        parsed = _Answer.model_validate(data)
    except ValidationError as error:
        raise ValueError(validation_problems(error)) from None
    decided: dict[str, Decision] = {}
    discarded: list[str] = []
    for item in parsed.candidates:
        if item.ref not in refs:
            discarded.append(item.ref)
        elif item.ref in decided:
            raise ValueError(f"more than one decision about {item.ref}")
        else:
            decided[item.ref] = Decision(item.affected, item.reason)
    missing = [ref for ref in refs if ref not in decided]
    if missing:
        raise ValueError(f"no decision about {', '.join(missing)}")
    return Selection(
        decisions=[(refs[ref], decided[ref]) for ref in refs],
        is_gap=parsed.gap.is_gap,
        gap_reason=parsed.gap.reason,
        discarded=discarded,
    )
