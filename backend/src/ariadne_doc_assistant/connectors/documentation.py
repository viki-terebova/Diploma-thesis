from __future__ import annotations

from pathlib import Path


class LocalMarkdownConnector:
    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root.resolve()

    def list_documents(self, docs_path: str) -> list[dict]:
        root = self._root(docs_path)
        if not root.exists():
            return []
        return [
            {
                "path": path.relative_to(root).as_posix(),
                "title": self._title(path),
            }
            for path in sorted(root.rglob("*.md"))
        ]

    def read_document(self, docs_path: str, document_path: str) -> dict:
        root = self._root(docs_path)
        path = self._document(root, document_path)
        content = path.read_text(encoding="utf-8")
        return {
            "path": path.relative_to(root).as_posix(),
            "title": self._title(path),
            "content": content,
        }

    def write_document(self, docs_path: str, document_path: str, content: str) -> dict:
        root = self._root(docs_path)
        path = self._document(root, document_path)
        path.write_text(content, encoding="utf-8")
        return self.read_document(docs_path, document_path)

    def first_matching_document(self, docs_path: str, query: str) -> dict:
        documents = self.list_documents(docs_path)
        if not documents:
            raise FileNotFoundError("No Markdown documents found")

        terms = [part.lower() for part in query.replace("-", " ").replace("_", " ").split() if len(part) > 2]
        best = documents[0]
        best_score = -1
        for document in documents:
            detail = self.read_document(docs_path, str(document["path"]))
            haystack = f"{detail['path']}\n{detail['content']}".lower()
            score = sum(1 for term in terms if term in haystack)
            if score > best_score:
                best = detail
                best_score = score
        return best

    def _root(self, docs_path: str) -> Path:
        root = Path(docs_path)
        if not root.is_absolute():
            root = self.project_root / root
        return root.resolve()

    def _document(self, root: Path, document_path: str) -> Path:
        path = (root / document_path).resolve()
        path.relative_to(root)
        if path.suffix.lower() != ".md":
            raise ValueError("Only Markdown documents are supported in the demo workflow")
        if not path.exists():
            raise FileNotFoundError(f"Document not found: {document_path}")
        return path

    def _title(self, path: Path) -> str:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                return line[2:].strip()
        return path.stem.replace("-", " ").replace("_", " ").title()
