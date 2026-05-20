from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any


class DocumentationConnector(ABC):
    type: str

    @abstractmethod
    def search_documents(self, target_config: dict[str, Any], query: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def read_document(self, target_config: dict[str, Any], document_external_id: str) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def write_document(self, target_config: dict[str, Any], document_external_id: str, new_content: str) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def get_version(self, target_config: dict[str, Any], document_external_id: str) -> str:
        raise NotImplementedError


class MarkdownDirectoryDocumentationConnector(DocumentationConnector):
    type = "markdown_directory"

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root.resolve()

    def search_documents(self, target_config: dict[str, Any], query: str) -> list[dict[str, Any]]:
        root = self._docs_root(target_config)
        if not root.exists():
            return []

        query_terms = [term.lower() for term in query.replace("_", " ").replace("-", " ").split() if len(term) > 2]
        matches: list[dict[str, Any]] = []
        for path in sorted(root.rglob("*.md")):
            relative = path.relative_to(root).as_posix()
            content = path.read_text(encoding="utf-8")
            haystack = f"{relative}\n{content}".lower()
            score = sum(1 for term in query_terms if term in haystack)
            if score > 0 or not query_terms:
                matches.append(
                    {
                        "document_external_id": relative,
                        "document_path": relative,
                        "document_title": self._title_from_content(relative, content),
                        "score": score,
                    }
                )

        return sorted(matches, key=lambda item: (-int(item["score"]), str(item["document_path"])))

    def read_document(self, target_config: dict[str, Any], document_external_id: str) -> dict[str, Any]:
        path = self._document_path(target_config, document_external_id, must_exist=True)
        content = path.read_text(encoding="utf-8")
        root = self._docs_root(target_config)
        relative = path.relative_to(root).as_posix()
        return {
            "document_external_id": relative,
            "document_path": relative,
            "document_title": self._title_from_content(relative, content),
            "content": content,
            "version_identifier": self.get_version(target_config, relative),
        }

    def write_document(self, target_config: dict[str, Any], document_external_id: str, new_content: str) -> dict[str, Any]:
        path = self._document_path(target_config, document_external_id, must_exist=False)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new_content, encoding="utf-8")
        root = self._docs_root(target_config)
        relative = path.relative_to(root).as_posix()
        return {
            "document_external_id": relative,
            "document_path": relative,
            "version_identifier": self.get_version(target_config, relative),
        }

    def get_version(self, target_config: dict[str, Any], document_external_id: str) -> str:
        path = self._document_path(target_config, document_external_id, must_exist=False)
        if not path.exists():
            return "missing"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return digest[:12]

    def _docs_root(self, target_config: dict[str, Any]) -> Path:
        repository_path = Path(str(target_config.get("repository_path") or self.project_root / "sample_docs"))
        if not repository_path.is_absolute():
            repository_path = self.project_root / repository_path
        docs_root = Path(str(target_config.get("docs_root") or "."))
        return (repository_path / docs_root).resolve()

    def _document_path(self, target_config: dict[str, Any], document_external_id: str, *, must_exist: bool) -> Path:
        root = self._docs_root(target_config)
        path = (root / document_external_id).resolve()
        path.relative_to(root)
        if must_exist and not path.exists():
            raise FileNotFoundError(f"Documentation document not found: {document_external_id}")
        if path.suffix.lower() != ".md":
            raise ValueError("Only Markdown documents are supported by the initial connector")
        return path

    def _title_from_content(self, document_path: str, content: str) -> str:
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("# "):
                return stripped[2:].strip()
        return Path(document_path).stem.replace("-", " ").replace("_", " ").title()
