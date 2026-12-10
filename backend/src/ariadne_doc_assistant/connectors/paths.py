"""Matching of watched and excluded file patterns.

Patterns are anchored at the root of the repository. `*` matches within one path segment,
`**` matches any number of segments, including none. `.env` files never match.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache


def is_env_file(name: str) -> bool:
    """`.env` and `.env.<anything>` are never read."""
    return name == ".env" or name.startswith(".env.")


@lru_cache(maxsize=256)
def _compile(pattern: str) -> re.Pattern[str]:
    parts = []
    segments = pattern.strip("/").split("/")
    for index, segment in enumerate(segments):
        last = index == len(segments) - 1
        if segment == "**":
            parts.append(".*" if last else "(?:[^/]+/)*")
            continue
        regex = "".join("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c) for c in segment)
        parts.append(regex if last else regex + "/")
    return re.compile("".join(parts) + r"\Z")


def matches(path: str, patterns: Iterable[str]) -> bool:
    """Whether a repository path matches one of the patterns."""
    return any(_compile(p).match(path) for p in patterns)


def is_watched(path: str, patterns: Iterable[str]) -> bool:
    """Whether a repository path matches one of the watched patterns."""
    if is_env_file(path.rsplit("/", 1)[-1]):
        return False
    return matches(path, patterns)
