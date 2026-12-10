"""The diff extractor: every changed watched file as a file change with its context.

A file change has the unified diff of the file, the changed blocks before and after, the names of the change,
and snippets of the other watched files where these names are used. Nothing depends on the language of the file:
- a small file is one block, the whole file;
- in a large file, the block of a changed line is found from the indentation and the brackets around it;
  a changed line outside any block gets the lines around it;
- the names come from the changed lines and from the lines that open their blocks; a name that occurs in a
  large share of the watched files, such as a keyword, is removed.
The diff is computed from the two versions read through the connector, so any source connector works.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from ariadne_doc_assistant.configuration import SourceConfig
from ariadne_doc_assistant.connectors import SourceConnector
from ariadne_doc_assistant.extractors import Extraction

SMALL_FILE_LINES = 150  # a file with at most this many lines is one block
WINDOW = 5  # lines around a changed line outside any block
MAX_BLOCK_LINES = 120  # a longer block is not used; a smaller one inside it, or a window, is used instead
SNIPPET_LIMIT = 12  # snippets of all file changes of one event
SNIPPET_CONTEXT = 2  # lines around a use of a name
MIN_NAME = 3
COMMON_SHARE = 0.2  # a name in at least this share of the watched files is common ...
COMMON_MIN_FILES = 5  # ... if it is also in at least this many files
NAME_LENGTH = 80
TAB_WIDTH = 4

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_OPENING = ("{", "(", "[")
_CLOSING = (")", "]", "}")


@dataclass
class FileChangeData:
    file: str
    diff: str
    blocks: list[dict[str, Any]] = field(default_factory=list)  # {name, before, after}
    snippets: list[dict[str, Any]] = field(default_factory=list)  # {file, line, text}
    names: list[str] = field(default_factory=list)


class DiffExtractor:
    def __init__(self, window: int = WINDOW, snippet_limit: int = SNIPPET_LIMIT,
                 snippet_context: int = SNIPPET_CONTEXT, max_block_lines: int = MAX_BLOCK_LINES,
                 small_file_lines: int = SMALL_FILE_LINES, common_share: float = COMMON_SHARE,
                 common_min_files: int = COMMON_MIN_FILES) -> None:
        self.window = window
        self.snippet_limit = snippet_limit
        self.snippet_context = snippet_context
        self.max_block_lines = max_block_lines
        self.small_file_lines = small_file_lines
        self.common_share = common_share
        self.common_min_files = common_min_files

    def extract(self, sources: SourceConnector, repository: SourceConfig, before: str, after: str) -> Extraction:
        changes = []
        for file in sources.changed_files(repository, before, after):
            old = sources.read_file(repository, before, file)
            new = sources.read_file(repository, after, file)
            if old == new:
                continue
            changes.append(self._change(file, old, new))
        if changes:
            watched = sources.read_watched_files(repository, after)
            common = self._common_names(watched)
            for change in changes:
                change.names = [name for name in change.names if name not in common]
            if self.snippet_limit > 0:
                self._add_snippets(changes, watched)
        return Extraction(items=changes)

    def _common_names(self, watched: dict[str, str]) -> set[str]:
        counts: Counter[str] = Counter()
        for text in watched.values():
            counts.update(set(_NAME.findall(text)))
        least = max(self.common_min_files, self.common_share * len(watched))
        return {name for name, count in counts.items() if count >= least}

    # --- one file ------------------------------------------------------------------------------

    def _change(self, file: str, old: str | None, new: str | None) -> FileChangeData:
        old_side = _Lines([] if old is None else old.splitlines())
        new_side = _Lines([] if new is None else new.splitlines())
        diff = "\n".join(difflib.unified_diff(
            old_side.lines, new_side.lines,
            fromfile="/dev/null" if old is None else f"a/{file}",
            tofile="/dev/null" if new is None else f"b/{file}",
            lineterm="",
        ))
        opcodes = difflib.SequenceMatcher(None, old_side.lines, new_side.lines, autojunk=False).get_opcodes()
        changed = [op for op in opcodes if op[0] != "equal"]
        chains = {(side, i): side.chain(i) for side, start, end in _changed_ranges(changed, old_side, new_side)
                  for i in range(start, end) if side.indents[i] is not None}
        names = dict.fromkeys(_names(line[1:] for line in diff.splitlines()
                                     if line[:1] in "+-" and not line.startswith(("+++", "---"))))
        for (side, _), chain in chains.items():
            names.update(dict.fromkeys(_names(side.lines[h] for h in chain)))
        if max(len(old_side.lines), len(new_side.lines)) <= self.small_file_lines:
            blocks = [{"name": "whole file",
                       "before": None if old is None else "\n".join(old_side.lines),
                       "after": None if new is None else "\n".join(new_side.lines)}]
        else:
            blocks = self._blocks(old, new, old_side, new_side, opcodes, changed, chains)
        return FileChangeData(file, diff, blocks, names=list(names))

    def _blocks(self, old, new, old_side, new_side, opcodes, changed, chains) -> list[dict[str, Any]]:
        old_to_new: dict[int, int] = {}
        for tag, i1, i2, j1, _ in opcodes:
            if tag == "equal":
                old_to_new.update((i1 + k, j1 + k) for k in range(i2 - i1))
        new_to_old = {n: o for o, n in old_to_new.items()}
        found: dict[tuple[int | None, int | None], None] = {}
        outside = []
        for op in changed:
            loose = False
            unmapped: tuple[list[int], list[int]] = ([], [])
            for index, (side, start, end, mapping) in enumerate(((old_side, op[1], op[2], old_to_new),
                                                                 (new_side, op[3], op[4], new_to_old))):
                for i in range(start, end):
                    if side.indents[i] is None:
                        continue
                    header = self._fitting(side, chains[(side, i)])
                    if header is None:
                        loose = True
                    elif header in mapping:
                        found.setdefault((header, mapping[header]) if index == 0 else (mapping[header], header))
                    elif header not in unmapped[index]:
                        unmapped[index].append(header)
            if len(unmapped[0]) == 1 and len(unmapped[1]) == 1:
                found.setdefault((unmapped[0][0], unmapped[1][0]))
            else:
                found.update(dict.fromkeys((h, None) for h in unmapped[0]))
                found.update(dict.fromkeys((None, h) for h in unmapped[1]))
            if loose:
                outside.append(op)
        spans = list(dict.fromkeys((None if o is None else old_side.block(o), None if n is None else new_side.block(n))
                                   for o, n in found))
        kept = [span for span in spans if not any(other != span and _covers(other, span) for other in spans)]
        kept.sort(key=lambda span: span[1] or span[0])
        blocks = []
        for before, after in kept:
            first = new_side.lines[after[0]] if after is not None else old_side.lines[before[0]]
            blocks.append({"name": first.strip()[:NAME_LENGTH],
                           "before": None if before is None else old_side.text(before),
                           "after": None if after is None else new_side.text(after)})
        return blocks + self._windows(old, new, old_side.lines, new_side.lines, outside)

    def _fitting(self, side: _Lines, chain: list[int]) -> int | None:
        """The header in the chain with the largest block of at most `max_block_lines` lines."""
        best, size = None, 0
        for header in chain:
            start, end = side.block(header)
            if size < end - start <= self.max_block_lines:
                best, size = header, end - start
        return best

    def _windows(self, old, new, old_lines, new_lines, opcodes) -> list[dict[str, Any]]:
        spans: list[list[int]] = []
        for _, i1, i2, j1, j2 in opcodes:
            span = [max(0, i1 - self.window), i2 + self.window, max(0, j1 - self.window), j2 + self.window]
            if spans and span[0] <= spans[-1][1] and span[2] <= spans[-1][3]:
                spans[-1][1], spans[-1][3] = span[1], span[3]
            else:
                spans.append(span)
        blocks = []
        for a, b, c, d in spans:
            after = None if new is None else "\n".join(new_lines[c:d])
            before = None if old is None else "\n".join(old_lines[a:b])
            first, last = (c + 1, min(d, len(new_lines))) if new is not None else (a + 1, min(b, len(old_lines)))
            blocks.append({"name": f"lines {first}-{last}", "before": before, "after": after})
        return blocks

    # --- snippets ------------------------------------------------------------------------------

    def _add_snippets(self, changes: list[FileChangeData], watched: dict[str, str]) -> None:
        lines = {path: text.splitlines() for path, text in watched.items()}
        found = [self._snippets(change, lines) for change in changes]
        taken = 0
        while taken < self.snippet_limit and any(found):
            for change, candidates in zip(changes, found):
                if candidates and taken < self.snippet_limit:
                    change.snippets.append(candidates.pop(0))
                    taken += 1

    def _snippets(self, change: FileChangeData, lines: dict[str, list[str]]) -> list[dict[str, Any]]:
        if not change.names:
            return []
        pattern = re.compile(r"\b(" + "|".join(re.escape(n) for n in change.names) + r")\b")
        uses: dict[str, set[str]] = {}
        hits: list[tuple[str, int, set[str]]] = []
        for path in sorted(lines):
            if path == change.file:
                continue
            for index, line in enumerate(lines[path]):
                matched = set(pattern.findall(line))
                if matched:
                    hits.append((path, index, matched))
                    for name in matched:
                        uses.setdefault(name, set()).add(path)
        snippets: list[dict[str, Any]] = []
        for path, index, matched in hits:
            start = max(0, index - self.snippet_context)
            end = min(len(lines[path]), index + self.snippet_context + 1)
            score = sum(1 / len(uses[name]) for name in matched)
            last = snippets[-1] if snippets else None
            if last is not None and last["file"] == path and start <= last["end"]:
                last["end"], last["score"] = max(last["end"], end), last["score"] + score
            else:
                snippets.append({"file": path, "start": start, "end": end, "score": score})
        snippets.sort(key=lambda s: -s["score"])
        return [{"file": s["file"], "line": s["start"] + 1, "text": "\n".join(lines[s["file"]][s["start"]:s["end"]])}
                for s in snippets]


class _Lines:
    """The lines of one version of a file, with the blocks found from the indentation and the brackets."""

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.indents = [len(line.expandtabs(TAB_WIDTH)) - len(line.expandtabs(TAB_WIDTH).lstrip())
                        if line.strip() else None for line in lines]
        self._blocks: dict[int, tuple[int, int]] = {}

    def opens(self, i: int) -> bool:
        """The next line that is not blank is indented more."""
        for k in range(i + 1, len(self.lines)):
            if self.indents[k] is not None:
                return self.indents[k] > self.indents[i]
        return False

    def chain(self, i: int) -> list[int]:
        """The lines that open the blocks containing line i, from the innermost outwards."""
        headers = [i] if self.opens(i) else []
        level = self.indents[i]
        for j in range(i - 1, -1, -1):
            if level == 0:
                break
            indent = self.indents[j]
            if indent is not None and indent < level:
                if self.opens(j):
                    headers.append(j)
                level = indent
        return headers

    def block(self, header: int) -> tuple[int, int]:
        """The first and the line after the last line of the block that the header opens."""
        if header not in self._blocks:
            indent = self.indents[header]
            last = header
            for k in range(header + 1, len(self.lines)):
                if self.indents[k] is None:
                    continue
                if self.indents[k] > indent:
                    last = k
                    continue
                if self.indents[k] == indent and self.lines[k].lstrip().startswith(_CLOSING):
                    last = k
                break
            start = header
            if self.lines[header].strip() in _OPENING:
                for k in range(header - 1, -1, -1):
                    if self.indents[k] is not None:
                        if self.indents[k] == indent:
                            start = k
                        break
            self._blocks[header] = (start, last + 1)
        return self._blocks[header]

    def text(self, span: tuple[int, int]) -> str:
        return "\n".join(self.lines[span[0]:span[1]])


def _changed_ranges(changed, old_side: _Lines, new_side: _Lines):
    for _, i1, i2, j1, j2 in changed:
        yield old_side, i1, i2
        yield new_side, j1, j2


def _names(lines) -> list[str]:
    names: dict[str, None] = {}
    for line in lines:
        for name in _NAME.findall(line):
            if len(name) >= MIN_NAME:
                names.setdefault(name)
    return list(names)


def _covers(outer: tuple, inner: tuple) -> bool:
    """Every block of the inner pair lies in the block of the outer pair on the same side."""
    return all(i is None or (o is not None and o[0] <= i[0] and i[1] <= o[1]) for o, i in zip(outer, inner))
