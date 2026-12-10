"""Generation of the new text of one document, step 6.

The request is built by Ariadne, never by a user. Every reference in the answer is checked against
what was sent; references are resolved before the result leaves this module.
The change has the key changes (`k1`, ...) and the file changes (`f1`, ...) of every change event.
"""

from __future__ import annotations

import uuid

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ariadne_doc_assistant.catalog import SourceCatalog
from ariadne_doc_assistant.keypaths import format_path
from ariadne_doc_assistant.model import ModelAdapter
from ariadne_doc_assistant.storage.enums import QualityProblem
from ariadne_doc_assistant.storage.models import FileChange, KeyChange
from ariadne_doc_assistant.workflow.load import Material, SectionMaterial
from ariadne_doc_assistant.workflow.select_sections import (
    CHARACTERS_PER_TOKEN,
    AnswerRejected,
    Record,
    RequestTooLarge,
    _retry_part,
    file_blocks,
)

NEW = "new"
PROBLEMS = [p.value for p in QualityProblem]

Report = Callable[[str, str | None, int, int], None]

GENERATION_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["sections", "questions", "hints"],
    "properties": {
        "sections": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["ref", "no_edit_needed", "no_edit_reason", "new_text", "new_heading", "changes", "problems",
                         "markings", "value_sources"],
            "properties": {
                "ref": {"type": "string"},
                "no_edit_needed": {"type": "boolean"},
                "no_edit_reason": {"type": ["string", "null"]},
                "new_text": {"type": ["string", "null"]},
                "new_heading": {"type": ["string", "null"]},
                "changes": {"type": "array", "items": {"type": "string"}},
                "problems": {"type": "array", "items": {"enum": PROBLEMS}},
                "markings": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["kind", "text", "justification"],
                    "properties": {
                        "kind": {"enum": ["observation", "suggestion_to_verify"]},
                        "text": {"type": "string"},
                        "justification": {"type": "string"}}}},
                "value_sources": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["value", "input"],
                    "properties": {
                        "value": {"type": "string"},
                        "input": {"type": "string"}}}}}}},
        "questions": {"type": "array", "items": {"type": "string"}},
        "hints": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["ref", "reason"],
            "properties": {
                "ref": {"type": "string"},
                "reason": {"type": "string"}}}},
    },
}


@dataclass(frozen=True)
class ChangeInput:
    """One change event of the proposal, masked as stored."""

    repository: str
    description: str | None
    key_changes: list[KeyChange]
    file_changes: list[FileChange] = field(default_factory=list)


@dataclass(frozen=True)
class Previous:
    """The last version of the proposal, sent when a new version is asked for."""

    texts: dict[str, str | None]  # section id, or NEW for a gap -> last text; None when no edit was needed
    answers: list[tuple[str, str]]  # question, answer of the reviewer
    edited: frozenset[str] = frozenset()  # sections whose last text is the reviewer's edit
    comment: str | None = None  # of the request *wrong text*


@dataclass(frozen=True)
class SectionAnswer:
    section_id: str  # NEW for the new section of a gap
    no_edit_needed: bool
    no_edit_reason: str | None
    new_text: str | None
    new_heading: str | None
    key_change_ids: list[uuid.UUID]
    problems: list[str]
    markings: list[tuple[str, str, str]]  # kind, text, justification
    value_sources: list[tuple[str, str]]  # value, readable input
    sources_without_value: list[tuple[str, str]] = field(default_factory=list)  # the stated input lacks the value


@dataclass
class Generation:
    sections: list[SectionAnswer]
    questions: list[str]
    hints: list[tuple[str, str]]  # section id from the outline, reason
    discarded: list[str] = field(default_factory=list)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Marking(_Strict):
    kind: Literal["observation", "suggestion_to_verify"]
    text: str
    justification: str


class _ValueSource(_Strict):
    value: str
    input: str


class _Section(_Strict):
    ref: str
    no_edit_needed: bool
    no_edit_reason: str | None
    new_text: str | None
    new_heading: str | None
    changes: list[str]
    problems: list[Annotated[QualityProblem, Field(strict=False)]]
    markings: list[_Marking]
    value_sources: list[_ValueSource]


class _Hint(_Strict):
    ref: str
    reason: str


class _Answer(_Strict):
    sections: list[_Section]
    questions: list[str]
    hints: list[_Hint]


