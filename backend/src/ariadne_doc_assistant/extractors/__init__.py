"""Change extractors: step 2 for each kind of change.

An extractor turns two versions of a source repository into the changed items and notes about the
files. The configuration extractor compares keys; the diff extractor handles every watched file,
independent of its language.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ariadne_doc_assistant.configuration import SourceConfig
from ariadne_doc_assistant.connectors import SourceConnector


@dataclass
class Extraction:
    items: list[Any]  # the changed items of this kind, e.g. key changes
    notes: list[dict[str, Any]] = field(default_factory=list)  # notes about files, never their text
    unreadable: list[str] = field(default_factory=list)  # files that could not be read at the new version


class ChangeExtractor(Protocol):
    def extract(self, sources: SourceConnector, repository: SourceConfig, before: str, after: str) -> Extraction: ...
