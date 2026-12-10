"""The history replay tool `ariadne replay`.

Requirements checked here:
- eligible commits are the commits on the first-parent history of the tracked branch that change a
  watched file, compared with their first parent; a merged branch counts once, a commit without a
  parent is not eligible; an optional day limits them to commits from that day on;
- stratum A: the commit also changed a Markdown file other than the changelog; stratum B: the rest;
- half of the sample from each stratum; a short stratum is filled by the other; never more than eligible;
  the commits of the sample are in random order, not grouped by stratum;
- the same seed gives the same sample; the sample records the seed and the number of eligible commits
  in each stratum; the sample does not reveal the stratum of a commit, which is
  in a separate mapping;
- documentation versions: the parent for a target in the same repository, the last commit of the
  target's branch up to the time of the commit for another repository; a target without such a
  commit is left out;
- only a replay source can be replayed;
- sending: every commit becomes a trigger of the replay source with its documentation versions;
  a refused trigger stops the sending with an error;
- `ariadne replay select` writes the sample and the strata to two files; `ariadne replay send` asks for
  a token of the replay source without showing it, and stops when none is given.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant import trigger_tokens
from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.cli import main
from ariadne_doc_assistant.configuration import AriadneConfig, load_config
from ariadne_doc_assistant.replay import ReplayError, Sample, select_sample, send_sample
from ariadne_doc_assistant.storage.models import SourceRepository, Trigger
from tests.gitrepo import GitRepo

CONFIG = """
clones_dir: {clones}
sources:
  - name: charts
    url: {source}
    branch: main
    watched_files: [config/*.yaml]
  - name: charts-replay
    url: {source}
    branch: main
    watched_files: [config/*.yaml]
    replay: true
documentation_targets:
  - name: chart-docs
    url: {source}
    branch: main
  - name: handbook
    url: {handbook}
    branch: main
default_team: team-docs
models:
  - name: some-model
"""
DAY = 86400
START = 1_735_689_600  # 2025-01-01 00:00 UTC


class Repos:
    def __init__(self, tmp_path: Path) -> None:
        self.source = GitRepo(tmp_path / "charts")
        self.handbook = GitRepo(tmp_path / "handbook")
        path = tmp_path / "ariadne.yaml"
        path.write_text(CONFIG.format(clones=(tmp_path / "clones").as_posix(), source=self.source.url,
                                      handbook=self.handbook.url), encoding="utf-8")
        self.config_path = path
        self.root = self.source.commit("Start", {"config/values.yaml": "v: 0\n", "README.md": "# Chart\n"}, date=START)
        self.handbook.commit("Handbook", {"guide.md": "# Guide\n"}, date=START)
        self.day = 0

    @property
    def config(self) -> AriadneConfig:
        return load_config(self.config_path)

    def commit(self, files: dict[str, str], repo: GitRepo | None = None) -> str:
        self.day += 1
        return (repo or self.source).commit(f"Day {self.day}", files, date=START + self.day * DAY)

    def value(self, docs: bool = False, extra: dict[str, str] | None = None) -> str:
        files = {"config/values.yaml": f"v: {self.day + 1}\n", **(extra or {})}
        if docs:
            files["README.md"] = f"# Chart\n\nValue {self.day + 1}.\n"
        return self.commit(files)


@pytest.fixture
def repos(tmp_path: Path) -> Repos:
    return Repos(tmp_path)


def chosen(sample: Sample) -> list[str]:
    return [c.version for c in sample.commits]


# --- eligible commits and strata --------------------------------------------------------------


def test_eligible_commits_and_their_strata(repos: Repos) -> None:
    with_docs = repos.value(docs=True)
    without_docs = repos.value()
    changelog_only = repos.value(extra={"CHANGELOG.md": "# Changes\n"})
    repos.commit({"README.md": "# Chart\n\nOnly docs.\n"})
    repos.commit({"templates/a.yaml": "a: 1\n"})

    sample, strata = select_sample(repos.config, "charts-replay", size=10, seed=1)

    assert sorted(chosen(sample)) == sorted([with_docs, without_docs, changelog_only])
    assert repos.root not in chosen(sample)
    assert strata == {with_docs: "A", without_docs: "B", changelog_only: "B"}
    assert sample.eligible == {"A": 1, "B": 2}


def test_a_merged_branch_counts_once(repos: Repos) -> None:
    repos.source.git("checkout", "-q", "-b", "feature")
    first = repos.value()
    second = repos.value(docs=True)
    repos.source.git("checkout", "-q", "main")
    repos.source.git("merge", "-q", "--no-ff", "-m", "Merge feature", "feature", date=START + 30 * DAY)
    merge = repos.source.head()

    sample, strata = select_sample(repos.config, "charts-replay", size=10, seed=1)

    assert chosen(sample) == [merge]
    assert first not in strata and second not in strata
    assert strata == {merge: "A"}


def test_since_limits_the_commits(repos: Repos) -> None:
    repos.value()
    repos.value()
    later = repos.value()

    sample, _ = select_sample(repos.config, "charts-replay", size=10, seed=1, since="2025-01-04")

    assert chosen(sample) == [later]
    assert sample.since == "2025-01-04"


# --- size of the strata ------------------------------------------------------------------------


def test_half_of_the_sample_from_each_stratum(repos: Repos) -> None:
    for i in range(12):
        repos.value(docs=i % 2 == 0)

    sample, strata = select_sample(repos.config, "charts-replay", size=6, seed=7)

    picked = [strata[v] for v in chosen(sample)]
    assert (picked.count("A"), picked.count("B")) == (3, 3)
    assert sample.eligible == {"A": 6, "B": 6}


@pytest.mark.parametrize("short", ["A", "B"])
def test_a_short_stratum_is_filled_by_the_other(repos: Repos, short: str) -> None:
    for i in range(10):
        repos.value(docs=(i == 0) == (short == "A"))

    sample, strata = select_sample(repos.config, "charts-replay", size=6, seed=7)

    picked = [strata[v] for v in chosen(sample)]
    other = "B" if short == "A" else "A"
    assert (picked.count(short), picked.count(other)) == (1, 5)


def test_never_more_than_eligible(repos: Repos) -> None:
    repos.value(docs=True)
    repos.value()

    sample, _ = select_sample(repos.config, "charts-replay", size=40, seed=7)

    assert len(sample.commits) == 2


def test_the_same_seed_gives_the_same_sample(repos: Repos) -> None:
    for i in range(12):
        repos.value(docs=i % 3 == 0)

    first, _ = select_sample(repos.config, "charts-replay", size=6, seed=42)
    again, _ = select_sample(repos.config, "charts-replay", size=6, seed=42)

    assert chosen(first) == chosen(again)
    assert first.seed == 42
    assert Sample.from_json(first.to_json()) == first


def test_the_sample_does_not_reveal_the_stratum(repos: Repos) -> None:
    repos.value(docs=True)
    repos.value()

    sample, strata = select_sample(repos.config, "charts-replay", size=10, seed=1)

    for commit in json.loads(sample.to_json())["commits"]:
        assert set(commit) == {"version", "documentation_versions"}
    assert set(strata.values()) == {"A", "B"}


def test_the_order_of_the_sample_does_not_follow_the_strata(repos: Repos) -> None:
    for i in range(12):
        repos.value(docs=i % 2 == 0)

    orders = set()
    for seed in range(8):
        sample, strata = select_sample(repos.config, "charts-replay", size=6, seed=seed)
        orders.add("".join(strata[v] for v in chosen(sample)))

    assert len(orders) > 1


# --- documentation versions --------------------------------------------------------------------


def test_documentation_versions_are_from_before_the_commit(repos: Repos) -> None:
    parent = repos.value()
    handbook_before = repos.commit({"guide.md": "# Guide\n\nBefore.\n"}, repo=repos.handbook)
    change = repos.value()
    repos.commit({"guide.md": "# Guide\n\nAfter.\n"}, repo=repos.handbook)

    sample, _ = select_sample(repos.config, "charts-replay", size=10, seed=1)

    by_version = {c.version: c.documentation_versions for c in sample.commits}
    assert by_version[change] == {"chart-docs": parent, "handbook": handbook_before}


def test_a_target_without_an_earlier_commit_is_left_out(tmp_path: Path) -> None:
    source, handbook = GitRepo(tmp_path / "charts"), GitRepo(tmp_path / "handbook")
    (tmp_path / "ariadne.yaml").write_text(CONFIG.format(clones=(tmp_path / "clones").as_posix(), source=source.url,
                                                         handbook=handbook.url), encoding="utf-8")
    root = source.commit("Start", {"config/values.yaml": "v: 0\n"}, date=START)
    change = source.commit("Change", {"config/values.yaml": "v: 1\n"}, date=START + DAY)
    handbook.commit("Handbook", {"guide.md": "# Guide\n"}, date=START + 2 * DAY)

    sample, _ = select_sample(load_config(tmp_path / "ariadne.yaml"), "charts-replay", size=10, seed=1)

    assert [(c.version, c.documentation_versions) for c in sample.commits] == [(change, {"chart-docs": root})]


# --- refused selections ------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["charts", "unknown"])
def test_only_a_replay_source_can_be_replayed(repos: Repos, name: str) -> None:
    repos.value()
    with pytest.raises(ReplayError, match=name):
        select_sample(repos.config, name, size=10, seed=1)


# --- sending -----------------------------------------------------------------------------------


def test_every_commit_becomes_a_trigger_of_the_replay_source(repos: Repos, db: sessionmaker[Session]) -> None:
    repos.value(docs=True)
    repos.value()
    sample, _ = select_sample(repos.config, "charts-replay", size=10, seed=1)
    client = TestClient(create_app(repos.config, db))
    with db.begin() as session:
        token = trigger_tokens.create(session, "charts-replay", "replay")

    codes = send_sample(sample, client, token)

    with db() as session:
        triggers = session.scalars(select(Trigger)).all()
        sources = {t.code: session.get(SourceRepository, t.source_repository_id).name for t in triggers}
        stored = {t.version: t.documentation_versions for t in triggers}
    assert sorted(codes) == sorted(sources)
    assert set(sources.values()) == {"charts-replay"}
    assert stored == {c.version: c.documentation_versions for c in sample.commits}


def test_a_refused_trigger_stops_the_sending(repos: Repos, db: sessionmaker[Session]) -> None:
    repos.value()
    repos.value()
    sample, _ = select_sample(repos.config, "charts-replay", size=10, seed=1)
    client = TestClient(create_app(repos.config, db))
    with db.begin() as session:
        trigger_tokens.create(session, "charts-replay", "replay")

    with pytest.raises(ReplayError, match="401"):
        send_sample(sample, client, "wrong-token")

    with db() as session:
        assert session.scalars(select(Trigger)).all() == []


# --- the command line ----------------------------------------------------------------------------


def test_select_writes_the_sample_and_the_strata(repos: Repos, tmp_path: Path) -> None:
    with_docs = repos.value(docs=True)
    without_docs = repos.value()
    out, strata = tmp_path / "sample.json", tmp_path / "strata.json"

    assert main(["--config", str(repos.config_path), "replay", "select", "--source", "charts-replay",
                 "--size", "10", "--seed", "3", "--out", str(out), "--strata", str(strata)]) == 0

    sample = Sample.from_json(out.read_text(encoding="utf-8"))
    assert sorted(chosen(sample)) == sorted([with_docs, without_docs])
    assert sample.seed == 3
    assert json.loads(strata.read_text(encoding="utf-8")) == {with_docs: "A", without_docs: "B"}


def test_send_asks_for_the_token_and_stops_without_one(repos: Repos, tmp_path: Path, monkeypatch, capsys) -> None:
    repos.value()
    sample, _ = select_sample(repos.config, "charts-replay", size=10, seed=1)
    path = tmp_path / "sample.json"
    path.write_text(sample.to_json(), encoding="utf-8")
    prompts = []
    monkeypatch.setattr("getpass.getpass", lambda prompt="": prompts.append(prompt) or "")

    assert main(["--config", str(repos.config_path), "replay", "send", str(path), "--url", "http://127.0.0.1:9"]) == 1

    assert len(prompts) == 1
    assert "charts-replay" in capsys.readouterr().err
