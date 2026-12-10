"""Catalog of a documentation repository, `.ariadne/catalog.yaml`.

Requirements checked here:
- the example of section 11.2 is read: ownership entries with a path pattern, a team, and optionally
  `type: changelog`; there is no field `protected`;
- `*` matches one part of a path and `**` any number of parts, also none;
- the last matching entry wins; a document without an entry has no owner here (the default team is
  chosen in step 8);
- a document is a changelog if its entry says so or its file name starts with `CHANGELOG` or
  `RELEASE_NOTES`;
- a repository without a catalog has an empty catalog;
- an invalid catalog is an error that names the file and the place (fail closed).
"""

from __future__ import annotations

import pytest

from ariadne_doc_assistant.catalog import CatalogError, parse_documentation_catalog

EXAMPLE = """
owners:
  - path: customer-guide/**
    team: team-b
  - path: customer-guide/payments/**
    team: team-c
  - path: legal/**
    team: team-legal
  - path: CHANGELOG.md
    team: team-b
    type: changelog
  - path: "*/index.md"
    team: team-web
"""


def test_the_example_of_section_11_2_is_read() -> None:
    catalog = parse_documentation_catalog(EXAMPLE)
    assert [(o.path, o.team, o.type) for o in catalog.owners] == [
        ("customer-guide/**", "team-b", None), ("customer-guide/payments/**", "team-c", None),
        ("legal/**", "team-legal", None), ("CHANGELOG.md", "team-b", "changelog"), ("*/index.md", "team-web", None),
    ]


@pytest.mark.parametrize(("path", "team"), [
    ("customer-guide/shipping.md", "team-b"),
    ("customer-guide/payments/cards.md", "team-c"),
    ("customer-guide/payments/eu/sepa.md", "team-c"),
    ("legal/terms.md", "team-legal"),
    ("CHANGELOG.md", "team-b"),
    ("guide/index.md", "team-web"),
    ("guide/deep/index.md", None),
    ("customer-guide.md", None),
    ("other/readme.md", None),
])
def test_the_last_matching_entry_wins(path: str, team: str | None) -> None:
    assert parse_documentation_catalog(EXAMPLE).owner_of(path) == team


def test_double_star_also_matches_no_part() -> None:
    catalog = parse_documentation_catalog("owners:\n  - path: docs/**/api.md\n    team: t\n")
    assert catalog.owner_of("docs/api.md") == "t"
    assert catalog.owner_of("docs/a/b/api.md") == "t"
    assert catalog.owner_of("docs/a/b/web.md") is None


@pytest.mark.parametrize(("path", "changelog"), [
    ("CHANGELOG.md", True),
    ("guide/CHANGELOG-2026.md", True),
    ("RELEASE_NOTES.md", True),
    ("guide/payments.md", False),
    ("guide/changelog-of-payments.md", False),
])
def test_a_changelog_is_named_by_the_catalog_or_by_its_file_name(path: str, changelog: bool) -> None:
    catalog = parse_documentation_catalog("owners:\n  - path: guide/changelog-of-payments.md\n    team: t\n")
    assert catalog.is_changelog(path) is changelog
    assert parse_documentation_catalog(EXAMPLE).is_changelog("CHANGELOG.md") is True


def test_a_repository_without_a_catalog_has_an_empty_catalog() -> None:
    for text in (None, "", "owners: []\n"):
        catalog = parse_documentation_catalog(text)
        assert catalog.owners == []
        assert catalog.owner_of("a.md") is None


@pytest.mark.parametrize(("text", "place"), [
    ("owners: [", "not valid YAML"),
    ("- a\n", "must be a mapping"),
    ("owners:\n  - path: a.md\n    team: t\n    protected: true\n", "owners.0.protected: unknown field"),
    ("owners:\n  - path: a.md\n", "owners.0.team"),
    ("owners:\n  - team: t\n", "owners.0.path"),
    ("owners:\n  - path: a.md\n    team: t\n    type: tutorial\n", "owners.0.type"),
    ("owners:\n  - path: ''\n    team: t\n", "owners.0.path"),
    ("products: []\n", "products: unknown field"),
])
def test_an_invalid_catalog_names_the_file_and_the_place(text: str, place: str) -> None:
    with pytest.raises(CatalogError, match=r"\.ariadne/catalog\.yaml") as error:
        parse_documentation_catalog(text)
    assert place in str(error.value)
