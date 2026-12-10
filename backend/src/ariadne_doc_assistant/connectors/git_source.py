"""Source connector for Git."""

from __future__ import annotations

from pathlib import Path

from ariadne_doc_assistant.configuration import SourceConfig
from ariadne_doc_assistant.connectors.git_clone import GitClone, GitError, InvalidVersion, check_version
from ariadne_doc_assistant.connectors.interfaces import Relation
from ariadne_doc_assistant.connectors.paths import is_watched

__all__ = ["CATALOG_PATH", "GitError", "GitSourceConnector", "InvalidVersion", "Relation", "check_version"]

CATALOG_PATH = ".ariadne/catalog.yaml"


class GitSourceConnector:
    """Source repositories read through the worker's own clones in `clones_dir`."""

    def __init__(self, clones_dir: Path) -> None:
        self.clones_dir = Path(clones_dir)

    def _clone(self, repository: SourceConfig) -> GitClone:
        return GitClone(repository.name, repository.url, repository.branch, self.clones_dir / repository.name,
                        repository.git_token_env)

    def fetch(self, repository: SourceConfig) -> None:
        self._clone(repository)._fetch()

    def resolve(self, repository: SourceConfig, version: str) -> str:
        """The full hash of a commit."""
        return self._clone(repository).resolve(version)

    def on_branch(self, repository: SourceConfig, version: str) -> bool:
        """Whether the commit is reachable from the tracked branch."""
        clone = self._clone(repository)
        version = check_version(version)
        if not clone._exists(version):
            return False
        return clone._is_ancestor(version, clone._remote_branch)

    def relation(self, repository: SourceConfig, last: str, new: str) -> Relation:
        clone = self._clone(repository)
        last, new = clone.resolve(last), clone.resolve(new)
        if last == new:
            return Relation.SAME
        if clone._is_ancestor(new, last):
            return Relation.ANCESTOR
        if clone._is_ancestor(last, new):
            return Relation.DESCENDANT
        return Relation.DIVERGED

    def first_parent(self, repository: SourceConfig, version: str) -> str | None:
        clone = self._clone(repository)
        version = clone.resolve(version)
        result = clone._git("rev-parse", "--verify", "--quiet", f"{version}^1", check=False)
        return result.stdout.strip() if result.returncode == 0 else None

    def changed_files(self, repository: SourceConfig, last: str, new: str) -> list[str]:
        """Watched files that differ between two versions, sorted."""
        clone = self._clone(repository)
        last, new = clone.resolve(last), clone.resolve(new)
        return sorted(p for p in clone._diff_paths(last, new) if is_watched(p, repository.watched_files))

    def read_watched_files(self, repository: SourceConfig, version: str) -> dict[str, str]:
        """The contents of the watched files at a version; never `.env` files."""
        clone = self._clone(repository)
        version = clone.resolve(version)
        paths = sorted(p for p in clone._tree_paths(version) if is_watched(p, repository.watched_files))
        return {path: clone._show(version, path) for path in paths}

    def read_file(self, repository: SourceConfig, version: str, path: str) -> str | None:
        """One watched file at a version, or None if it does not exist there or is not watched."""
        clone = self._clone(repository)
        version = clone.resolve(version)
        if not is_watched(path, repository.watched_files) or not clone._has_file(version, path):
            return None
        return clone._show(version, path)

    def file_history(self, repository: SourceConfig, version: str, path: str, limit: int) -> list[str]:
        """The commits up to `version` that changed `path`, newest first, at most `limit`."""
        clone = self._clone(repository)
        version = clone.resolve(version)
        output = clone._git("log", "--format=%H", f"--max-count={int(limit)}", version, "--", path).stdout
        return [line for line in output.splitlines() if line]

    def read_catalog(self, repository: SourceConfig, version: str) -> str | None:
        """`.ariadne/catalog.yaml` at a version, or None if the repository has none."""
        clone = self._clone(repository)
        version = clone.resolve(version)
        if not clone._has_file(version, CATALOG_PATH):
            return None
        return clone._show(version, CATALOG_PATH)

    def change_description(self, repository: SourceConfig, last: str, new: str) -> str:
        """The messages of the commits after `last` up to `new`, oldest first."""
        clone = self._clone(repository)
        last, new = clone.resolve(last), clone.resolve(new)
        output = clone._git("log", "--reverse", "--format=%B%x00", f"{last}..{new}", "--").stdout
        messages = [m.strip() for m in output.split("\0") if m.strip()]
        return "\n\n".join(messages)
