"""Links to the source of truth.

Requirements checked here:
- a link is built from the pattern of the configuration and the exact commit; without a pattern there is
  no link;
- the path of a file is URL-encoded, keeping `/`, so that a space, `#`, or `?` in a path cannot break the
  link or point it elsewhere;
- a comparison names both commits.
"""

from __future__ import annotations

from ariadne_doc_assistant.links import commit_link, compare_link, file_link

COMMIT = "https://git.example.com/pc/-/commit/{commit}"
FILE = "https://git.example.com/pc/-/blob/{commit}/{path}"
COMPARE = "https://git.example.com/pc/-/compare/{from}...{to}"


def test_a_commit_link_names_the_exact_commit() -> None:
    assert commit_link(COMMIT, "abc123") == "https://git.example.com/pc/-/commit/abc123"


def test_a_file_link_names_the_commit_and_the_path() -> None:
    assert file_link(FILE, "abc123", "config/payment.yaml") == "https://git.example.com/pc/-/blob/abc123/config/payment.yaml"


def test_a_file_link_encodes_the_path_but_keeps_its_slashes() -> None:
    assert file_link(FILE, "abc", "docs/my guide#1?.md") == "https://git.example.com/pc/-/blob/abc/docs/my%20guide%231%3F.md"


def test_a_comparison_names_both_commits() -> None:
    assert compare_link(COMPARE, "aaa", "bbb") == "https://git.example.com/pc/-/compare/aaa...bbb"


def test_without_a_pattern_there_is_no_link() -> None:
    assert commit_link(None, "abc") is None
    assert file_link(None, "abc", "a.md") is None
    assert compare_link(None, "aaa", "bbb") is None


def test_without_a_commit_there_is_no_link() -> None:
    assert commit_link(COMMIT, None) is None
    assert file_link(FILE, None, "a.md") is None
    assert compare_link(COMPARE, None, "bbb") is None
