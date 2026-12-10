"""Checks of step 7, by program, without a model.

Blocking checks (1, 6, 8, 9 for link schemes) reject the answer inside the retries of step 6. The other
checks return warnings (3, 5, 7, 9 for raw HTML) and markings (4) for the reviewer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from markdown_it import MarkdownIt

from ariadne_doc_assistant.keypaths import format_path
from ariadne_doc_assistant.masking import Masker, detectors_in_line
from ariadne_doc_assistant.workflow.generate import NEW, ChangeInput, Generation, SectionAnswer
from ariadne_doc_assistant.workflow.load import Material

MASK = "***"
ALLOWED_SCHEMES = {"http", "https", "mailto"}
KEPT_WORDS_LIMIT = 0.5  # starting value of check 5, tuned on the development set

_PARSER = MarkdownIt("commonmark")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_LINK_TARGETS = (
    re.compile(r"\]\(\s*<?([^\s)>]+)"),  # [text](target) and ![alt](target)
    re.compile(r"<([A-Za-z][A-Za-z0-9+.-]*:[^>\s]*)>"),  # <scheme:...>
    re.compile(r"""(?:href|src)\s*=\s*["']?([^"'\s>]+)""", re.IGNORECASE),  # raw HTML attributes
)
_BARE_URL = re.compile(r"https?://[^\s)<>\]\"']+")
_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):")
_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)*(?!\w)")
_CODE = re.compile(r"`([^`\n]+)`")
_NAME = re.compile(r"(?<![\w./-])[A-Za-z_][A-Za-z0-9_-]*(?:[._][A-Za-z0-9_-]+)+")


@dataclass(frozen=True)
class Context:
    material: Material
    changes: list[ChangeInput]
    inputs: str  # the request parts the model saw, without the instructions
    changelog: bool


@dataclass
class SectionFindings:
    warnings: list[tuple[int, str]] = field(default_factory=list)  # check, detail
    markings: list[tuple[str, str]] = field(default_factory=list)  # marked text, justification


def _edited(generation: Generation) -> list[SectionAnswer]:
    return [s for s in generation.sections if not s.no_edit_needed]


def blocking(generation: Generation, context: Context) -> str | None:
    """The reasons of every blocking check that fails, or None."""
    masker = Masker(sensitive=[], harmless=[])
    problems: list[str] = []
    for section in _edited(generation):
        text, heading = section.new_text or "", section.new_heading or ""
        name = section.section_id
        if masker.mask_text(text) != text or masker.mask_text(heading) != heading:
            problems.append(f"check 1: {name}: the new text contains a value that looks like a secret")
        problems += [f"check 6: {name}: {p}" for p in _format_problems(text, heading)]
        if MASK in text or MASK in heading:
            problems.append(f"check 8: {name}: the mask placeholder {MASK} is used as a value")
        for target in _link_targets(text):
            scheme = _scheme(target)
            if scheme is not None and scheme not in ALLOWED_SCHEMES:
                problems.append(f"check 9: {name}: the link {target} has the disallowed scheme {scheme}")
    return "; ".join(problems) or None


@dataclass(frozen=True)
class UnsafeFinding:
    line: int
    kind: str  # "secret" or "link"
    detail: str  # the detector or the scheme, never the value


def unsafe_findings(text: str) -> list[UnsafeFinding]:
    """Checks 1 and 9 on a text written by a person: detected secrets and disallowed link schemes."""
    found: list[UnsafeFinding] = []
    for number, line in enumerate(text.split("\n"), start=1):
        schemes = dict.fromkeys(_scheme(target) for target in _link_targets(line))
        found += [UnsafeFinding(number, "link", s) for s in schemes if s is not None and s not in ALLOWED_SCHEMES]
        found += [UnsafeFinding(number, "secret", d) for d in detectors_in_line(line)]
    return found


def review(generation: Generation, context: Context) -> dict[str, SectionFindings]:
    """Warnings and markings of every edited section, by section identifier (NEW for a gap)."""
    old_texts = {s.section_id: s.text for s in context.material.sections}
    anchors = {_slug(h) for h in _headings(context.material)}
    result = {}
    for section in _edited(generation):
        text = section.new_text or ""
        old = old_texts.get(section.section_id, "") if section.section_id != NEW else ""
        found = SectionFindings()
        if not context.changelog:
            found.warnings += [(3, d) for d in _old_values(text, context.changes)]
        if old.strip():
            found.warnings += [(5, d) for d in _extent(old, text)]
        found.warnings += [(7, d) for d in _links(text, context.inputs, anchors | ({_slug(section.new_heading)} if section.new_heading else set()))]
        found.warnings += [(9, d) for d in _raw_html(text, old)]
        found.markings += _unsupported(section, context.inputs)
        found.markings += [(value, f"the stated source ({source}) does not contain this value")
                           for value, source in section.sources_without_value]
        result[section.section_id] = found
    return result


