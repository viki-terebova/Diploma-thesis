"""Step 1 in the worker: deciding what a trigger means.

Requirements checked here, with a real Git repository and database:
- the first trigger of a source only records X as its starting version; nothing is processed;
- X equal to L, or older than L, is *already processed*; L does not change;
- X newer than L gives the change L -> X to process; L does not move yet, it moves only together
  with the stored change event in step 3;
- X not reachable from the tracked branch (another branch, unknown commit) is *not on the tracked
  branch*, with the reason; L does not change;
- a rewritten history gives the change L -> X marked as diverged;
- a replay source compares X with its first parent and never uses or changes L;
- an abbreviated X is resolved to the full hash;
- a source removed from the configuration makes the trigger *failed* with the reason;
- a Git server that cannot be reached raises, so that the job is retried, and the trigger stays waiting.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.configuration import AriadneConfig, ModelConfig, SourceConfig
from ariadne_doc_assistant.connectors.git_source import GitError, GitSourceConnector
from ariadne_doc_assistant.storage.enums import TriggerResult
from ariadne_doc_assistant.storage.models import ChangeEvent, SourceRepository, Trigger
from ariadne_doc_assistant.storage.sync import sync_configuration
from ariadne_doc_assistant.workflow.receive import Comparison, receive
from tests.gitrepo import GitRepo


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    return GitRepo(tmp_path / "origin")


@pytest.fixture
def config(tmp_path: Path, repo: GitRepo) -> AriadneConfig:
    common = dict(url=repo.url, branch="main", watched_files=["config/*.yaml"])
    return AriadneConfig(
        clones_dir=tmp_path / "clones",
        sources=[
            SourceConfig(name="payment-config", **common),
            SourceConfig(name="payment-config-replay", replay=True, **common),
        ],
        documentation_targets=[],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
    )


@pytest.fixture
def run(config: AriadneConfig, db: sessionmaker[Session]):
    """Store a trigger for a source and run step 1 on it, in one transaction like the job does."""
    with db.begin() as session:
        sync_configuration(session, config)

    def run_trigger(version: str, source: str = "payment-config") -> tuple[Comparison | None, Trigger]:
        with db.begin() as session:
            row = session.scalars(select(SourceRepository).where(SourceRepository.name == source)).one()
            trigger = Trigger(source_repository_id=row.id, version=version)
            session.add(trigger)
            session.flush()
            comparison = receive(session, trigger.id, config, GitSourceConnector(config.clones_dir))
        with db() as session:
            return comparison, session.get(Trigger, trigger.id)

    return run_trigger


def last_processed(db: sessionmaker[Session], source: str = "payment-config") -> str | None:
    with db() as session:
        return session.scalars(select(SourceRepository.last_processed_version).where(SourceRepository.name == source)).one()


def events(db: sessionmaker[Session]) -> int:
    with db() as session:
        return session.scalar(select(func.count()).select_from(ChangeEvent))


def test_the_first_trigger_records_the_starting_version(repo: GitRepo, run, db) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    comparison, trigger = run(a)
    assert comparison is None
    assert trigger.result == TriggerResult.STARTING_VERSION_RECORDED
    assert last_processed(db) == a
    assert events(db) == 0


def test_the_same_or_an_older_version_is_already_processed(repo: GitRepo, run, db) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    b = repo.commit("B", {"config/payment.yaml": "a: 2\n"})
    run(b)
    for version in (b, a):
        comparison, trigger = run(version)
        assert comparison is None
        assert trigger.result == TriggerResult.ALREADY_PROCESSED
        assert trigger.change_event_id is None
    assert last_processed(db) == b


def test_a_newer_version_gives_the_change_to_process(repo: GitRepo, run, db) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    run(a)
    repo.commit("B", {"config/payment.yaml": "a: 2\n"})
    c = repo.commit("C", {"config/payment.yaml": "a: 3\n"})
    comparison, trigger = run(c)  # a lost trigger for B is covered
    assert comparison == Comparison(before=a, after=c, diverged=False, replay=False)
    assert trigger.result == TriggerResult.WAITING  # finished in step 3, together with the event
    assert last_processed(db) == a  # L moves only with the stored event


def test_an_abbreviated_version_is_resolved(repo: GitRepo, run) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    run(a)
    b = repo.commit("B", {"config/payment.yaml": "a: 2\n"})
    comparison, _ = run(b[:10])
    assert comparison.after == b


@pytest.mark.parametrize("kind", ["other-branch", "unknown-commit"])
def test_a_version_not_on_the_tracked_branch_is_refused(repo: GitRepo, run, db, kind: str) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    run(a)
    if kind == "other-branch":
        repo.checkout("-b", "feature")
        version = repo.commit("F", {"config/payment.yaml": "a: 99\n"})
        repo.checkout("main")
    else:
        version = "0123456789abcdef0123456789abcdef01234567"
    comparison, trigger = run(version)
    assert comparison is None
    assert trigger.result == TriggerResult.NOT_ON_TRACKED_BRANCH
    assert "main" in trigger.reason
    assert last_processed(db) == a


def test_a_first_trigger_not_on_the_branch_records_nothing(repo: GitRepo, run, db) -> None:
    repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    repo.checkout("-b", "feature")
    feature = repo.commit("F", {"config/payment.yaml": "a: 99\n"})
    comparison, trigger = run(feature)
    assert trigger.result == TriggerResult.NOT_ON_TRACKED_BRANCH
    assert last_processed(db) is None


def test_a_rewritten_history_is_marked_as_diverged(repo: GitRepo, run) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    b = repo.commit("B", {"config/payment.yaml": "a: 2\n"})
    run(b)
    repo.reset_hard(a)
    c = repo.commit("C", {"config/payment.yaml": "a: 3\n"})  # force push replaces B with C
    comparison, _ = run(c)
    assert comparison == Comparison(before=b, after=c, diverged=True, replay=False)


def test_a_replay_compares_with_the_first_parent_and_ignores_l(repo: GitRepo, run, db) -> None:
    repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    b = repo.commit("B", {"config/payment.yaml": "a: 2\n"})
    c = repo.commit("C", {"config/payment.yaml": "a: 3\n"})
    d = repo.commit("D", {"config/payment.yaml": "a: 4\n"})
    # Sampled commits, not consecutive ones: each is compared with its own parent.
    comparison, trigger = run(d, source="payment-config-replay")
    assert comparison == Comparison(before=c, after=d, diverged=False, replay=True)
    comparison, _ = run(b, source="payment-config-replay")  # an older commit after a newer one
    assert comparison.before == repo.git("rev-parse", f"{b}^")
    assert trigger.result == TriggerResult.WAITING
    assert last_processed(db, "payment-config-replay") is None  # L is neither used nor changed


def test_a_replayed_root_commit_fails_with_the_reason(repo: GitRepo, run) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    comparison, trigger = run(a, source="payment-config-replay")
    assert comparison is None
    assert trigger.result == TriggerResult.FAILED
    assert "parent" in trigger.reason


def test_a_source_removed_from_the_configuration_fails_the_trigger(repo: GitRepo, config, db) -> None:
    a = repo.commit("A", {"config/payment.yaml": "a: 1\n"})
    with db.begin() as session:
        sync_configuration(session, config)
        removed = SourceRepository(name="old-source", tracked_branch="main")
        session.add(removed)
        session.flush()
        trigger = Trigger(source_repository_id=removed.id, version=a)
        session.add(trigger)
        session.flush()
        assert receive(session, trigger.id, config, GitSourceConnector(config.clones_dir)) is None
        assert trigger.result == TriggerResult.FAILED
        assert "old-source" in trigger.reason


def test_an_unreachable_git_server_raises_and_the_trigger_waits(tmp_path: Path, config, db) -> None:
    broken = config.model_copy(
        update={"sources": [config.sources[0].model_copy(update={"url": str(tmp_path / "missing")})]}
    )
    with db.begin() as session:
        sync_configuration(session, broken)
    with db() as session:
        row = session.scalars(select(SourceRepository).where(SourceRepository.name == "payment-config")).one()
        trigger = Trigger(source_repository_id=row.id, version="0123456789abcdef0123456789abcdef01234567")
        session.add(trigger)
        session.commit()
        with pytest.raises(GitError):
            receive(session, trigger.id, broken, GitSourceConnector(broken.clones_dir))
        session.rollback()
        assert session.get(Trigger, trigger.id).result == TriggerResult.WAITING
