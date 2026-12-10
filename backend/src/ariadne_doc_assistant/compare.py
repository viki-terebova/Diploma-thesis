"""Step 2: structural comparison of watched files.

Both versions of a file are parsed and compared as trees, key by key:
- maps are compared by key; the order of keys and formatting give no change;
- list items with `name`, `id`, or `key` (valid and unique in both versions) are paired by it, other
  items by position; a list whose only difference is the order gives one change *order changed*;
- an empty map or list is a value;
- the comment of a key is the comment on the lines directly above it (until a blank line) and on the
  same line after its value; a change of only the comment gives *description changed*.

YAML is read with ruamel.yaml, which keeps the positions of keys. JSON is checked strictly by the
standard library first, because a YAML parser also accepts text that is not valid JSON.
Raw values exist only in memory here; they are masked in step 3 before anything is stored.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.scalarbool import ScalarBoolean

from ariadne_doc_assistant.keypaths import IDENTIFIER_FIELDS, Part, format_path
from ariadne_doc_assistant.storage.enums import KeyChangeType


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _Missing()
"""The value of a key that does not exist in a version."""


class ParseError(Exception):
    """A watched file cannot be parsed; the message names the file."""


@dataclass
class KeyChangeData:
    file: str
    key_path: list[Part]
    type: KeyChangeType
    old: Any
    new: Any
    comment: str | None = None


@dataclass
class ParsedFile:
    """A readable version of a watched file.

    `lines` are the text lines needed to read comments (None: the format has no comments).
    `warning` is set when the file was read only leniently, e.g. JSON readable only as YAML.
    """

    file: str
    root: Any
    lines: list[str] | None = field(default=None)
    warning: str | None = None


# --- parsing ---------------------------------------------------------------------------------------

_QUOTED = re.compile(r"\"[^\"]*\"|'[^']*'")


def _describe_yaml_error(error: Exception) -> str:
    """The problem and its place, never the text of the file: it may contain a secret.

    The messages of ruamel.yaml may quote parts of the file, e.g. both values of a duplicate key;
    every quoted part is therefore removed.
    """
    problem = getattr(error, "problem", None) or getattr(error, "context", None) or type(error).__name__
    problem = _QUOTED.sub("…", str(problem))
    mark = getattr(error, "problem_mark", None) or getattr(error, "context_mark", None)
    where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark is not None else ""
    return f"{problem}{where}"


def _load_yaml(file: str, text: str) -> Any:
    yaml = YAML(typ="rt")
    yaml.allow_duplicate_keys = False  # tools differ in which value they keep
    try:
        root = yaml.load(text)
    except Exception as error:  # ruamel raises several error types
        raise ParseError(f"{file}: cannot be parsed as YAML: {_describe_yaml_error(error)}") from None
    return {} if root is None else root


def _check_root(file: str, root: Any) -> Any:
    if not isinstance(root, (Mapping, list)):
        raise ParseError(f"{file}: the top level must be a map or a list")
    return root


def _strict_json(text: str) -> Any:
    def no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        keys = [k for k, _ in pairs]
        duplicates = sorted({k for k in keys if keys.count(k) > 1})
        if duplicates:
            raise ValueError(f"duplicate key {duplicates[0]!r}")
        return dict(pairs)

    return json.loads(text, object_pairs_hook=no_duplicates)


def parse_file(file: str, text: str) -> ParsedFile:
    """Read one version of a watched file, or raise ParseError naming the file and the place."""
    if file.lower().endswith(".json"):
        if not text.strip():
            return ParsedFile(file, {})
        try:
            return ParsedFile(file, _check_root(file, _strict_json(text)))
        except ValueError as strict_error:  # json.JSONDecodeError is a ValueError; its message has no content
            try:
                root = _check_root(file, _load_yaml(file, text))
            except ParseError:
                raise ParseError(f"{file}: cannot be parsed as JSON: {strict_error}") from None
            return ParsedFile(file, root, warning=f"{file}: not valid JSON ({strict_error}); read leniently")
    root = _check_root(file, _load_yaml(file, text))
    return ParsedFile(file, root, text.splitlines())


def _plain(value: Any) -> Any:
    """A parsed scalar as a plain Python value."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, ScalarBoolean):
        return bool(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return str(value)
    if isinstance(value, (_dt.date, _dt.datetime)):
        return value.isoformat()
    inner = getattr(value, "value", None)  # e.g. a tagged scalar
    return _plain(inner) if inner is not None and inner is not value else str(value)


def _is_container(node: Any) -> bool:
    return isinstance(node, (Mapping, list)) and len(node) > 0


def _leaf_value(node: Any) -> Any:
    if isinstance(node, Mapping):
        return {}
    if isinstance(node, list):
        return []
    return _plain(node)


def _same(a: Any, b: Any) -> bool:
    return type(a) is type(b) and a == b


# --- comments -----------------------------------------------------------------------------------


def _position(container: Any, key: Any) -> tuple[int, int] | None:
    lc = getattr(container, "lc", None)
    data = getattr(lc, "data", None) if lc is not None else None
    if not data or key not in data:
        return None
    entry = data[key]
    return entry[0], entry[1]


def _inline_comment(line: str, start: int) -> str | None:
    quote = None
    i = start
    while i < len(line):
        c = line[i]
        if quote:
            if quote == '"' and c == "\\":
                i += 2
                continue
            if c == quote:
                if quote == "'" and i + 1 < len(line) and line[i + 1] == "'":
                    i += 2
                    continue
                quote = None
        elif c in "\"'" and (i == start or line[i - 1] in " \t:[{,-?"):
            quote = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[i + 1 :].strip() or None
        i += 1
    return None


def _comment(doc: ParsedFile, container: Any, key: Any) -> str | None:
    if doc.lines is None:
        return None
    position = _position(container, key)
    if position is None:
        return None
    line_no, col = position
    above: list[str] = []
    j = line_no - 1
    while j >= 0 and doc.lines[j].strip().startswith("#"):
        above.append(doc.lines[j].strip()[1:].strip())
        j -= 1
    parts = [p for p in reversed(above) if p]
    inline = _inline_comment(doc.lines[line_no], col) if line_no < len(doc.lines) else None
    if inline:
        parts.append(inline)
    return "\n".join(parts) or None


# --- comparison -------------------------------------------------------------------------------------------


class _Side:
    """One version of a node: the node, its comment, and the document it belongs to."""

    __slots__ = ("node", "comment", "doc")

    def __init__(self, node: Any, comment: str | None, doc: ParsedFile | None) -> None:
        self.node, self.comment, self.doc = node, comment, doc


def _identifier_field(items: list[Any]) -> str | None:
    """The identifier field valid for every item of a list: present, scalar, and unique."""
    if not items or not all(isinstance(i, Mapping) for i in items):
        return None
    for name in IDENTIFIER_FIELDS:
        values = []
        for item in items:
            if name not in item:
                break
            value = _plain(item[name])
            if isinstance(value, bool) or not isinstance(value, (str, int)):
                break
            values.append(value)
        else:
            if len(set(values)) == len(values):
                return name
    return None


class _Comparison:
    def __init__(self, file: str) -> None:
        self.file = file
        self.out: list[KeyChangeData] = []

    def emit(self, parts: list[Part], type: KeyChangeType, old: Any, new: Any, comment: str | None) -> None:
        self.out.append(KeyChangeData(self.file, list(parts), type, old, new, comment))

    def all_leaves(self, side: _Side, parts: list[Part], added: bool) -> None:
        node = side.node
        if _is_container(node):
            for child_parts, child in self.children(side, parts):
                self.all_leaves(child, child_parts, added)
            return
        if not parts:  # an empty file has no keys
            return
        value = _leaf_value(node)
        if added:
            self.emit(parts, KeyChangeType.ADDED, MISSING, value, side.comment)
        else:
            self.emit(parts, KeyChangeType.REMOVED, value, MISSING, side.comment)

    def children(self, side: _Side, parts: list[Part], id_field: str | None = None) -> list[tuple[list[Part], _Side]]:
        node, doc = side.node, side.doc
        if isinstance(node, Mapping):
            return [(parts + [str(k)], _Side(v, _comment(doc, node, k) if doc else None, doc)) for k, v in node.items()]
        field_name = _identifier_field(node) if id_field is None else id_field
        result = []
        for index, item in enumerate(node):
            part: Part = {field_name: _plain(item[field_name])} if field_name else index
            result.append((parts + [part], _Side(item, _comment(doc, node, index) if doc else None, doc)))
        return result

    def diff(self, old: _Side | None, new: _Side | None, parts: list[Part]) -> None:
        if old is None and new is None:
            return
        if old is None:
            self.all_leaves(new, parts, added=True)
            return
        if new is None:
            self.all_leaves(old, parts, added=False)
            return
        old_c, new_c = _is_container(old.node), _is_container(new.node)
        both_maps = old_c and new_c and isinstance(old.node, Mapping) and isinstance(new.node, Mapping)
        both_lists = old_c and new_c and isinstance(old.node, list) and isinstance(new.node, list)
        if both_maps or both_lists:
            if parts and (old.comment or None) != (new.comment or None):
                self.emit(parts, KeyChangeType.DESCRIPTION_CHANGED, MISSING, MISSING, new.comment)
            if both_maps:
                self.diff_children(self.children(old, parts), self.children(new, parts))
            else:
                self.diff_lists(old, new, parts)
            return
        if old_c or new_c:  # a value became a map or list, or the other way round
            self.all_leaves(old, parts, added=False)
            self.all_leaves(new, parts, added=True)
            return
        old_value, new_value = _leaf_value(old.node), _leaf_value(new.node)
        if not _same(old_value, new_value):
            self.emit(parts, KeyChangeType.MODIFIED, old_value, new_value, new.comment)
        elif (old.comment or None) != (new.comment or None):
            self.emit(parts, KeyChangeType.DESCRIPTION_CHANGED, old_value, new_value, new.comment)

    def diff_children(self, old_children: list, new_children: list) -> None:
        def key(parts: list[Part]) -> Any:
            last = parts[-1]
            return ("id", *next(iter(last.items()))) if isinstance(last, dict) else last

        old_map = {key(p): (p, s) for p, s in old_children}
        new_map = {key(p): (p, s) for p, s in new_children}
        order = [key(p) for p, _ in new_children] + [k for k in (key(p) for p, _ in old_children) if k not in new_map]
        for k in order:
            old_entry, new_entry = old_map.get(k), new_map.get(k)
            parts = (new_entry or old_entry)[0]
            self.diff(old_entry[1] if old_entry else None, new_entry[1] if new_entry else None, parts)

    def diff_lists(self, old: _Side, new: _Side, parts: list[Part]) -> None:
        old_items, new_items = list(old.node), list(new.node)
        old_field, new_field = _identifier_field(old_items), _identifier_field(new_items)
        if old_field and old_field == new_field:
            old_ids = [_plain(i[old_field]) for i in old_items]
            new_ids = [_plain(i[new_field]) for i in new_items]
            common_old = [i for i in old_ids if i in new_ids]
            common_new = [i for i in new_ids if i in old_ids]
            if common_old != common_new:
                self.emit(parts, KeyChangeType.ORDER_CHANGED, old_ids, new_ids, new.comment)
            self.diff_children(self.children(old, parts, old_field), self.children(new, parts, new_field))
            return
        old_plain = [_canonical(i) for i in old_items]
        new_plain = [_canonical(i) for i in new_items]
        if old_plain != new_plain and sorted(old_plain) == sorted(new_plain):
            scalars = all(not isinstance(i, (Mapping, list)) for i in old_items)
            self.emit(
                parts,
                KeyChangeType.ORDER_CHANGED,
                [_plain(i) for i in old_items] if scalars else None,
                [_plain(i) for i in new_items] if scalars else None,
                new.comment,
            )
            return
        self.diff_children(self.children(old, parts, ""), self.children(new, parts, ""))


def _canonical(node: Any) -> str:
    """A text that is equal for equal trees, used to recognize a reorder of a list."""

    def plain(n: Any) -> Any:
        if isinstance(n, Mapping):
            return {str(k): plain(v) for k, v in n.items()}
        if isinstance(n, list):
            return [plain(v) for v in n]
        value = _plain(n)
        return [type(value).__name__, value]

    return json.dumps(plain(node), sort_keys=True, default=str)


def compare_parsed(file: str, old: ParsedFile | None, new: ParsedFile | None) -> list[KeyChangeData]:
    """Key changes of one file between two parsed versions; None means the file does not exist in that version."""
    comparison = _Comparison(file)
    comparison.diff(
        _Side(old.root, None, old) if old else None,
        _Side(new.root, None, new) if new else None,
        [],
    )
    return sorted(comparison.out, key=lambda c: format_path(c.key_path) if c.key_path else "")


def compare_files(file: str, old_text: str | None, new_text: str | None) -> list[KeyChangeData]:
    """Key changes of one file between two versions of its text; raises ParseError for an unreadable version."""
    old = parse_file(file, old_text) if old_text is not None else None
    new = parse_file(file, new_text) if new_text is not None else None
    return compare_parsed(file, old, new)


def compare_versions(old_files: Mapping[str, str], new_files: Mapping[str, str]) -> list[KeyChangeData]:
    """Key changes of all watched files, sorted by file and key path."""
    result: list[KeyChangeData] = []
    for file in sorted(set(old_files) | set(new_files)):
        result.extend(compare_files(file, old_files.get(file), new_files.get(file)))
    return result