@cache
def _instructions() -> str:
    package = files("ariadne_doc_assistant")
    task = package.joinpath("prompts/generate.md").read_text(encoding="utf-8").strip()
    guidelines = package.joinpath("guidelines/documentation_best_practices.md").read_text(encoding="utf-8").strip()
    return f"{task}\n\n---\n\n{guidelines}"


@dataclass
class _Refs:
    sections: dict[str, str]  # s1 -> section id
    outline: dict[str, str]  # o1 -> section id
    key_changes: dict[str, KeyChange]  # k1 -> key change
    inputs: dict[str, str]  # every reference a value source may name -> readable input
    contents: dict[str, str] = field(default_factory=dict)  # the same references -> the text that was sent
    file_changes: dict[str, FileChange] = field(default_factory=dict)  # f1 -> file change
    headless: set[str] = field(default_factory=set)  # sections without a heading line


def _references(material: Material, changes: list[ChangeInput], catalog: SourceCatalog | None = None,
                previous: Previous | None = None) -> _Refs:
    sections = {f"s{n}": s.section_id for n, s in enumerate(material.included, start=1)}
    outline = {f"o{n}": o.section_id for n, o in enumerate(material.outline, start=1)}
    keys = [k for change in changes for k in change.key_changes]
    key_changes = {f"k{n}": k for n, k in enumerate(keys, start=1)}
    file_changes = {f"f{n}": f for n, f in enumerate(_files(changes), start=1)}
    inputs = {ref: f"key change {k.file} {format_path(k.key_path)}" for ref, k in key_changes.items()}
    inputs |= {ref: f"file change {f.file}" for ref, f in file_changes.items()}
    inputs |= {ref: f"section {section_id}" for ref, section_id in sections.items()}
    inputs |= {"d": "description", "cat": "catalog"}
    contents = {ref: f"{k.file} {format_path(k.key_path)} {k.old_value_masked} {k.new_value_masked} {k.comment_masked or ''}"
                for ref, k in key_changes.items()}
    contents |= {ref: block for ref, block in zip(file_changes, file_blocks(list(file_changes.values())))}
    contents |= {ref: s.text for ref, s in zip(sections, material.included)}
    contents |= {"d": "\n".join(c.description or "" for c in changes), "cat": _catalog_part(catalog, changes)}
    for n, (question, reply) in enumerate(previous.answers if previous is not None else [], start=1):
        inputs[f"a{n}"] = f"answer to the question: {question}"
        contents[f"a{n}"] = reply
    if previous is not None and previous.comment is not None:
        inputs["w"] = "comment of the reviewer on the wrong text"
        contents["w"] = previous.comment
    headless = {ref for ref, s in zip(sections, material.included) if s.level is None}
    return _Refs(sections, outline, key_changes, inputs, contents, file_changes, headless)


def _files(changes: list[ChangeInput]) -> list[FileChange]:
    return [f for change in changes for f in change.file_changes]


def _catalog_part(catalog: SourceCatalog | None, changes: list[ChangeInput]) -> str:
    keys = [k for change in changes for k in change.key_changes]
    lines = []
    for product in catalog.products if catalog is not None else []:
        for functionality in product.functionalities:
            if any(ref.key_path == k.key_path and ref.file in (None, k.file) for ref in functionality.keys for k in keys):
                lines.append(f"- Product: {product.name}; functionality: {functionality.name}")
    if not lines:
        return "# Catalog (cat)\n\nNo product or functionality of the catalog names the changed keys."
    return "# Catalog (cat)\n\n" + "\n".join(lines)


def _document_part(material: Material, target: str, path: str, new_section: bool) -> str:
    outline = "\n".join(f"- o{n}: {o.heading} (level {o.level})" for n, o in enumerate(material.outline, start=1))
    text = f"# Document\n\nDocument: {target}:{path}\n\n## Outline (the other headings)\n\n{outline or '(none)'}"
    if new_section:
        return text + (
            "\n\n## New section\n\nNo section of the document covers the change. Write one new section with the "
            "reference `new`; it will be added at the end of the document at the level of its other top-level "
            "sections."
        )
    blocks = []
    for n, s in enumerate(material.included, start=1):
        blocks.append(
            f"### s{n}\n"
            f"Heading: {_heading(s)}\n"
            f"Found by: {', '.join(s.link_sources)}\n"
            f"Text:\n<<<\n{s.text.rstrip()}\n>>>"
        )
    return text + "\n\n## Sections to update\n\n" + "\n\n".join(blocks)


