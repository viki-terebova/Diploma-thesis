"""Source connector for Git.

Requirements checked here, on real repositories:
- the connector works on its own local clone and sees changes after a fetch, including a force push;
- a version is "on the tracked branch" only if it is reachable from it; a commit of another branch
  or an unknown commit is not;
- the relation of two versions: same, ancestor, descendant, diverged;
- the first parent of a commit (replay);
- only watched files are read and reported as changed; `.env` files never, even if a pattern matches;
- `*` stays inside one directory, `**` crosses directories;
- the catalog `.ariadne/catalog.yaml` is always readable;
- the change description is the messages of the commits between two versions;
- a version that is not a commit hash is refused before git is called, so that it cannot be read
  as an option of git;
- git gets only the environment it needs (an allow-list): never Ariadne's secrets or any other
  variable, and never variables such as GIT_DIR that would make it work on another repository;
  proxy and certificate settings are passed, so that remote repositories stay reachable.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ariadne_doc_assistant.configuration import SourceConfig
from ariadne_doc_assistant.connectors.git_source import GitError, GitSourceConnector, InvalidVersion, Relation
from ariadne_doc_assistant.connectors.paths import is_watched
from tests.gitrepo import GitRepo


def source_config(repo: GitRepo, watched: list[str] | None = None) -> SourceConfig:
    return SourceConfig(
        name="payment-config",
        url=repo.url,
        branch="main",
        watched_files=watched or ["config/*.yaml"],
    )


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    return GitRepo(tmp_path / "origin")


@pytest.fixture
def clones(tmp_path: Path) -> Path:
    return tmp_path / "clones"


def connect(repo: GitRepo, clones: Path, watched: list[str] | None = None) -> tuple[GitSourceConnector, SourceConfig]:
    sources, repository = GitSourceConnector(clones), source_config(repo, watched)
    sources.fetch(repository)
    return sources, repository


# --- matching of watched files --------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "pattern", "expected"),
    [
        ("config/payment.yaml", "config/*.yaml", True),
        ("config/sub/payment.yaml", "config/*.yaml", False),  # * stays in one directory
        ("other/config/payment.yaml", "config/*.yaml", False),  # anchored at the root
        ("config/sub/payment.yaml", "config/**/*.yaml", True),
        ("config/payment.yaml", "config/**/*.yaml", True),  # ** may be empty
        ("charts/a/values.yaml", "**/values.yaml", True),
        ("values.yaml", "**/values.yaml", True),
        ("config/payment.json", "config/*.yaml", False),
        ("config/.env", "config/*", False),  # .env is never watched
        ("config/.env.production", "config/*", False),
        ("config/sub/.env", "**", False),
    ],
)
def test_watched_file_patterns(path: str, pattern: str, expected: bool) -> None:
    assert is_watched(path, [pattern]) is expected


# --- clone, fetch, branch ----------------------------------------------------------------


def test_the_connector_works_on_its_own_clone(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"config/payment.yaml": "payment:\n  timeout_seconds: 30\n"})
    sources, repository = connect(repo, clones)
    assert (clones / "payment-config").is_dir()
    assert sources.on_branch(repository, a)


def test_a_new_commit_is_seen_only_after_a_fetch(repo: GitRepo, clones: Path) -> None:
    repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    sources, repository = connect(repo, clones)
    b = repo.commit("B", {"config/payment.yaml": "a: 2\n"})
    assert not sources.on_branch(repository, b)
    sources.fetch(repository)
    assert sources.on_branch(repository, b)


def test_a_commit_of_another_branch_is_not_on_the_tracked_branch(repo: GitRepo, clones: Path) -> None:
    repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    repo.checkout("-b", "feature")
    feature = repo.commit("F", {"config/payment.yaml": "a: 99\n"})
    repo.checkout("main")
    sources, repository = connect(repo, clones)
    assert not sources.on_branch(repository, feature)


def test_an_unknown_commit_is_not_on_the_tracked_branch(repo: GitRepo, clones: Path) -> None:
    repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    sources, repository = connect(repo, clones)
    assert not sources.on_branch(repository, "0123456789abcdef0123456789abcdef01234567")


def test_fetch_follows_a_force_push(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    b = repo.commit("B", {"config/payment.yaml": "a: 2\n"})
    sources, repository = connect(repo, clones)
    repo.reset_hard(a)
    c = repo.commit("C", {"config/payment.yaml": "a: 3\n"})
    sources.fetch(repository)
    assert sources.on_branch(repository, c)
    assert not sources.on_branch(repository, b)  # no longer reachable from the branch
    assert sources.relation(repository, b, c) is Relation.DIVERGED  # the old commit is still readable in the clone


def test_fetch_of_an_unreachable_repository_raises(tmp_path: Path, clones: Path) -> None:
    missing = GitRepo.__new__(GitRepo)
    missing.path = tmp_path / "does-not-exist"
    with pytest.raises(GitError):
        GitSourceConnector(clones).fetch(source_config(missing))


# --- relation of versions and first parent -------------------------------------


def test_relation_of_two_versions(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    b = repo.commit("B", {"config/payment.yaml": "a: 2\n"})
    repo.checkout("-b", "other", a)
    other = repo.commit("O", {"config/other.yaml": "o: 1\n"})  # another file, so the merge has no conflict
    repo.checkout("main")
    repo.git("merge", "-q", "--no-ff", "-m", "merge other", "other")
    sources, repository = connect(repo, clones)
    assert sources.relation(repository, b, b) is Relation.SAME
    assert sources.relation(repository, b, a) is Relation.ANCESTOR  # the new version is older
    assert sources.relation(repository, a, b) is Relation.DESCENDANT  # the new version is newer
    assert sources.relation(repository, b, other) is Relation.DIVERGED
    assert sources.relation(repository, a[:12], b) is Relation.DESCENDANT  # abbreviated hashes are resolved


def test_first_parent(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    b = repo.commit("B", {"config/payment.yaml": "a: 2\n"})
    repo.checkout("-b", "other", a)
    repo.commit("O", {"config/other.yaml": "o: 1\n"})  # another file, so the merge has no conflict
    repo.checkout("main")
    repo.git("merge", "-q", "--no-ff", "-m", "merge other", "other")
    merge = repo.head()
    sources, repository = connect(repo, clones)
    assert sources.first_parent(repository, b) == a
    assert sources.first_parent(repository, merge) == b  # the first parent is the tracked branch
    assert sources.first_parent(repository, a) is None  # the root commit


def test_resolve_returns_the_full_hash(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    sources, repository = connect(repo, clones)
    assert sources.resolve(repository, a[:10]) == a
    with pytest.raises(GitError):
        sources.resolve(repository, "0123456789abcdef0123456789abcdef01234567")


# --- reading files and the change description -----------------------------


def test_only_watched_files_are_read_and_never_env_files(repo: GitRepo, clones: Path) -> None:
    a = repo.commit(
        "A",
        {
            "config/payment.yaml": "payment:\n  timeout_seconds: 30\n",
            "config/shipping.yaml": "shipping: {}\n",
            "config/.env": "DB_PASSWORD=secret\n",
            "config/sub/deep.yaml": "deep: 1\n",
            "src/app.py": "print('hi')\n",
        },
    )
    sources, repository = connect(repo, clones, ["config/*", "config/*.yaml"])
    files = sources.read_watched_files(repository, a)
    assert files == {
        "config/payment.yaml": "payment:\n  timeout_seconds: 30\n",
        "config/shipping.yaml": "shipping: {}\n",
    }


def test_watched_files_are_read_at_the_given_version(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    b = repo.commit("B", {"config/payment.yaml": "a: 2\n", "config/new.yaml": "n: 1\n"})
    sources, repository = connect(repo, clones)
    assert sources.read_watched_files(repository, a) == {"config/payment.yaml": "a: 1\n"}
    assert sources.read_watched_files(repository, b) == {"config/payment.yaml": "a: 2\n", "config/new.yaml": "n: 1\n"}


def test_changed_files_lists_only_watched_files(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n", "config/old.yaml": "o: 1\n", "README.md": "x\n"})
    repo.commit("B", {"config/payment.yaml": "a: 2\n", "README.md": "y\n"})
    c = repo.commit("C", {"config/old.yaml": None, "config/new.yaml": "n\n", "config/.env": "S=1\n"})
    sources, repository = connect(repo, clones)
    assert sources.changed_files(repository, a, c) == ["config/new.yaml", "config/old.yaml", "config/payment.yaml"]
    assert sources.changed_files(repository, c, c) == []


def test_the_history_of_one_file_newest_first(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    repo.commit("B", {"README.md": "x\n"})  # does not touch the file
    c = repo.commit("C", {"config/payment.yaml": "a: [\n"})
    d = repo.commit("D", {"config/payment.yaml": "a: 3\n"})
    sources, repository = connect(repo, clones)
    assert sources.file_history(repository, d, "config/payment.yaml", limit=10) == [d, c, a]
    assert sources.file_history(repository, c, "config/payment.yaml", limit=10) == [c, a]
    assert sources.file_history(repository, d, "config/payment.yaml", limit=2) == [d, c]
    assert sources.file_history(repository, d, "config/missing.yaml", limit=10) == []


def test_read_one_file_at_a_version(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n", "config/.env": "S=1\n", "src/app.py": "x\n"})
    b = repo.commit("B", {"config/payment.yaml": None, "config/other.yaml": "o: 1\n"})
    sources, repository = connect(repo, clones, ["config/*", "config/*.yaml"])
    assert sources.read_file(repository, a, "config/payment.yaml") == "a: 1\n"
    assert sources.read_file(repository, b, "config/payment.yaml") is None  # deleted
    assert sources.read_file(repository, a, "config/.env") is None  # never read
    assert sources.read_file(repository, a, "src/app.py") is None  # not watched


def test_the_catalog_is_always_readable(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    b = repo.commit("B", {".ariadne/catalog.yaml": "team: team-a\n"})
    sources, repository = connect(repo, clones)  # the catalog is not among the watched files
    assert sources.read_catalog(repository, a) is None
    assert sources.read_catalog(repository, b) == "team: team-a\n"


def test_the_change_description_is_the_messages_between_two_versions(repo: GitRepo, clones: Path) -> None:
    a = repo.commit("A: start", {"config/payment.yaml": "a: 1\n"})
    repo.commit("Raise the payment limit\n\nCustomers asked for more time.", {"config/payment.yaml": "a: 2\n"})
    c = repo.commit("Fix a typo", {"config/payment.yaml": "a: 3\n"})
    sources, repository = connect(repo, clones)
    description = sources.change_description(repository, a, c)
    assert "Raise the payment limit" in description
    assert "Customers asked for more time." in description
    assert "Fix a typo" in description
    assert "A: start" not in description  # the last processed version itself is not part of the change
    assert description.index("Raise the payment limit") < description.index("Fix a typo")  # oldest first


# --- refusing versions that are not commit hashes ----------------------------------------------


@pytest.mark.parametrize("version", ["--upload-pack=touch /tmp/x", "HEAD", "main", "abc", "g123456", "", "a" * 65])
def test_a_version_that_is_not_a_commit_hash_is_refused(repo: GitRepo, clones: Path, version: str) -> None:
    repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    sources, repository = connect(repo, clones)
    with pytest.raises(InvalidVersion):
        sources.on_branch(repository, version)
    with pytest.raises(InvalidVersion):
        sources.read_watched_files(repository, version)


# --- the environment of git -------------------------------------------------------------------

SECRETS = {
    "ARIADNE_DATABASE_PASSWORD": "db-secret-value",
    "ARIADNE_MODEL_API_KEY": "model-secret-value",
    "TRIGGER_TOKEN_PAYMENT": "trigger-secret-value",
    "SOME_OTHER_TOKEN": "other-secret-value",
}


def test_git_gets_only_the_environment_it_needs(repo: GitRepo, clones: Path, tmp_path: Path, monkeypatch) -> None:
    import subprocess

    from ariadne_doc_assistant.connectors import git_clone

    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example.com:3128")
    monkeypatch.setenv("NO_PROXY", "localhost")
    monkeypatch.setenv("GIT_SSL_CAINFO", str(tmp_path / "ca.pem"))
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "another-repository"))  # would make git use another repository
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path))

    seen: list[dict[str, str]] = []
    real_run = subprocess.run

    def recording_run(*args, **kwargs):
        seen.append(dict(kwargs["env"]))
        return real_run(*args, **kwargs)

    monkeypatch.setattr(git_clone.subprocess, "run", recording_run)

    with monkeypatch.context() as clean:  # the test repository is created without the redirecting variables
        clean.delenv("GIT_DIR")
        clean.delenv("GIT_WORK_TREE")
        clean.delenv("GIT_SSL_CAINFO")
        a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    seen.clear()

    sources, repository = connect(repo, clones)  # still works: GIT_DIR and GIT_WORK_TREE did not reach git
    assert sources.on_branch(repository, a)
    assert sources.read_file(repository, a, "config/payment.yaml") == "a: 1\n"

    assert seen, "git was not called through subprocess.run"
    for env in seen:
        upper = {k.upper(): v for k, v in env.items()}
        for name, value in SECRETS.items():
            assert name not in upper
            assert value not in env.values()
        assert "GIT_DIR" not in upper and "GIT_WORK_TREE" not in upper
        assert "PATH" in upper  # git must find its helpers
        assert upper["HTTPS_PROXY"] == "http://proxy.example.com:3128"
        assert upper["NO_PROXY"] == "localhost"
        assert upper["GIT_SSL_CAINFO"] == str(tmp_path / "ca.pem")
        assert upper["GIT_TERMINAL_PROMPT"] == "0"  # never waits for a password
        assert upper["GIT_CONFIG_NOSYSTEM"] == "1"
