"""History replay: choose past commits of a source and send them to its replay source."""

from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone

import httpx

from ariadne_doc_assistant.configuration import AriadneConfig, SourceConfig, TargetConfig
from ariadne_doc_assistant.connectors.git_clone import GitClone
from ariadne_doc_assistant.connectors.paths import is_watched

STRATUM_DOCS = "A"
STRATUM_OTHER = "B"
_CHANGELOG_PREFIXES = ("changelog", "release_notes")


class ReplayError(Exception):
    """The sample cannot be selected or sent."""


@dataclass(frozen=True)
class ReplayCommit:
    version: str
    documentation_versions: dict[str, str]


@dataclass(frozen=True)
class Sample:
    source: str
    seed: int
    since: str | None
    eligible: dict[str, int]
    commits: list[ReplayCommit] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2) + "\n"

    @classmethod
    def from_json(cls, text: str) -> Sample:
        data = json.loads(text)
        return cls(
            source=data["source"],
            seed=data["seed"],
            since=data["since"],
            eligible=data["eligible"],
            commits=[ReplayCommit(c["version"], c["documentation_versions"]) for c in data["commits"]],
        )


@dataclass(frozen=True)
class _Commit:
    version: str
    parent: str
    time: int
    paths: list[str]


def _is_documentation(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    return name.endswith(".md") and not name.startswith(_CHANGELOG_PREFIXES)


def _clone(config: AriadneConfig, repository: SourceConfig | TargetConfig) -> GitClone:
    clone = GitClone(repository.name, repository.url, repository.branch, config.clones_dir / repository.name,
                     repository.git_token_env)
    clone._fetch()
    return clone


def _first_parent_history(clone: GitClone) -> list[_Commit]:
    output = clone._git(
        "-c", "core.quotePath=false", "log", "--first-parent", "--diff-merges=first-parent", "--name-only",
        "--format=%x01%H %ct %P", clone._remote_branch, "--",
    ).stdout
    commits = []
    for block in output.split("\x01")[1:]:
        header, _, names = block.partition("\n")
        version, time, *parents = header.split()
        if parents:
            commits.append(_Commit(version, parents[0], int(time), [n for n in names.splitlines() if n]))
    return commits


def _last_before(clone: GitClone, time: int) -> str | None:
    output = clone._git("rev-list", "-1", "--first-parent", f"--before={time} +0000", clone._remote_branch).stdout
    return output.strip() or None


def _take(a: list[str], b: list[str], size: int, rng: random.Random) -> list[str]:
    take_a = min(len(a), max(size - len(b), size - size // 2))
    take_b = min(len(b), size - take_a)
    chosen = rng.sample(a, take_a) + rng.sample(b, take_b)
    rng.shuffle(chosen)
    return chosen


def select_sample(config: AriadneConfig, source_name: str, size: int, seed: int,
                  since: str | None = None) -> tuple[Sample, dict[str, str]]:
    """The sample of a replay source and, separately, the stratum of each chosen commit."""
    source = config.source(source_name)
    if source is None or not source.replay:
        raise ReplayError(f"{source_name} is not a configured replay source")
    start = None
    if since is not None:
        start = int(datetime.combine(date.fromisoformat(since), datetime.min.time(), timezone.utc).timestamp())

    clone = _clone(config, source)
    eligible = [c for c in _first_parent_history(clone)
                if any(is_watched(p, source.watched_files) for p in c.paths) and (start is None or c.time >= start)]
    strata = {c.version: STRATUM_DOCS if any(_is_documentation(p) for p in c.paths) else STRATUM_OTHER for c in eligible}
    a = [c.version for c in eligible if strata[c.version] == STRATUM_DOCS]
    b = [c.version for c in eligible if strata[c.version] == STRATUM_OTHER]
    chosen = _take(a, b, size, random.Random(seed))

    others = {t.name: _clone(config, t) for t in config.documentation_targets if t.url != source.url}
    by_version = {c.version: c for c in eligible}
    commits = []
    for version in chosen:
        commit = by_version[version]
        versions = {}
        for target in config.documentation_targets:
            found = commit.parent if target.name not in others else _last_before(others[target.name], commit.time)
            if found is not None:
                versions[target.name] = found
        commits.append(ReplayCommit(version, versions))

    sample = Sample(source.name, seed, since, {STRATUM_DOCS: len(a), STRATUM_OTHER: len(b)}, commits)
    return sample, {version: strata[version] for version in chosen}


def send_sample(sample: Sample, client: httpx.Client, token: str) -> list[str]:
    """Send each commit as a trigger of the replay source; return the trigger codes."""
    codes = []
    for commit in sample.commits:
        response = client.post(
            "/api/triggers",
            json={"repository": sample.source, "version": commit.version,
                  "documentation_versions": commit.documentation_versions},
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.status_code != 202:
            raise ReplayError(f"trigger for {commit.version} refused: {response.status_code} {response.text}")
        codes.append(response.json()["trigger_code"])
    return codes