def _heading(section: SectionMaterial) -> str:
    if section.heading is None:
        return "(text before the first heading; no heading line)"
    if section.level is None:
        return f"{section.heading} (a later part of a long section; no heading line)"
    return section.heading


def _change_part(changes: list[ChangeInput], refs: _Refs) -> str:
    lines = []
    for ref, k in refs.key_changes.items():
        line = (f"- {ref}: file {k.file}, key {format_path(k.key_path)}, {k.type.replace('_', ' ')}, "
                f"old value {_value(k.old_value_masked)}, new value {_value(k.new_value_masked)}")
        if k.comment_masked:
            line += f", comment: {k.comment_masked}"
        lines.append(line)
    descriptions = "\n\n".join(
        f"Change {n} in {c.repository}:\n<<<\n{(c.description or '').strip()}\n>>>" for n, c in enumerate(changes, start=1)
    )
    text = "# The change"
    if lines:
        text += "\n\nKey changes, in the order they happened:\n" + "\n".join(lines)
    if refs.file_changes:
        text += ("\n\nFile changes, in the order they happened:\n\n"
                 + "\n\n".join(file_blocks(list(refs.file_changes.values()))))
    return text + f"\n\nDescription (d), the commit messages of each change:\n\n{descriptions}"


def _previous_part(previous: Previous, refs: _Refs, new_section: bool) -> str:
    sent = {NEW: NEW} if new_section else {section_id: ref for ref, section_id in refs.sections.items()}
    blocks = []
    for section_id, ref in sent.items():
        if section_id not in previous.texts:
            continue
        text = previous.texts[section_id]
        if text is None:
            blocks.append(f"### {ref}\nNo edit was needed.")
        elif section_id in previous.edited:
            blocks.append(f"### {ref}\nText edited by the reviewer:\n<<<\n{text.rstrip()}\n>>>")
        else:
            blocks.append(f"### {ref}\nProposed text:\n<<<\n{text.rstrip()}\n>>>")
    answers = [f"- a{n}: {question}\n  Answer:\n<<<\n{reply.strip()}\n>>>"
               for n, (question, reply) in enumerate(previous.answers, start=1)]
    text = (
        "# The previous version\n\nThe reviewer asked for a new version. What was proposed before:\n\n"
        + ("\n\n".join(blocks) or "(nothing)")
        + "\n\n## Questions and the answers of the reviewer\n\n" + ("\n".join(answers) or "(none)")
    )
    if previous.comment is not None:
        text += f"\n\n## Wrong text: the comment of the reviewer (w)\n\n<<<\n{previous.comment.strip()}\n>>>"
    return text


def build_request(material: Material, target: str, path: str, changes: list[ChangeInput],
                  catalog: SourceCatalog | None, new_section: bool, previous: Previous | None = None) -> list[str]:
    refs = _references(material, changes, previous=previous)
    parts = [
        _instructions(),
        _catalog_part(catalog, changes),
        _document_part(material, target, path, new_section),
        _change_part(changes, refs),
    ]
    if previous is not None:
        parts.append(_previous_part(previous, refs, new_section))
    return parts


def generate(
    model: ModelAdapter,
    material: Material,
    target: str,
    path: str,
    changes: list[ChangeInput],
    catalog: SourceCatalog | None,
    new_section: bool,
    *,
    retries: int,
    max_request_tokens: int,
    record: Record,
    check: Callable[[Generation], str | None] | None = None,
    previous: Previous | None = None,
    report: Report | None = None,
    note: str | None = None,
) -> Generation:
    """`report` is told of steps 6 and 7 of each attempt; the first attempt carries `note`."""
    parts = build_request(material, target, path, changes, catalog, new_section, previous)
    if sum(len(p) for p in parts) / CHARACTERS_PER_TOKEN > max_request_tokens:
        raise RequestTooLarge(f"the request would exceed {max_request_tokens} tokens")
    refs = _references(material, changes, catalog, previous)
    request = parts
    error = "no request was sent"
    attempts = retries + 1
    for attempt in range(1, attempts + 1):
        if report is not None:
            report("generate", note if attempt == 1 else "answer_rejected", attempt, attempts)
        answer = model.complete(request, GENERATION_SCHEMA)
        try:
            generation = _validate(answer.text, refs, new_section)
            if report is not None:
                report("check", None, attempt, attempts)
            blocked = check(generation) if check is not None else None
            if blocked:
                raise ValueError(blocked)
        except ValueError as problem:
            error = str(problem)
            record(request, answer, error)
            request = parts + [_retry_part(answer.text, error)]
            continue
        record(request, answer, None)
        return generation
    raise AnswerRejected(f"the answer of the model failed validation: {error}")


