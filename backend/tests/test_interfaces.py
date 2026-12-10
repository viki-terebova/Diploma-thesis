"""Interfaces of the replaceable components.

Requirements checked here:
- the Git connectors implement the interfaces, so that the workflow depends only on the interfaces
  and each step can be tested with a fake connector (section 6.4);
- the operations take the repository or target as their first parameter, as in section 6.3.
"""

from __future__ import annotations

import inspect
from pathlib import Path

from ariadne_doc_assistant.connectors import DocumentationConnector, SourceConnector
from ariadne_doc_assistant.connectors.git_documentation import GitDocumentationConnector
from ariadne_doc_assistant.connectors.git_source import GitSourceConnector

SOURCE_OPERATIONS = {
    "fetch": ["repository"],
    "on_branch": ["repository", "version"],
    "relation": ["repository", "last", "new"],
    "first_parent": ["repository", "version"],
    "changed_files": ["repository", "last", "new"],
    "read_watched_files": ["repository", "version"],
    "read_file": ["repository", "version", "path"],
    "file_history": ["repository", "version", "path", "limit"],
    "read_catalog": ["repository", "version"],
    "change_description": ["repository", "last", "new"],
    "resolve": ["repository", "version"],
}

DOCUMENTATION_OPERATIONS = {
    "fetch": ["target"],
    "is_ancestor": ["target", "older", "newer"],
    "changed_files": ["target", "from_version", "to_version"],
    "documents": ["target", "version"],
    "read_catalog": ["target", "version"],
    "read_sections": ["target", "path", "version"],
    "resolve": ["target", "version"],
}


def parameters(method) -> list[str]:
    return [name for name in inspect.signature(method).parameters if name != "self"]


def test_git_source_connector_implements_the_interface(tmp_path: Path) -> None:
    connector = GitSourceConnector(tmp_path)
    assert isinstance(connector, SourceConnector)
    for name, expected in SOURCE_OPERATIONS.items():
        assert parameters(getattr(SourceConnector, name)) == expected, name
        assert parameters(getattr(GitSourceConnector, name)) == expected, name


def test_git_documentation_connector_implements_the_interface(tmp_path: Path) -> None:
    connector = GitDocumentationConnector(tmp_path)
    assert isinstance(connector, DocumentationConnector)
    for name, expected in DOCUMENTATION_OPERATIONS.items():
        assert parameters(getattr(DocumentationConnector, name)) == expected, name
        assert parameters(getattr(GitDocumentationConnector, name)) == expected, name
