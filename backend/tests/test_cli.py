"""The command line `ariadne`.

Requirements checked here:
- `ariadne serve` listens only on 127.0.0.1 unless told otherwise;
- `ariadne migrate` brings the database to the latest schema and can be run again;
- `ariadne work --once` takes one job and runs it with the real handlers: a trigger is processed
  from a real Git repository;
- steps 1-10 run end to end through `ariadne work --once`, with the model server and its key taken from
  the environment and a documentation target in a real Git repository: the proposal is ready for
  review by the default team, with its version and the edited section; after the
  acceptance, the next job writes it into the documentation repository as Ariadne;
- the operator can requeue a failed job and cancel a waiting one; an unknown job is an error;
- the operator creates a trigger token, which is printed once and then accepted, lists the tokens without
  showing them, and revokes one, which is then refused; an unknown source is an error;
- the database connection and the configuration file come from the environment or the options.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant import trigger_tokens
from ariadne_doc_assistant.cli import main, parse_args
from ariadne_doc_assistant.configuration import load_config
from ariadne_doc_assistant.jobs import queue
from ariadne_doc_assistant.storage.enums import ChangeOutcome, JobState, JobType, TriggerResult
from ariadne_doc_assistant.workflow import review
from ariadne_doc_assistant.storage.models import (
    ChangeEvent,
    DocumentResult,
    Job,
    ModelRequest,
    Proposal,
    Revision,
    SectionEdit,
    SourceRepository,
    Trigger,
)
from tests.gitrepo import GitRepo
from tests.modelserver import FakeModelServer, chat_reply

CONFIG = """
clones_dir: {clones}
sources:
  - name: payment-config
    url: {url}
    branch: main
    watched_files: [config/*.yaml]
default_team: team-docs
models:
  - name: some-model
"""


@pytest.fixture
def env(tmp_path: Path, database_environment, monkeypatch) -> dict:
    repo = GitRepo(tmp_path / "origin")
    config = tmp_path / "ariadne.yaml"
    config.write_text(CONFIG.format(clones=(tmp_path / "clones").as_posix(), url=repo.url), encoding="utf-8")
    monkeypatch.setenv("ARIADNE_CONFIG", str(config))
    return {"repo": repo, "config": config}


def test_serve_listens_only_on_localhost_by_default() -> None:
    assert parse_args(["serve"]).host == "127.0.0.1"
    assert parse_args(["serve"]).port == 8000
    assert parse_args(["serve", "--host", "0.0.0.0"]).host == "0.0.0.0"


def test_migrate_can_be_run_again(env, migrated_engine) -> None:
    assert main(["migrate"]) == 0


def test_work_once_processes_a_trigger(env, db: sessionmaker[Session], migrated_engine) -> None:
    repo = env["repo"]
    a = repo.commit("Start", {"config/payment.yaml": "payment:\n  timeout_seconds: 30\n"})
    with db.begin() as session:
        source = SourceRepository(name="payment-config", tracked_branch="main")
        session.add(source)
        session.flush()
        trigger = Trigger(source_repository_id=source.id, version=a)
        session.add(trigger)
        session.flush()
        trigger_id = trigger.id
        queue.enqueue(session, JobType.PROCESS_TRIGGER, {"trigger_id": trigger_id}, serial_key="source:payment-config")
    assert main(["work", "--once"]) == 0
    with db() as session:
        assert session.get(Trigger, trigger_id).result == TriggerResult.STARTING_VERSION_RECORDED
        assert session.scalars(select(Job.state)).one() == JobState.DONE


def test_operator_commands(env, db: sessionmaker[Session], migrated_engine, capsys) -> None:
    with db.begin() as session:
        failed = queue.enqueue(session, JobType.RESOLVE_CHANGE, {}, max_attempts=1)
        queue.claim(session, lease_seconds=60)
        queue.fail(session, failed, "broken", retry_delay_seconds=1)
        waiting = queue.enqueue(session, JobType.RESOLVE_CHANGE, {})
        ids, codes = (failed.id, waiting.id), (failed.code, waiting.code)
    assert main(["jobs", "requeue", codes[0]]) == 0
    assert main(["jobs", "cancel", codes[1]]) == 0
    with db() as session:
        assert session.get(Job, ids[0]).state == JobState.WAITING
        assert session.get(Job, ids[1]).state == JobState.CANCELLED
    assert main(["jobs", "cancel", "ARI-J999999"]) == 1
    assert "ARI-J999999" in capsys.readouterr().err


def accepted(db: sessionmaker[Session], token: str) -> bool:
    with db.begin() as session:
        return trigger_tokens.accept(session, "payment-config", token)


def test_token_commands(env, db: sessionmaker[Session], migrated_engine, capsys) -> None:
    assert main(["tokens", "create", "--source", "payment-config", "--name", "ci"]) == 0
    token = capsys.readouterr().out.strip()
    assert accepted(db, token)

    assert main(["tokens", "list"]) == 0
    listing = capsys.readouterr().out
    assert "payment-config" in listing and "ci" in listing
    assert token not in listing

    assert main(["tokens", "revoke", "--source", "payment-config", "--name", "ci"]) == 0
    assert not accepted(db, token)


@pytest.mark.parametrize(
    "command",
    [["tokens", "create", "--source", "unknown-source", "--name", "ci"],
     ["tokens", "revoke", "--source", "unknown-source", "--name", "ci"]],
    ids=["create", "revoke"],
)
def test_a_token_command_for_an_unknown_source_is_an_error(
    env, db: sessionmaker[Session], migrated_engine, capsys, command: list[str]
) -> None:
    assert main(command) == 1
    assert "unknown-source" in capsys.readouterr().err


CONFIG_WITH_DOCS = CONFIG + """documentation_targets:
  - name: customer-docs
    url: {docs_url}
    branch: main
"""
CONFIG_WITH_DOCS = CONFIG_WITH_DOCS.replace("models:\n  - name: some-model\n",
                                            "models:\n  - name: some-model\n    api_key_env: ARIADNE_MODEL_API_KEY\n")


def test_steps_1_to_10_end_to_end(tmp_path: Path, database_environment, db: sessionmaker[Session], migrated_engine,
                                  monkeypatch) -> None:
    source, docs = GitRepo(tmp_path / "origin"), GitRepo(tmp_path / "docs")
    docs.git("config", "receive.denyCurrentBranch", "updateInstead")
    docs.commit("Docs", {"guide/payments.md": "# Payments\n\n## Time limit\n\nSet timeout_seconds; 30 by default.\n"})
    config = tmp_path / "ariadne.yaml"
    config.write_text(CONFIG_WITH_DOCS.format(clones=(tmp_path / "clones").as_posix(), url=source.url, docs_url=docs.url),
                      encoding="utf-8")
    server = FakeModelServer()

    def answer(body: dict):
        content = " ".join(m["content"] for m in body["messages"])
        if body["response_format"]["json_schema"]["schema"]["required"] == ["keys"]:
            return chat_reply(json.dumps({"keys": [{"ref": "k1", "wordings": ["payment time limit"]}]}))
        if "# Candidate sections" in content:
            refs = re.findall(r"### (c[0-9]+)", content)
            return chat_reply(json.dumps({
                "candidates": [{"ref": r, "affected": True, "reason": "states the old limit"} for r in refs],
                "gap": {"is_gap": False, "reason": "covered"}}))
        refs = re.findall(r"### (s[0-9]+)", content)
        return chat_reply(json.dumps({"sections": [
            {"ref": r, "no_edit_needed": False, "no_edit_reason": None,
             "new_text": "Set timeout_seconds; 60 by default.\n", "new_heading": None, "changes": ["k1"],
             "problems": ["up_to_dateness"], "markings": [], "value_sources": [{"value": "60", "input": "k1"}]}
            for r in refs], "questions": [], "hints": []}))

    server.reply = answer
    monkeypatch.setenv("ARIADNE_CONFIG", str(config))
    monkeypatch.setenv("ARIADNE_MODEL_BASE_URL", server.url)
    monkeypatch.setenv("ARIADNE_MODEL_API_KEY", "end-to-end-key")
    try:
        a = source.commit("Start", {"config/payment.yaml": "payment:\n  timeout_seconds: 30\n"})
        b = source.commit("Longer limit", {"config/payment.yaml": "payment:\n  timeout_seconds: 60\n"})
        with db.begin() as session:
            row = SourceRepository(name="payment-config", tracked_branch="main")
            session.add(row)
            session.flush()
            for version in (a, b):
                trigger = Trigger(source_repository_id=row.id, version=version)
                session.add(trigger)
                session.flush()
                queue.enqueue(session, JobType.PROCESS_TRIGGER, {"trigger_id": trigger.id}, serial_key="source:payment-config")
        for _ in range(4):  # trigger a, trigger b, resolve change, prepare proposal
            assert main(["work", "--once"]) == 0
    finally:
        server.close()

    with db() as session:
        event = session.scalars(select(ChangeEvent)).one()
        assert event.outcome == ChangeOutcome.DOCUMENTS_PROCESSED
        requests = {r.purpose: r for r in session.scalars(select(ModelRequest))}
        select_request, generate_request = requests["select_sections"], requests["generate"]
        assert requests["expand_query"].validation_error is None
        resolve_job = session.scalars(select(Job).where(Job.type == JobType.RESOLVE_CHANGE)).one()
        assert select_request.job_id == resolve_job.id and resolve_job.state == JobState.DONE
        prepare = session.scalars(select(Job).where(Job.type == JobType.PREPARE_PROPOSAL)).one()
        assert prepare.payload["document_path"] == "guide/payments.md"
        assert prepare.state == JobState.DONE and generate_request.job_id == prepare.id
        proposal = session.scalars(select(Proposal)).one()
        assert (proposal.state, proposal.owner_team) == ("ready_for_review", "team-docs")
        edit = session.scalars(select(SectionEdit)).one()
        assert (edit.section_id, edit.proposed_text) == ("#Time limit", "Set timeout_seconds; 60 by default.\n")
        assert "30 by default" in edit.old_text
        result = session.scalars(select(DocumentResult)).one()
        assert (result.outcome, result.proposal_id) == ("proposal", proposal.id)
    assert server.requests[0]["headers"]["Authorization"] == "Bearer end-to-end-key"

    with db.begin() as session:  # step 9: the reviewer accepts
        proposal = session.scalars(select(Proposal)).one()
        review.accept(session, load_config(config), proposal.id, proposal.revision)
    assert main(["work", "--once"]) == 0  # step 10: write proposal
    with db() as session:
        proposal = session.scalars(select(Proposal)).one()
        assert proposal.state == "accepted"
        written = session.scalars(select(Revision)).one()
        assert written.commit == docs.head()
    assert docs.git("show", "HEAD:guide/payments.md") == "# Payments\n\n## Time limit\n\nSet timeout_seconds; 60 by default."
    assert docs.git("log", "-1", "--format=%an") == "Ariadne"
