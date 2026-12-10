"""Sections of a Markdown document.

A section runs from a top-level heading to the next one of any level; text before the first heading is
the section `_preamble`. Headings are found by the CommonMark parser markdown-it-py, so a `#` line in a
code block or an HTML block is not a heading. Headings inside block quotes and lists stay part of the text.

A section longer than a limit is split into parts. A part ends only between top-level Markdown
blocks, between the items of a top-level list, or between the body rows of a table, so one block longer
than the limit stays whole. The first part keeps the section; a later part has no heading line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from markdown_it import MarkdownIt

PREAMBLE = "_preamble"
PART_CHARACTERS = 3000

_PARSER = MarkdownIt("commonmark")
_BLOCK_PARSER = MarkdownIt("commonmark").enable("table")
_FRONT_MATTER_OPEN = re.compile(r"---[ \t]*\r?\n?")
_FRONT_MATTER_CLOSE = re.compile(r"(---|\.\.\.)[ \t]*\r?\n?")


@dataclass(frozen=True)
class Section:
    id: str
    heading: str | None  # None for the preamble
    level: int | None  # None for the preamble and for a later part
    text: str  # the source after the heading line(s)
    start_line: int  # first line of the heading (or of the preamble)
    body_line: int  # first line after the heading
    end_line: int  # first line of the next section


def parse_sections(text: str, limit: int | None = PART_CHARACTERS) -> list[Section]:
    lines = _lines(text)
    if not "".join(lines).strip():
        return []
    front_matter = _front_matter_end(lines)
    parsed = ["\n"] * front_matter + [line.replace("\r\n", "\n").replace("\r", " ") for line in lines[front_matter:]]
    headings = _headings("".join(parsed))

    sections: list[Section] = []
    first = headings[0][0] if headings else len(lines)
    if "".join(lines[:first]).strip():
        sections.append(Section(PREAMBLE, None, None, "".join(lines[:first]), 0, 0, first))
    elif headings:
        headings[0] = (0, *headings[0][1:])  # leading blank lines belong to the first section

    seen: dict[str, int] = {}
    for index, (start, body, level, heading) in enumerate(headings):
        end = headings[index + 1][0] if index + 1 < len(headings) else len(lines)
        seen[heading] = seen.get(heading, 0) + 1
        identifier = f"#{heading}" if seen[heading] == 1 else f"#{heading} ({seen[heading]})"
        sections.append(Section(identifier, heading, level, "".join(lines[body:end]), start, body, end))
    if limit is None:
        return sections

    cuts = _cuts("".join(parsed))
    taken = {section.id for section in sections}
    split: list[Section] = []
    for section in sections:
        split.extend(_split(section, lines, cuts, limit, taken))
    return split


def _split(section: Section, lines: list[str], cuts: list[int], limit: int, taken: set[str]) -> list[Section]:
    """The section, or its parts when its source is longer than `limit` characters."""
    start, body, end = section.start_line, section.body_line, section.end_line

    def size(first: int, last: int) -> int:
        return sum(len(line) for line in lines[first:last])

    if size(start, end) <= limit:
        return [section]
    content = next((number for number in range(body, end) if lines[number].strip()), end)
    bounds = [start]
    previous: int | None = None
    for cut in [c for c in cuts if content < c < end] + [end]:
        if size(bounds[-1], cut) > limit and previous is not None and previous > bounds[-1]:
            bounds.append(previous)
        previous = cut
    if len(bounds) == 1:
        return [section]

    bounds.append(end)
    parts = [Section(section.id, section.heading, section.level, "".join(lines[body:bounds[1]]), start, body, bounds[1])]
    for number, (first, last) in enumerate(zip(bounds[1:], bounds[2:]), start=2):
        identifier = f"{section.id} (part {number})"
        candidate, suffix = identifier, 1
        while candidate in taken:
            suffix += 1
            candidate = f"{identifier} ({suffix})"
        taken.add(candidate)
        heading = f"{section.heading} (part {number})" if section.heading is not None else None
        parts.append(Section(candidate, heading, None, "".join(lines[first:last]), first, first, last))
    return parts


def _lines(text: str) -> list[str]:
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def _front_matter_end(lines: list[str]) -> int:
    """The number of lines of front matter at the start, or 0."""
    if not lines or not _FRONT_MATTER_OPEN.fullmatch(lines[0]):
        return 0
    for number, line in enumerate(lines[1:], start=1):
        if _FRONT_MATTER_CLOSE.fullmatch(line):
            return number + 1
    return 0


def _headings(text: str) -> list[tuple[int, int, int, str]]:
    """(first line, first line after the heading, level, heading text) of every top-level heading."""
    tokens = _PARSER.parse(text)
    found = []
    for index, token in enumerate(tokens):
        if token.type == "heading_open" and token.level == 0 and token.map:
            found.append((token.map[0], token.map[1], int(token.tag[1:]), tokens[index + 1].content.strip()))
    return found


def _cuts(text: str) -> list[int]:
    """Lines where a part may start: a top-level block, an item of a top-level list, a body row of a table."""
    found: set[int] = set()
    in_body = first_row = False
    for token in _BLOCK_PARSER.parse(text):
        if token.type == "tbody_open":
            in_body, first_row = True, True
        elif token.type == "tbody_close":
            in_body = False
        if not token.map:
            continue
        if token.level == 0 or (token.type == "list_item_open" and token.level == 1):
            found.add(token.map[0])
        elif token.type == "tr_open" and in_body:
            if not first_row:
                found.add(token.map[0])
            first_row = False
    return sorted(found)