def needs_no_edit(generation: Generation, material: Material) -> bool:
    old_texts = {s.section_id: s.text for s in material.sections}
    return all(
        s.no_edit_needed or (s.section_id != NEW and (s.new_text or "").strip() == old_texts.get(s.section_id, "").strip())
        for s in generation.sections
    )


# --- check 6 -------------------------------------------------------------------------------------------


def _format_problems(text: str, heading: str) -> list[str]:
    problems = []
    fence: str | None = None
    for line in text.split("\n"):
        match = _FENCE.match(line)
        if match is None:
            continue
        marker = match.group(1)
        if fence is None:
            fence = marker
        elif marker[0] == fence[0] and len(marker) >= len(fence) and not line.strip()[len(marker):].strip():
            fence = None
    if fence is not None:
        problems.append("a code block is not closed")
    if any(t.type == "heading_open" and t.level == 0 for t in _PARSER.parse(text)):
        problems.append("the new text contains a heading, which would split the section")
    if "\n" in heading.strip():
        problems.append("the new heading has more than one line")
    return problems


# --- links: checks 7 and 9 ------------------------------------------------------------------------------


def _link_targets(text: str) -> list[str]:
    found: list[str] = []
    for pattern in _LINK_TARGETS:
        found += [m.group(1) for m in pattern.finditer(text)]
    found += [m.group(0) for m in _BARE_URL.finditer(text)]
    return list(dict.fromkeys(found))


def _scheme(target: str) -> str | None:
    match = _SCHEME.match(target)
    return match.group(1).lower() if match else None


def _slug(heading: str) -> str:
    kept = re.sub(r"[^\w\s-]", "", heading.strip().lower())
    return re.sub(r"\s+", "-", kept)


def _headings(material: Material) -> list[str]:
    return [o.heading for o in material.outline] + [s.heading for s in material.sections if s.heading]


def _links(text: str, inputs: str, anchors: set[str]) -> list[str]:
    details = []
    for target in _link_targets(text):
        if target.startswith("#"):
            if target[1:].lower() not in anchors:
                details.append(f"the anchor {target} names no heading of the document")
        elif target not in inputs:
            details.append(f"the link {target} occurs in no input")
    return details


def _raw_html(text: str, old: str) -> list[str]:
    details = []
    for token in _PARSER.parse(text):
        pieces = [token] + list(token.children or [])
        for piece in pieces:
            if piece.type in ("html_block", "html_inline") and piece.content.strip() not in old:
                details.append(f"new raw HTML: {piece.content.strip()}")
    return details


# --- checks 3, 4, and 5 ----------------------------------------------------------------------------------


def _occurs(token: str, text: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(token)}(?!\w)", text) is not None


def _old_values(text: str, changes: list[ChangeInput]) -> list[str]:
    details = []
    for change in changes:
        for k in change.key_changes:
            old, new = k.old_value_masked, k.new_value_masked
            if k.type not in ("modified", "removed") or old in (None, MASK) or old == new or k.masked:
                continue
            if _occurs(old, text):
                details.append(f"the old value {old} of {format_path(k.key_path)} still occurs in the new text")
    return details


def _extent(old: str, new: str) -> list[str]:
    old_words, new_words = re.findall(r"\w+", old), re.findall(r"\w+", new)
    if not old_words:
        return []
    kept = sum(b.size for b in SequenceMatcher(None, old_words, new_words, autojunk=False).get_matching_blocks())
    share = kept / len(old_words)
    if share >= KEPT_WORDS_LIMIT:
        return []
    return [f"only {round(share * 100)} % of the words of the old text are kept"]


def _unsupported(section: SectionAnswer, inputs: str) -> list[tuple[str, str]]:
    text = section.new_text or ""
    scanned = text
    for target in _link_targets(text):
        scanned = scanned.replace(target, " ")
    verify = [t for kind, t, _ in section.markings if kind == "suggestion_to_verify"]
    tokens: list[str] = []
    for match in sorted([*_NUMBER.finditer(scanned), *_CODE.finditer(scanned), *_NAME.finditer(scanned)],
                        key=lambda m: m.start()):
        token = match.group(1) if match.re is _CODE else match.group(0)
        if match.re is _NAME and all(len(part) <= 1 for part in re.split(r"[._]", token)):
            continue  # abbreviations such as e.g
        if token not in tokens:
            tokens.append(token)
    marked = []
    for token in tokens:
        if _occurs(token, inputs) or any(token in v for v in verify):
            continue
        marked.append((token, "this value occurs in no input; check that it is correct"))
    return marked
