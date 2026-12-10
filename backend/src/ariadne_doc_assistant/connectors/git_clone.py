"""The worker's own partial clone of one Git repository, shared by the source and documentation connectors.

Files are read from Git objects at a given version, without a checkout. Every version passed in is
checked to be a commit hash before git is called, so that it can never be read as an option or a
revision expression.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

_HASH = re.compile(r"^[0-9a-f]{7,64}$")
_GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C"}

# The only variables git gets from the environment; names are compared in upper case.
_PASSED_ENV = frozenset({
    "PATH", "HOME", "TMPDIR", "TEMP", "TMP",
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "GIT_SSL_CAINFO",
})


def _git_environment() -> dict[str, str]:
    passed = {name: value for name, value in os.environ.items() if name.upper() in _PASSED_ENV}
    return {**passed, **_GIT_ENV}


class GitError(Exception):
    """A git command failed, e.g. the repository cannot be reached."""


class InvalidVersion(ValueError):
    """The version is not a commit hash."""


def check_version(version: str) -> str:
    """A commit hash in lowercase, or InvalidVersion."""
    normalized = version.strip().lower() if isinstance(version, str) else ""
    if not _HASH.match(normalized):
        raise InvalidVersion(f"not a commit hash: {version!r}")
    return normalized


class GitClone:
    def __init__(self, name: str, url: str, branch: str, clone_dir: Path, git_token_env: str | None) -> None:
        if git_token_env:
            # The core uses local repositories and public clones only.
            raise NotImplementedError("authenticated Git remotes are not supported yet")
        self.name = name
        self.url = url
        self.branch = branch
        self.clone_dir = clone_dir
        self._remote_branch = f"refs/remotes/origin/{branch}"

    def _git(self, *args: str, cwd: Path | None = None, check: bool = True, stdin: str | None = None,
             env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd or self.clone_dir,
            env={**_git_environment(), **(env or {})},
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if check and result.returncode != 0:
            raise GitError(f"git {args[0]} failed for {self.name}: {result.stderr.strip()}")
        return result

    def _fetch(self) -> None:
        """Clone the repository on first use, otherwise fetch the tracked branch (a force push included)."""
        if not (self.clone_dir / ".git").exists() and not (self.clone_dir / "HEAD").exists():
            self.clone_dir.parent.mkdir(parents=True, exist_ok=True)
            self._git(
                "clone", "--quiet", "--no-checkout", "--filter=blob:none", "--single-branch",
                "--branch", self.branch, "--", self.url, str(self.clone_dir),
                cwd=self.clone_dir.parent,
            )
            return
        self._git("fetch", "--quiet", "--prune", "origin", f"+refs/heads/{self.branch}:{self._remote_branch}")

    def _head(self) -> str:
        return self._git("rev-parse", "--verify", "--quiet", f"{self._remote_branch}^{{commit}}").stdout.strip()

    def _is_ancestor(self, older: str, newer: str) -> bool:
        result = self._git("merge-base", "--is-ancestor", older, newer, check=False)
        if result.returncode not in (0, 1):
            raise GitError(f"cannot compare {older} and {newer}: {result.stderr.strip()}")
        return result.returncode == 0

    def _exists(self, version: str) -> bool:
        return self._git("cat-file", "-e", f"{version}^{{commit}}", check=False).returncode == 0

    def _has_file(self, version: str, path: str) -> bool:
        return self._git("cat-file", "-e", f"{version}:{path}", check=False).returncode == 0

    def _diff_paths(self, old: str, new: str) -> list[str]:
        output = self._git("diff", "--name-only", "--no-renames", "-z", old, new, "--").stdout
        return [p for p in output.split("\0") if p]

    def _tree_paths(self, version: str) -> list[str]:
        listing = self._git("ls-tree", "-r", "-z", "--name-only", version).stdout
        return [p for p in listing.split("\0") if p]

    def _show(self, version: str, path: str) -> str:
        return self._git("show", f"{version}:{path}").stdout

    def resolve(self, version: str) -> str:
        """The full hash of a commit."""
        version = check_version(version)
        result = self._git("rev-parse", "--verify", "--quiet", f"{version}^{{commit}}", check=False)
        if result.returncode != 0:
            raise GitError(f"unknown commit {version} in {self.name}")
        return result.stdout.strip()
