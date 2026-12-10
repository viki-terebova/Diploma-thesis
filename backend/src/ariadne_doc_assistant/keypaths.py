"""Key paths as lists of parts.

A part is one of:
- a map key: `str`,
- a position in a list: `int` (items without an identifier),
- a list item paired by its identifier: a one-entry `dict`, e.g. `{"name": "DB_HOST"}`.

Text form: parts joined with dots; a map key that is not a plain name is written as `["..."]`, a
position as `[3]`, an identified item as `[name=DB_HOST]`. Patterns add `*` (one part), `**` (any
number of parts, also none), and `[]` (any item of a list).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

Part = str | int | dict[str, Any]

_PLAIN = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-/]*$")
_PLAIN_VALUE = re.compile(r"^[A-Za-z0-9_\-./:]+$")
IDENTIFIER_FIELDS = ("name", "id", "key")


class KeyPathError(ValueError):
    """A key path or pattern in text form is malformed."""


# --- formatting --------------------------------------------------------------------------------


def _format_value(value: Any) -> str:
    if isinstance(value, str):
        return value if _PLAIN_VALUE.match(value) and value not in ("true", "false", "null") else json.dumps(value)
    return json.dumps(value)


def format_path(parts: list[Part]) -> str:
    out: list[str] = []
    for index, part in enumerate(parts):
        if isinstance(part, bool):
            raise KeyPathError(f"invalid part {part!r}")
        if isinstance(part, int):
            out.append(f"[{part}]")
        elif isinstance(part, dict):
            ((field, value),) = part.items()
            out.append(f"[{field}={_format_value(value)}]")
        elif _PLAIN.match(part):
            out.append(part if index == 0 else f".{part}")
        else:
            out.append(f"[{json.dumps(part, ensure_ascii=False)}]")
    return "".join(out)


# --- parsing -------------------------------------------------------------------------------------

WILDCARD = "*"
ANY_PARTS = "**"


@dataclass(frozen=True)
class AnyItem:
    """`[]` in a pattern: any item of a list."""


ANY_ITEM = AnyItem()


def _parse(text: str, pattern: bool) -> list[Any]:
    if not isinstance(text, str) or not text:
        raise KeyPathError("an empty key path")
    parts: list[Any] = []
    i, n = 0, len(text)
    expect_name = True  # at the start or right after a dot
    while i < n:
        c = text[i]
        if c == "[":
            i, part = _parse_bracket(text, i, pattern)
            parts.append(part)
            expect_name = False
        elif c == ".":
            if expect_name or i + 1 >= n:
                raise KeyPathError(f"{text!r}: misplaced '.'")
            i += 1
            if text[i] == "[":
                raise KeyPathError(f"{text!r}: '.' before '['")
            expect_name = True
        else:
            if not expect_name and parts:
                raise KeyPathError(f"{text!r}: missing '.' before {text[i:]!r}")
            j = i
            while j < n and text[j] not in ".[":
                j += 1
            name = text[i:j]
            if name in (WILDCARD, ANY_PARTS):
                if not pattern:
                    raise KeyPathError(f"{text!r}: {name} is allowed only in patterns")
                parts.append(name)
            elif "*" in name:
                raise KeyPathError(f"{text!r}: '*' must be a whole part")
            elif not _PLAIN.match(name):
                raise KeyPathError(f"{text!r}: {name!r} must be written as [\"...\"]")
            else:
                parts.append(name)
            i = j
            expect_name = False
    if expect_name:
        raise KeyPathError(f"{text!r}: ends with '.'")
    return parts


def _parse_bracket(text: str, i: int, pattern: bool) -> tuple[int, Any]:
    n = len(text)
    if i + 1 >= n:
        raise KeyPathError(f"{text!r}: unclosed '['")
    if text[i + 1] == '"':
        decoder = json.JSONDecoder()
        try:
            value, end = decoder.raw_decode(text, i + 1)
        except json.JSONDecodeError:
            raise KeyPathError(f"{text!r}: unclosed quoted key") from None
        if not isinstance(value, str) or end >= n or text[end] != "]":
            raise KeyPathError(f"{text!r}: expected ']' after a quoted key")
        return end + 1, value
    close = text.find("]", i)
    if close < 0:
        raise KeyPathError(f"{text!r}: unclosed '['")
    inner = text[i + 1 : close]
    if inner == "":
        if not pattern:
            raise KeyPathError(f"{text!r}: [] is allowed only in patterns")
        return close + 1, ANY_ITEM
    if inner.isdigit():
        return close + 1, int(inner)
    field, sep, raw = inner.partition("=")
    if not sep or field not in IDENTIFIER_FIELDS:
        raise KeyPathError(f"{text!r}: [{inner}] is neither a position nor name=, id=, key=")
    if raw.startswith('"'):
        # A quoted identifier may contain ']'; decode it from the original text.
        decoder = json.JSONDecoder()
        start = i + 1 + len(field) + 1
        try:
            value, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            raise KeyPathError(f"{text!r}: unclosed quoted identifier") from None
        if end >= n or text[end] != "]":
            raise KeyPathError(f"{text!r}: expected ']' after a quoted identifier")
        return end + 1, {field: value}
    if not raw:
        raise KeyPathError(f"{text!r}: [{field}=] has no value")
    value: Any = int(raw) if raw.isdigit() else raw
    return close + 1, {field: value}


def parse_path(text: str) -> list[Part]:
    return _parse(text, pattern=False)


def parse_pattern(text: str) -> list[Any]:
    return _parse(text, pattern=True)


# --- matching --------------------------------------------------------------------------------------


def _part_matches(pattern_part: Any, part: Part) -> bool:
    if pattern_part == WILDCARD:
        return isinstance(part, str)
    if pattern_part is ANY_ITEM or isinstance(pattern_part, AnyItem):
        return isinstance(part, (int, dict))
    return pattern_part == part and type(pattern_part) is type(part)


def matches(pattern: list[Any], parts: list[Part]) -> bool:
    """Whether a key path matches a pattern."""

    def walk(p: int, k: int) -> bool:
        if p == len(pattern):
            return k == len(parts)
        if pattern[p] == ANY_PARTS:
            return any(walk(p + 1, j) for j in range(k, len(parts) + 1))
        return k < len(parts) and _part_matches(pattern[p], parts[k]) and walk(p + 1, k + 1)

    return walk(0, 0)
