"""Documentation connector for Markdown in Git.

Every Markdown file of the target is a document. Step 10 writes through `write`, without a working tree.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from ariadne_doc_assistant.configuration import TargetConfig
from ariadne_doc_assistant.connectors.git_clone import GitClone, GitError, check_version
from ariadne_doc_assistant.connectors.git_source import CATALOG_PATH
from ariadne_doc_assistant.connectors.interfaces import TargetMoved
from ariadne_doc_assistant.sections import Section, parse_sections

MARKDOWN_SUFFIXES = (".md", ".markdown")
TARGETS_DIR = "_targets"  # names of sources and targets start with a letter or digit, so they never clash


AUTHOR = {  # the core writes as Ariadne
    "GIT_AUTHOR_NAME": "Ariadne", "GIT_AUTHOR_EMAIL": "ariadne@invalid",
    "GIT_COMMITTER_NAME": "Ariadne", "GIT_COMMITTER_EMAIL": "ariadne@invalid",
}


class PushRejected(GitError, TargetMoved):
    """The tracked branch moved since its head was taken; nothing was written."""


def is_document(target: TargetConfig, path: str) -> bool:
    """A Markdown file that the target does not exclude."""
    return PurePosixPath(path).suffix.lower() in MARKDOWN_SUFFIXES and not target.excludes(path)


class GitDocumentationConnector:
    """Documentation targets read through the worker's own clones in `clones_dir`."""

    def __init__(self, clones_dir: Path) -> None:
        self.clones_dir = Path(clones_dir)

    def _clone(self, target: TargetConfig) -> GitClone:
        return GitClone(target.name, target.url, target.branch, self.clones_dir / TARGETS_DIR / target.name,
                        target.git_token_env)

    def fetch(self, target: TargetConfig) -> str:
        """Fetch the tracked branch and return its head."""
        clone = self._clone(target)
        clone._fetch()
        return clone._head()

    def resolve(self, target: TargetConfig, version: str) -> str:
        """The full hash of a commit."""
        return self._clone(target).resolve(version)

    def is_ancestor(self, target: TargetConfig, older: str, newer: str) -> bool:
        """Whether `older` is an ancestor of `newer` (or the same); False if `older` no longer exists."""
        clone = self._clone(target)
        older, newer = check_version(older), clone.resolve(newer)
        if not clone._exists(older):
            return False
        return clone._is_ancestor(older, newer)

    def changed_files(self, target: TargetConfig, from_version: str, to_version: str) -> list[str]:
        """Documents changed, added, or deleted between two versions, sorted; a rename is a deletion and an addition."""
        clone = self._clone(target)
        old, new = clone.resolve(from_version), clone.resolve(to_version)
        return sorted(p for p in clone._diff_paths(old, new) if is_document(target, p))

    def documents(self, target: TargetConfig, version: str) -> list[str]:
        clone = self._clone(target)
        return sorted(p for p in clone._tree_paths(clone.resolve(version)) if is_document(target, p))

    def read_catalog(self, target: TargetConfig, version: str) -> str | None:
        clone = self._clone(target)
        version = clone.resolve(version)
        if not clone._has_file(version, CATALOG_PATH):
            return None
        return clone._show(version, CATALOG_PATH)

    def read_document(self, target: TargetConfig, path: str, version: str) -> str | None:
        clone = self._clone(target)
        version = clone.resolve(version)
        if not is_document(target, path) or not clone._has_file(version, path):
            return None
        return clone._show(version, path)

    def find_trailer(self, target: TargetConfig, head: str, trailer: str) -> str | None:
        """The commit up to `head` whose message has `trailer` as one of its lines."""
        clone = self._clone(target)
        head = clone.resolve(head)
        found = clone._git("log", "--fixed-strings", f"--grep={trailer}", "--format=%H", head).stdout.split()
        for commit in found:
            message = clone._git("log", "-1", "--format=%B", commit).stdout
            if trailer in (line.strip() for line in message.splitlines()):
                return commit
        return None

    def write(self, target: TargetConfig, parent: str, path: str, content: str, message: str) -> str:
        """Commit `content` as `path` on `parent` and push it without force; returns the commit.

        The clone has no working tree: the blob goes into a temporary index read from `parent`.
        """
        clone = self._clone(target)
        parent = clone.resolve(parent)
        listed = clone._git("ls-tree", parent, "--", path).stdout.split()
        mode = listed[0] if listed else "100644"
        blob = clone._git("hash-object", "-w", "--stdin", stdin=content).stdout.strip()
        index = {"GIT_INDEX_FILE": str(clone.clone_dir / "ariadne-write.index")}
        try:
            clone._git("read-tree", parent, env=index)
            clone._git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}", env=index)
            tree = clone._git("write-tree", "--missing-ok", env=index).stdout.strip()
        finally:
            Path(index["GIT_INDEX_FILE"]).unlink(missing_ok=True)
        commit = clone._git("commit-tree", tree, "-p", parent, "-F", "-", stdin=message, env=AUTHOR).stdout.strip()
        pushed = clone._git("push", "--porcelain", "origin", f"{commit}:refs/heads/{target.branch}", check=False)
        if pushed.returncode != 0:
            if any(line.startswith("!") for line in pushed.stdout.splitlines()):
                raise PushRejected(f"the branch {target.branch} of {target.name} moved; nothing was written")
            raise GitError(f"git push failed for {target.name}: {pushed.stderr.strip()}")
        return commit

    def read_sections(self, target: TargetConfig, path: str, version: str) -> list[Section]:
        clone = self._clone(target)
        version = clone.resolve(version)
        if not is_document(target, path) or not clone._has_file(version, path):
            return []
        return parse_sections(clone._show(version, path))