def _value(value: str | None) -> str:
    return "(none)" if value is None else value


def _validate(text: str, refs: _Refs, new_section: bool) -> Generation:
    try:
        data = json.loads(text)
    except ValueError:
        raise ValueError("the answer is not valid JSON") from None
    try:
        parsed = _Answer.model_validate(data)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or '(top level)'}: {e['msg']}" for e in error.errors()
        )
        raise ValueError(problems) from None

    sent = {NEW: NEW} if new_section else refs.sections
    answered: dict[str, SectionAnswer] = {}
    discarded: list[str] = []
    for item in parsed.sections:
        if item.ref not in sent:
            discarded.append(item.ref)
            continue
        if item.ref in answered:
            raise ValueError(f"more than one answer about {item.ref}")
        answered[item.ref] = _section(item, sent[item.ref], refs, new_section)
    missing = [ref for ref in sent if ref not in answered]
    if missing:
        raise ValueError(f"no answer about {', '.join(missing)}")

    questions = [q.strip() for q in parsed.questions]
    if any(not q for q in questions):
        raise ValueError("a question is empty")
    hints = []
    for hint in parsed.hints:
        if hint.ref not in refs.outline:
            raise ValueError(f"hint {hint.ref} is not an entry of the outline")
        hints.append((refs.outline[hint.ref], hint.reason))
    return Generation([answered[ref] for ref in sent], questions, hints, discarded)


def _section(item: _Section, section_id: str, refs: _Refs, new_section: bool) -> SectionAnswer:
    ref = item.ref
    if item.no_edit_needed:
        if not (item.no_edit_reason or "").strip():
            raise ValueError(f"{ref}: no edit needed without a reason")
        if item.new_text is not None:
            raise ValueError(f"{ref}: no edit needed, but a new text is given")
        if item.changes or item.problems:
            raise ValueError(f"{ref}: no edit needed, but changes or problems are given")
    else:
        if not (item.new_text or "").strip():
            raise ValueError(f"{ref}: an edit without a new text")
        if not item.changes:
            raise ValueError(f"{ref}: an edit must name the key changes or file changes that make it necessary (changes)")
        if not item.problems:
            raise ValueError(f"{ref}: an edit must name the quality problems it fixes (problems)")
        if new_section and not (item.new_heading or "").strip():
            raise ValueError(f"{ref}: the new section needs a heading (new_heading)")
    if item.new_heading is not None and ref in refs.headless:
        raise ValueError(f"{ref}: the section has no heading line, so new_heading must be null")
    unknown = [k for k in item.changes if k not in refs.key_changes and k not in refs.file_changes]
    if unknown:
        raise ValueError(f"{ref}: unknown key change or file change {', '.join(unknown)}")
    for marking in item.markings:
        if marking.text not in (item.new_text or ""):
            raise ValueError(f"{ref}: the marked text {marking.text!r} does not occur in the new text")
    for source in item.value_sources:
        if source.input not in refs.inputs:
            raise ValueError(f"{ref}: the value {source.value!r} names an input that was not sent: {source.input}")
    return SectionAnswer(
        section_id=section_id,
        no_edit_needed=item.no_edit_needed,
        no_edit_reason=item.no_edit_reason if item.no_edit_needed else None,
        new_text=item.new_text,
        new_heading=item.new_heading,
        key_change_ids=[refs.key_changes[k].id for k in item.changes if k in refs.key_changes],
        problems=[p.value for p in item.problems],
        markings=[(m.kind, m.text, m.justification) for m in item.markings],
        value_sources=[(s.value, refs.inputs[s.input]) for s in item.value_sources],
        sources_without_value=[(s.value, refs.inputs[s.input]) for s in item.value_sources
                               if s.value not in refs.contents.get(s.input, "")],
    )
