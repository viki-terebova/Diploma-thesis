"""Trigger API and the sync of the configuration.

Requirements checked here:
- `POST /api/triggers` with a token of the source stores the trigger and creates the job
  *process trigger* with the source as its serial key, and answers 202 with both identifiers;
- any of the tokens of a source is accepted, and the accepted one records its last use;
- every call is stored, also a duplicate; deciding about duplicates is the worker's job;
- a missing, wrong, or revoked token, or a token of another source, is 401; an unknown repository is 404;
  nothing is stored then;
- the version must be a commit hash (400); the body has no unknown fields (400), e.g. the field
  `deployed_to` is refused in the core;
- a replay source requires `documentation_versions` for configured targets; other sources refuse them;
- errors have the form {"error", "message"};
- the backend starts without any token in its environment; the tokens are in the database;
- the sources and targets of the configuration file get their database rows; removed ones keep theirs.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant import trigger_tokens
from ariadne_doc_assistant.configuration import AriadneConfig, load_config
from ariadne_doc_assistant.storage.enums import JobState, JobType, TriggerResult
from ariadne_doc_assistant.storage.models import DocumentationTarget, Job, SourceRepository, Trigger
from ariadne_doc_assistant.storage.sync import sync_configuration

CONFIG = """
clones_dir: {clones}
sources:
  - name: payment-config
    url: https://git.example.com/team-a/payment-config.git
    branch: main
    watched_files: [config/*.yaml]
  - name: payment-config-replay
    url: https://git.example.com/team-a/payment-config.git
    branch: main
    watched_files: [config/*.yaml]
    replay: true
documentation_targets:
  - name: customer-docs
    url: https://git.example.com/team-b/customer-docs.git
    branch: main
default_team: team-docs
models:
  - name: some-model
limits:
  job_max_attempts: 4
"""
SHA = "d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3"
DOC_SHA = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"


@pytest.fixture
def config(tmp_path: Path) -> AriadneConfig:
    path = tmp_path / "ariadne.yaml"
    path.write_text(CONFIG.format(clones=(tmp_path / "clones").as_posix()), encoding="utf-8")
    return load_config(path)


@pytest.fixture
def client(config: AriadneConfig, db: sessionmaker[Session]) -> TestClient:
    return TestClient(create_app(config, db))


@pytest.fixture
def tokens(client: TestClient, db: sessionmaker[Session]) -> dict[str, str]:
    with db.begin() as session:
        return {"payment": trigger_tokens.create(session, "payment-config", "ci"),
                "replay": trigger_tokens.create(session, "payment-config-replay", "ci")}


def post(client: TestClient, body: dict, token: str | None):
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    return client.post("/api/triggers", json=body, headers=headers)


def count(db: sessionmaker[Session], model: type) -> int:
    with db() as session:
        return session.scalar(select(func.count()).select_from(model))


# --- accepted triggers ---------------------------------------------------------------------


def test_a_trigger_is_stored_and_a_job_is_created(
    client: TestClient, db: sessionmaker[Session], tokens: dict[str, str]
) -> None:
    response = post(client, {"repository": "payment-config", "version": SHA}, tokens["payment"])
    assert response.status_code == 202
    body = response.json()
    assert set(body) == {"trigger_id", "trigger_code", "job_id", "job_code"}
    with db() as session:
        trigger = session.get(Trigger, uuid.UUID(body["trigger_id"]))
        job = session.get(Job, uuid.UUID(body["job_id"]))
        assert (trigger.code, job.code) == (body["trigger_code"], body["job_code"])
        source = session.get(SourceRepository, trigger.source_repository_id)
        assert source.name == "payment-config"
        assert trigger.version == SHA
        assert trigger.result == TriggerResult.WAITING
        assert trigger.change_event_id is None
        assert trigger.documentation_versions is None
        assert job.type == JobType.PROCESS_TRIGGER
        assert job.state == JobState.WAITING
        assert job.payload == {"trigger_id": str(trigger.id)}
        assert job.serial_key == "source:payment-config"
        assert job.max_attempts == 4  # limits.job_max_attempts


def test_an_uppercase_hash_is_stored_in_lowercase(
    client: TestClient, db: sessionmaker[Session], tokens: dict[str, str]
) -> None:
    response = post(client, {"repository": "payment-config", "version": SHA.upper()}, tokens["payment"])
    assert response.status_code == 202
    with db() as session:
        assert session.get(Trigger, uuid.UUID(response.json()["trigger_id"])).version == SHA


def test_a_duplicate_is_stored_as_well(client: TestClient, db: sessionmaker[Session], tokens: dict[str, str]) -> None:
    for _ in range(2):
        assert post(client, {"repository": "payment-config", "version": SHA}, tokens["payment"]).status_code == 202
    assert count(db, Trigger) == 2
    assert count(db, Job) == 2


def test_a_replay_trigger_carries_the_documentation_versions(
    client: TestClient, db: sessionmaker[Session], tokens: dict[str, str]
) -> None:
    body = {"repository": "payment-config-replay", "version": SHA, "documentation_versions": {"customer-docs": DOC_SHA}}
    response = post(client, body, tokens["replay"])
    assert response.status_code == 202
    with db() as session:
        trigger = session.get(Trigger, uuid.UUID(response.json()["trigger_id"]))
        assert trigger.documentation_versions == {"customer-docs": DOC_SHA}
        assert session.get(Job, uuid.UUID(response.json()["job_id"])).serial_key == "source:payment-config-replay"


def test_any_token_of_the_source_is_accepted_and_records_its_last_use(
    client: TestClient, db: sessionmaker[Session], tokens: dict[str, str]
) -> None:
    with db.begin() as session:
        laptop = trigger_tokens.create(session, "payment-config", "laptop")
    assert post(client, {"repository": "payment-config", "version": SHA}, laptop).status_code == 202
    with db() as session:
        used = {t.name: t.last_used_at for t in trigger_tokens.list_tokens(session, "payment-config")}
    assert used["laptop"] is not None
    assert used["ci"] is None


# --- refused triggers: nothing is stored ------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "token", "status", "error"),
    [
        ({"repository": "payment-config", "version": SHA}, None, 401, "unauthorized"),
        ({"repository": "payment-config", "version": SHA}, "wrong", 401, "unauthorized"),
        ({"repository": "payment-config", "version": SHA}, "replay", 401, "unauthorized"),
        ({"repository": "unknown-repo", "version": SHA}, "payment", 404, "unknown_repository"),
        ({"repository": "payment-config", "version": "main"}, "payment", 400, "invalid_request"),
        ({"repository": "payment-config", "version": "--upload-pack=x"}, "payment", 400, "invalid_request"),
        ({"repository": "payment-config"}, "payment", 400, "invalid_request"),
        ({"repository": "payment-config", "version": SHA, "deployed_to": "production"}, "payment", 400,
         "invalid_request"),
        ({"repository": "payment-config", "version": SHA, "documentation_versions": {"customer-docs": DOC_SHA}},
         "payment", 400, "invalid_request"),
        ({"repository": "payment-config-replay", "version": SHA}, "replay", 400, "invalid_request"),
        ({"repository": "payment-config-replay", "version": SHA, "documentation_versions": {"other-docs": DOC_SHA}},
         "replay", 400, "invalid_request"),
        ({"repository": "payment-config-replay", "version": SHA, "documentation_versions": {"customer-docs": "x"}},
         "replay", 400, "invalid_request"),
    ],
    ids=["no-token", "wrong-token", "token-of-another-source", "unknown-repository", "branch-name",
         "option-injection", "missing-version", "group-2-field", "doc-versions-for-live-source",
         "replay-without-doc-versions", "replay-unknown-target", "replay-bad-doc-version"],
)
def test_refused_triggers_store_nothing(
    client: TestClient, db: sessionmaker[Session], tokens: dict[str, str], body: dict, token: str | None,
    status: int, error: str
) -> None:
    response = post(client, body, tokens.get(token, token))
    assert response.status_code == status
    assert set(response.json()) == {"error", "message"}
    assert response.json()["error"] == error
    assert response.json()["message"]
    assert count(db, Trigger) == 0
    assert count(db, Job) == 0


def test_a_revoked_token_is_refused(client: TestClient, db: sessionmaker[Session], tokens: dict[str, str]) -> None:
    with db.begin() as session:
        trigger_tokens.revoke(session, "payment-config", "ci")
    response = post(client, {"repository": "payment-config", "version": SHA}, tokens["payment"])
    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"
    assert count(db, Trigger) == 0


def test_the_backend_starts_without_tokens_and_refuses_triggers(client: TestClient, db: sessionmaker[Session]) -> None:
    response = post(client, {"repository": "payment-config", "version": SHA}, "anything")
    assert response.status_code == 401
    assert count(db, Trigger) == 0


# --- sync of the configuration into the database -------------------------------------------------


def test_sync_creates_rows_for_sources_and_targets(config: AriadneConfig, db: sessionmaker[Session]) -> None:
    with db.begin() as session:
        sync_configuration(session, config)
    with db.begin() as session:
        sync_configuration(session, config)  # idempotent
    with db() as session:
        sources = {s.name: s.tracked_branch for s in session.scalars(select(SourceRepository))}
        targets = {t.name: t.branch for t in session.scalars(select(DocumentationTarget))}
    assert sources == {"payment-config": "main", "payment-config-replay": "main"}
    assert targets == {"customer-docs": "main"}


def test_sync_updates_the_branch_and_keeps_removed_sources(config: AriadneConfig, db: sessionmaker[Session]) -> None:
    with db.begin() as session:
        sync_configuration(session, config)
        session.scalars(select(SourceRepository).where(SourceRepository.name == "payment-config")).one() \
            .last_processed_version = SHA
    changed = config.model_copy(
        update={"sources": [config.sources[0].model_copy(update={"branch": "release"})]}
    )
    with db.begin() as session:
        sync_configuration(session, changed)
    with db() as session:
        sources = {s.name: s for s in session.scalars(select(SourceRepository))}
    assert sources["payment-config"].tracked_branch == "release"
    assert sources["payment-config"].last_processed_version == SHA  # the state is kept; the next comparison handles a branch change
    assert "payment-config-replay" in sources  # history of a removed source is kept
