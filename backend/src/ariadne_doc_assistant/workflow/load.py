"""Loading of the reserved sections, points 2-4 of step 5."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from ariadne_doc_assistant.configuration import TargetConfig
from ariadne_doc_assistant.connectors import DocumentationConnector
from ariadne_doc_assistant.masking import Masker
from ariadne_doc_assistant.sections import Section

SECRET_REASON = "contains a value that looks like a secret; edit by hand"
GONE_REASON = "the section is no longer in the document"


class DocumentUnusable(Exception):
    """The document cannot be prepared; the message is the reason shown to the team."""


@dataclass(frozen=True)
class SectionMaterial:
    section_id: str
    heading: str | None
    level: int | None
    text: str
    fingerprint: str | None
    link_sources: list[str]
    excluded_reason: str | None = None


@dataclass(frozen=True)
class OutlineEntry:
    section_id: str
    heading: str
    level: int


@dataclass(frozen=True)
class Material:
    version: str
    sections: list[SectionMaterial]
    outline: list[OutlineEntry]
    document_fingerprint: str
    included: list[SectionMaterial] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "included", [s for s in self.sections if s.excluded_reason is None])


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def document_fingerprint(sections: list[Section]) -> str:
    return fingerprint("".join(f"{s.id}\n{s.text}\n" for s in sections))


def load(docs: DocumentationConnector, target: TargetConfig, path: str, reserved: dict[str, list[str]], *,
         new_section: bool, version: str | None = None) -> Material:
    """Load the document at `version` (a replayed change) or at the head of its branch."""
    head = docs.fetch(target)
    version = head if version is None else docs.resolve(target, version)
    document = docs.read_sections(target, path, version)
    if not document:
        raise DocumentUnusable(f"{target.name}:{path} does not exist or is empty")
    masker = Masker(sensitive=[], harmless=[])

    def has_secret(text: str | None) -> bool:
        return text is not None and masker.mask_text(text) != text

    present = {s.id for s in document}
    sections = [
        SectionMaterial(s.id, s.heading, s.level, s.text, fingerprint(s.text), list(reserved[s.id]),
                        SECRET_REASON if has_secret(s.text) or has_secret(s.heading) else None)
        for s in document if s.id in reserved
    ]
    sections += [SectionMaterial(i, None, None, "", None, list(ways), GONE_REASON)
                 for i, ways in reserved.items() if i not in present]
    outline = [OutlineEntry(s.id, s.heading, s.level) for s in document
               if s.heading is not None and s.level is not None and s.id not in reserved and not has_secret(s.heading)]
    material = Material(version, sections, outline, document_fingerprint(document))
    if not new_section and not material.included:
        reasons = "; ".join(f"{s.section_id}: {s.excluded_reason}" for s in sections)
        raise DocumentUnusable(f"no section can be edited ({reasons})")
    return material
