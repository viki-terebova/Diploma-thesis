"""Loading of the reserved sections, points 2-4 of step 5.

Requirements checked here, with a fake documentation connector:
- the current text of every reserved section is read from the head of the tracked branch, by its stable
  identifier, in the order of the document, with its link sources;
- the outline lists the headings of the document with their levels, except the sections being edited;
  text before the first heading is not part of it;
- a section in which the masking of step 3 finds a secret is left out with the reason "contains a value
  that looks like a secret; edit by hand"; an outline heading with a secret is left out;
- a reserved section that is no longer in the document is left out with a reason;
- if no section remains, or the document does not exist, the document cannot be prepared, with the reason;
  a gap needs only the document;
- fingerprints are SHA-256 hashes: of a section, of its text; of the document, of every section's
  identifier and text in order.
"""

from __future__ import annotations

import hashlib

import pytest

from ariadne_doc_assistant.configuration import TargetConfig
from ariadne_doc_assistant.sections import Section, parse_sections
from ariadne_doc_assistant.workflow.load import (
    GONE_REASON,
    SECRET_REASON,
    DocumentUnusable,
    document_fingerprint,
    fingerprint,
    load,
)

TARGET = TargetConfig(name="customer-docs", url="u", branch="main")
PATH = "guide/payments.md"

DOCUMENT = """Intro text before any heading.

# Payments

## Payment time limit

Unpaid orders are cancelled after 30 seconds.

## Currency

All prices are in EUR.

## Support

Write to support.
"""

AWS_KEY = "AKIAIOSFODNN7EXAMPLE"


class FakeDocs:
    def __init__(self, text: str | None, head: str = "h1") -> None:
        self.text, self.head = text, head
        self.read_at: list[str] = []

    def fetch(self, target: TargetConfig) -> str:
        return self.head

    def read_sections(self, target: TargetConfig, path: str, version: str) -> list[Section]:
        self.read_at.append(version)
        return parse_sections(self.text) if self.text is not None and path == PATH else []


def test_sections_are_read_at_the_head_in_the_order_of_the_document() -> None:
    docs = FakeDocs(DOCUMENT, head="abc")
    material = load(docs, TARGET, PATH, {"#Currency": ["search"], "#Payment time limit": ["catalog", "search"]},
                    new_section=False)
    assert docs.read_at == ["abc"]
    assert material.version == "abc"
    assert [(s.section_id, s.heading, s.level, s.link_sources) for s in material.sections] == [
        ("#Payment time limit", "Payment time limit", 2, ["catalog", "search"]),
        ("#Currency", "Currency", 2, ["search"]),
    ]
    assert material.sections[0].text.strip() == "Unpaid orders are cancelled after 30 seconds."
    assert all(s.excluded_reason is None for s in material.sections)


def test_the_outline_lists_the_other_headings_with_their_levels() -> None:
    material = load(FakeDocs(DOCUMENT), TARGET, PATH, {"#Currency": ["search"]}, new_section=False)
    assert [(o.section_id, o.heading, o.level) for o in material.outline] == [
        ("#Payments", "Payments", 1), ("#Payment time limit", "Payment time limit", 2), ("#Support", "Support", 2),
    ]


def test_a_section_with_a_secret_is_left_out_with_the_reason() -> None:
    text = DOCUMENT.replace("All prices are in EUR.", f"All prices are in EUR. aws_access_key_id = {AWS_KEY}")
    material = load(FakeDocs(text), TARGET, PATH, {"#Currency": ["search"], "#Payment time limit": ["search"]},
                    new_section=False)
    currency = next(s for s in material.sections if s.section_id == "#Currency")
    assert currency.excluded_reason == SECRET_REASON
    assert "secret" in SECRET_REASON and "by hand" in SECRET_REASON  # why, and what the team can do
    assert material.included == [s for s in material.sections if s.section_id == "#Payment time limit"]


def test_an_outline_heading_with_a_secret_is_left_out() -> None:
    text = DOCUMENT.replace("## Support", f"## Support {AWS_KEY}")
    material = load(FakeDocs(text), TARGET, PATH, {"#Currency": ["search"]}, new_section=False)
    assert [o.heading for o in material.outline] == ["Payments", "Payment time limit"]


def test_a_reserved_section_that_is_gone_is_left_out_with_the_reason() -> None:
    material = load(FakeDocs(DOCUMENT), TARGET, PATH, {"#Refunds": ["search"], "#Currency": ["search"]},
                    new_section=False)
    gone = next(s for s in material.sections if s.section_id == "#Refunds")
    assert gone.excluded_reason == GONE_REASON
    assert [s.section_id for s in material.included] == ["#Currency"]


def test_a_document_without_a_section_to_edit_cannot_be_prepared() -> None:
    text = DOCUMENT.replace("All prices are in EUR.", f"aws_access_key_id = {AWS_KEY}")
    with pytest.raises(DocumentUnusable) as error:
        load(FakeDocs(text), TARGET, PATH, {"#Currency": ["search"], "#Refunds": ["search"]}, new_section=False)
    assert "#Currency" in str(error.value) and "#Refunds" in str(error.value)
    assert GONE_REASON in str(error.value)


def test_a_missing_document_cannot_be_prepared() -> None:
    with pytest.raises(DocumentUnusable):
        load(FakeDocs(None), TARGET, PATH, {"#Currency": ["search"]}, new_section=False)
    with pytest.raises(DocumentUnusable):
        load(FakeDocs(None), TARGET, PATH, {}, new_section=True)


def test_a_gap_needs_only_the_document() -> None:
    material = load(FakeDocs(DOCUMENT), TARGET, PATH, {}, new_section=True)
    assert material.sections == []
    assert [o.heading for o in material.outline] == ["Payments", "Payment time limit", "Currency", "Support"]


def test_fingerprints_are_sha256_of_the_section_text_and_of_the_whole_document() -> None:
    sections = parse_sections(DOCUMENT)
    material = load(FakeDocs(DOCUMENT), TARGET, PATH, {"#Currency": ["search"]}, new_section=False)
    currency = next(s for s in sections if s.id == "#Currency")
    assert fingerprint(currency.text) == hashlib.sha256(currency.text.encode("utf-8")).hexdigest()
    assert material.sections[0].fingerprint == fingerprint(currency.text)
    expected = hashlib.sha256("".join(f"{s.id}\n{s.text}\n" for s in sections).encode("utf-8")).hexdigest()
    assert document_fingerprint(sections) == expected
    assert material.document_fingerprint == expected


def test_any_change_of_the_document_changes_its_fingerprint() -> None:
    before = document_fingerprint(parse_sections(DOCUMENT))
    assert document_fingerprint(parse_sections(DOCUMENT.replace("Write to support.", "Call us."))) != before
    assert document_fingerprint(parse_sections(DOCUMENT.replace("## Support", "## Help"))) != before
