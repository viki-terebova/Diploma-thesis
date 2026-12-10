"""Small real Git repositories for tests, built with the git command line."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

_ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
}


class GitRepo:
    """A repository whose history the test writes commit by commit."""

    def __init__(self, path: Path, branch: str = "main") -> None:
        self.path = path
        path.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", branch)

    def git(self, *args: str, date: int | None = None) -> str:
        """Run git; `date` (Unix seconds) sets the author and committer time of a new commit."""
        dates = {} if date is None else {"GIT_AUTHOR_DATE": f"{date} +0000", "GIT_COMMITTER_DATE": f"{date} +0000"}
        result = subprocess.run(
            ["git", *args], cwd=self.path, env={**os.environ, **_ENV, **dates}, capture_output=True, text=True, check=True
        )
        return result.stdout.strip()

    def commit(self, message: str, files: dict[str, str | None], date: int | None = None) -> str:
        """Write (or, with None, delete) files and commit them; return the commit hash."""
        for name, content in files.items():
            file = self.path / name
            if content is None:
                self.git("rm", "-q", "--", name)
            else:
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(content, encoding="utf-8", newline="\n")
                self.git("add", "--", name)
        self.git("commit", "-q", "--allow-empty", "-m", message, date=date)
        return self.head()

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def checkout(self, *args: str) -> None:
        self.git("checkout", "-q", *args)

    def reset_hard(self, version: str) -> None:
        self.git("reset", "-q", "--hard", version)

    @property
    def url(self) -> str:
        return str(self.path)
