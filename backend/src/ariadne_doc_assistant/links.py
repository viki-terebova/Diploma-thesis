"""Links to the source of truth: the exact commit Ariadne read, from the patterns of the configuration."""

from __future__ import annotations

from urllib.parse import quote


def commit_link(pattern: str | None, commit: str | None) -> str | None:
    if pattern is None or not commit:
        return None
    return pattern.format(commit=commit)


def file_link(pattern: str | None, commit: str | None, path: str) -> str | None:
    if pattern is None or not commit:
        return None
    return pattern.format(commit=commit, path=quote(path, safe="/"))


def compare_link(pattern: str | None, before: str | None, after: str | None) -> str | None:
    if pattern is None or not before or not after:
        return None
    return pattern.format(**{"from": before, "to": after})
