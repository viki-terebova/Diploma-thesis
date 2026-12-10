"""Documentation connector for Markdown in Git, the part used by step 4.

Requirements checked here, on real repositories:
- the connector works on its own clone, apart from the clones of source repositories, even with the same name;
- `fetch` returns the head of the tracked branch and follows a force push;
- `is_ancestor` tells whether the index can be refreshed by the changed files only; a version
  that is no longer in the repository is not an ancestor;
- every Markdown file (`.md`, `.markdown`, any case) is a document; other files are not;
- `changed_files` lists the changed, added and deleted Markdown files between two versions;
- a document is read at a given version, and its sections come from the section parser;
- a version that is not a commit hash is refused before git is called;
- step 10: a document is read whole; a write commits on the given head as Ariadne,
  changes only the document, and pushes without force, so a moved branch rejects it; an earlier write is
  found by its trailer line.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ariadne_doc_assistant.configuration import SourceConfig, TargetConfig
from ariadne_doc_assistant.connectors import TargetMoved
from ariadne_doc_assistant.connectors.git_documentation import GitDocumentationConnector
from ariadne_doc_assistant.connectors.git_source import GitError, GitSourceConnector, InvalidVersion
from tests.gitrepo import GitRepo


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    return GitRepo(tmp_path / "docs-origin")


@pytest.fixture
def clones(tmp_path: Path) -> Path:
    return tmp_path / "clones"


def target(repo: GitRepo, name: str = "customer-docs") -> TargetConfig:
    return TargetConfig(name=name, url=repo.url, branch="main")


def connect(repo: GitRepo, clones: Path) -> tuple[GitDocumentationConnector, TargetConfig]:
    docs, documentation = GitDocumentationConnector(clones), target(repo)
    docs.fetch(documentation)
    return docs, documentation


def test_fetch_returns_the_head_of_the_branch(repo: GitRepo, clones: Path) -> None:
    repo.commit("A", {"guide/payments.md": "# Payments\n"})
    docs, documentation = GitDocumentationConnector(clones), target(repo)
    assert docs.fetch(documentation) == repo.head()
    b = repo.commit("B", {"guide/payments.md": "# Payments\nMore.\n"})
    assert docs.fetch(documentation) == b


def test_fetch_follows_a_force_push(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"guide/payments.md": "# A\n"})
    b = repo.commit("B", {"guide/payments.md": "# B\n"})
    docs, documentation = connect(repo, clones)
    repo.reset_hard(a)
    c = repo.commit("C", {"guide/payments.md": "# C\n"})
    assert docs.fetch(documentation) == c
    assert not docs.is_ancestor(documentation, b, c)
    assert docs.is_ancestor(documentation, a, c)


def test_own_clone_apart_from_a_source_with_the_same_name(repo: GitRepo, clones: Path, tmp_path: Path) -> None:
    repo.commit("A", {"guide/payments.md": "# Payments\n"})
    config_repo = GitRepo(tmp_path / "config-origin")
    config_repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    sources = GitSourceConnector(clones)
    source = SourceConfig(name="customer-docs", url=config_repo.url, branch="main", watched_files=["config/*.yaml"])
    sources.fetch(source)
    docs, documentation = connect(repo, clones)
    assert docs.documents(documentation, repo.head()) == ["guide/payments.md"]
    assert sources.read_watched_files(source, config_repo.head()) == {"config/payment.yaml": "a: 1\n"}


def test_is_ancestor(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"a.md": "# A\n"})
    b = repo.commit("B", {"a.md": "# B\n"})
    docs, documentation = connect(repo, clones)
    assert docs.is_ancestor(documentation, a, b)
    assert docs.is_ancestor(documentation, a, a)
    assert not docs.is_ancestor(documentation, b, a)
    assert not docs.is_ancestor(documentation, "0123456789abcdef0123456789abcdef01234567", b)  # unknown: index everything again


def test_every_markdown_file_is_a_document(repo: GitRepo, clones: Path) -> None:
    version = repo.commit("A", {
        "README.md": "# Readme\n",
        "guide/payments.md": "# Payments\n",
        "guide/deep/limits.markdown": "# Limits\n",
        "guide/UPPER.MD": "# Upper\n",
        "guide/image.png": "not text",
        "guide/notes.txt": "notes",
        "config/payment.yaml": "a: 1\n",
        "guide/md": "no extension",
    })
    docs, documentation = connect(repo, clones)
    assert docs.documents(documentation, version) == [
        "README.md", "guide/UPPER.MD", "guide/deep/limits.markdown", "guide/payments.md",
    ]


def test_changed_files_lists_changed_added_and_deleted_documents(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"keep.md": "# K\n", "change.md": "# C\n", "delete.md": "# D\n", "other.txt": "x"})
    b = repo.commit("B", {"change.md": "# C2\n", "delete.md": None, "new.md": "# N\n", "other.txt": "y"})
    docs, documentation = connect(repo, clones)
    assert docs.changed_files(documentation, a, b) == ["change.md", "delete.md", "new.md"]
    assert docs.changed_files(documentation, a, a) == []


def test_a_renamed_document_is_a_deletion_and_an_addition(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"old.md": "# Payments\nSame text.\n"})
    repo.git("mv", "old.md", "new.md")
    b = repo.commit("B", {})
    docs, documentation = connect(repo, clones)
    assert docs.changed_files(documentation, a, b) == ["new.md", "old.md"]


def test_read_document_and_its_sections_at_a_version(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"guide/payments.md": "# Payments\n\n## Limit\nAfter 30 seconds.\n"})
    b = repo.commit("B", {"guide/payments.md": "# Payments\n\n## Limit\nAfter 60 seconds.\n"})
    docs, documentation = connect(repo, clones)
    assert docs.read_sections(documentation, "guide/payments.md", a)[1].text == "After 30 seconds.\n"
    sections = docs.read_sections(documentation, "guide/payments.md", b)
    assert [(s.id, s.text) for s in sections] == [("#Payments", "\n"), ("#Limit", "After 60 seconds.\n")]
    assert docs.read_sections(documentation, "guide/missing.md", a) == []


def test_excluded_documents_are_never_listed_or_read(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"CHANGELOG.md": "# v1\n", "generated/options.md": "# Options\n", "guide/payments.md": "# P\n"})
    b = repo.commit("B", {"CHANGELOG.md": "# v2\n", "generated/options.md": "# Options 2\n", "guide/payments.md": "# P2\n"})
    docs = GitDocumentationConnector(clones)
    documentation = TargetConfig(name="customer-docs", url=repo.url, branch="main",
                                 exclude=["CHANGELOG.md", "generated/**"])
    docs.fetch(documentation)
    assert docs.documents(documentation, b) == ["guide/payments.md"]
    assert docs.changed_files(documentation, a, b) == ["guide/payments.md"]
    assert docs.read_sections(documentation, "CHANGELOG.md", b) == []
    assert docs.read_document(documentation, "generated/options.md", b) is None


def test_only_documents_are_read(repo: GitRepo, clones: Path) -> None:
    version = repo.commit("A", {"config/payment.yaml": "password: secret\n", ".env": "TOKEN=x\n"})
    docs, documentation = connect(repo, clones)
    assert docs.read_sections(documentation, "config/payment.yaml", version) == []
    assert docs.read_sections(documentation, ".env", version) == []


def test_fetch_of_an_unreachable_repository_raises(tmp_path: Path, clones: Path) -> None:
    config = TargetConfig(name="customer-docs", url=str(tmp_path / "does-not-exist"), branch="main")
    with pytest.raises(GitError):
        GitDocumentationConnector(clones).fetch(config)


@pytest.mark.parametrize("version", ["--upload-pack=touch /tmp/x", "HEAD", "main", "abc", ""])
def test_a_version_that_is_not_a_commit_hash_is_refused(repo: GitRepo, clones: Path, version: str) -> None:
    good = repo.commit("A", {"a.md": "# A\n"})
    docs, documentation = connect(repo, clones)
    with pytest.raises(InvalidVersion):
        docs.documents(documentation, version)
    with pytest.raises(InvalidVersion):
        docs.changed_files(documentation, version, good)
    with pytest.raises(InvalidVersion):
        docs.read_sections(documentation, "a.md", version)
    with pytest.raises(InvalidVersion):
        docs.is_ancestor(documentation, version, good)


def test_read_catalog_at_a_version(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"a.md": "# A\n"})
    b = repo.commit("B", {".ariadne/catalog.yaml": "owners: []\n"})
    docs, documentation = connect(repo, clones)
    assert docs.read_catalog(documentation, a) is None
    assert docs.read_catalog(documentation, b) == "owners: []\n"


# --- writing, step 10 -------------------------------------------------------------

GUIDE = "# Payments\n\n## Limit\n\nAfter 30 seconds.\n"
TRAILER = "Ariadne-Proposal: 41 v2"


@pytest.fixture
def origin(repo: GitRepo) -> GitRepo:
    repo.git("config", "receive.denyCurrentBranch", "updateInstead")  # as the demo sets it
    repo.commit("Write the guide", {"guide/payments.md": GUIDE, "guide/other.md": "# Other\n"})
    return repo


def test_read_document_at_a_version(origin: GitRepo, clones: Path) -> None:
    docs, documentation = connect(origin, clones)
    assert docs.read_document(documentation, "guide/payments.md", origin.head()) == GUIDE
    assert docs.read_document(documentation, "guide/missing.md", origin.head()) is None


def test_write_commits_on_the_head_and_pushes_without_force(origin: GitRepo, clones: Path) -> None:
    docs, documentation = connect(origin, clones)
    head = docs.fetch(documentation)
    new = GUIDE.replace("30", "60")
    commit = docs.write(documentation, head, "guide/payments.md", new, f"Update guide/payments.md: Limit\n\n{TRAILER}\n")
    assert origin.head() == commit
    assert origin.git("rev-parse", f"{commit}^") == head
    assert origin.git("show", f"{commit}:guide/payments.md") + "\n" == new
    assert origin.git("show", f"{commit}:guide/other.md") == "# Other"
    assert origin.git("log", "-1", "--format=%an <%ae>|%cn <%ce>", commit) == "Ariadne <ariadne@invalid>|Ariadne <ariadne@invalid>"
    assert origin.git("log", "-1", "--format=%B", commit).strip().endswith(TRAILER)
    assert origin.git("diff", "--name-only", head, commit) == "guide/payments.md"


def test_a_push_is_rejected_when_the_branch_moved(origin: GitRepo, clones: Path) -> None:
    docs, documentation = connect(origin, clones)
    head = docs.fetch(documentation)
    moved = origin.commit("Someone else", {"guide/other.md": "# Other\n\nMore.\n"})
    with pytest.raises(TargetMoved):
        docs.write(documentation, head, "guide/payments.md", GUIDE.replace("30", "60"), f"Update\n\n{TRAILER}\n")
    assert origin.head() == moved


def test_an_earlier_write_is_found_by_its_trailer(origin: GitRepo, clones: Path) -> None:
    docs, documentation = connect(origin, clones)
    head = docs.fetch(documentation)
    assert docs.find_trailer(documentation, head, TRAILER) is None
    written = docs.write(documentation, head, "guide/payments.md", GUIDE.replace("30", "60"), f"Update\n\n{TRAILER}\n")
    later = origin.commit("Later", {"guide/other.md": "# Other\n\nLater.\n"})
    assert docs.fetch(documentation) == later
    assert docs.find_trailer(documentation, later, TRAILER) == written
    assert docs.find_trailer(documentation, later, "Ariadne-Proposal: 41 v1") is None
    assert docs.find_trailer(documentation, later, "Ariadne-Proposal: 4 v2") is None


def test_a_trailer_must_be_a_whole_line(origin: GitRepo, clones: Path) -> None:
    origin.commit("Update\n\nSee Ariadne-Proposal: 41 v2 for details.\n\nAriadne-Proposal: 41 v21", {"a.md": "# A\n"})
    docs, documentation = connect(origin, clones)
    head = docs.fetch(documentation)
    assert docs.find_trailer(documentation, head, TRAILER) is None
    assert docs.find_trailer(documentation, head, "Ariadne-Proposal: 41 v21") == head


def test_a_write_keeps_the_mode_of_the_file(origin: GitRepo, clones: Path) -> None:
    origin.git("update-index", "--chmod=+x", "guide/payments.md")
    origin.git("commit", "-q", "-m", "Executable")
    docs, documentation = connect(origin, clones)
    head = docs.fetch(documentation)
    commit = docs.write(documentation, head, "guide/payments.md", GUIDE.replace("30", "60"), f"Update\n\n{TRAILER}\n")
    assert origin.git("ls-tree", commit, "--", "guide/payments.md").split()[0] == "100755"
