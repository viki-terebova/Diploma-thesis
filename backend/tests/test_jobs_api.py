"""The jobs of the queue.

Requirements checked here:
- `GET /api/jobs` lists jobs newest first with type, state, attempts, last error, and times, the steps they
  carry out, and the codes of the change event, proposal, or trigger they belong to; a job *process trigger*
  belongs to the change event of its trigger once there is one;
- it filters by state; an unknown state is 400;
- `GET /api/jobs/counts` gives the number of jobs in every state, zero included.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.configuration import AriadneConfig, ModelConfig, SourceConfig
from ariadne_doc_assistant.storage.enums import JobState, JobType, TriggerResult
from ariadne_doc_assistant.storage.models import ChangeEvent, Job, Proposal, SourceRepository, Trigger

A, B = "a" * 40, "b" * 40


@pytest.fixture
def client(tmp_path: Path, db: sessionmaker[Session]) -> TestClient:
    config = AriadneConfig(
        clones_dir=tmp_path,
        sources=[SourceConfig(name="payment-config", url="u", branch="main", watched_files=["*.yaml"])],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
    )
    return TestClient(create_app(config, db))


@pytest.fixture
def stored(client, db: sessionmaker[Session]) -> dict:
    with db.begin() as session:
        source = session.query(SourceRepository).filter_by(name="payment-config").one()
        event = ChangeEvent(source_repository_id=source.id, version_before=A, version_after=B)
        session.add(event)
        session.flush()
        trigger = Trigger(source_repository_id=source.id, version=B, result=TriggerResult.PROCESSED.value,
                          change_event_id=event.id)
        proposal = Proposal(target="customer-docs", document_path="faq.md")
        session.add_all([trigger, proposal])
        session.flush()
        jobs = [
            Job(type=JobType.PROCESS_TRIGGER.value, state=JobState.DONE.value, attempts=1,
                payload={"trigger_id": str(trigger.id)}),
            Job(type=JobType.RESOLVE_CHANGE.value, state=JobState.FAILED.value, attempts=3,
                last_error="model unavailable", payload={"change_event_id": str(event.id)}),
            Job(type=JobType.PREPARE_PROPOSAL.value, state=JobState.TAKEN.value, attempts=1,
                payload={"change_event_id": str(event.id), "target": "customer-docs", "document_path": "faq.md"}),
            Job(type=JobType.WRITE_PROPOSAL.value, state=JobState.WAITING.value,
                payload={"proposal_id": str(proposal.id)}),
        ]
        session.add_all(jobs)
        session.flush()
        return {"event": event.code, "trigger": trigger.code, "proposal": proposal.code,
                "jobs": [(j.id, j.code) for j in jobs]}


def test_jobs_are_listed_newest_first_with_their_step_and_owner(client: TestClient, stored: dict) -> None:
    response = client.get("/api/jobs")
    assert response.status_code == 200
    items = response.json()
    trigger_job, resolve, prepare, write = (code for _, code in stored["jobs"])
    assert [(uuid.UUID(i["id"]), i["code"]) for i in items] == stored["jobs"][::-1]
    by_id = {i["code"]: i for i in items}
    assert by_id[trigger_job]["steps"] == [1, 2, 3]
    assert (by_id[trigger_job]["trigger_code"], by_id[trigger_job]["change_code"]) == (stored["trigger"], stored["event"])
    assert (by_id[resolve]["steps"], by_id[resolve]["change_code"]) == ([4], stored["event"])
    assert (by_id[resolve]["state"], by_id[resolve]["attempts"], by_id[resolve]["last_error"]) == (
        "failed", 3, "model unavailable")
    assert by_id[prepare]["steps"] == [5, 6, 7, 8]
    assert (by_id[write]["steps"], by_id[write]["proposal_code"]) == ([10], stored["proposal"])
    assert {"type", "max_attempts", "created_at", "started_at", "finished_at"} <= set(by_id[write])


def test_jobs_are_filtered_by_state(client: TestClient, stored: dict) -> None:
    assert [i["state"] for i in client.get("/api/jobs?state=failed").json()] == ["failed"]
    assert client.get("/api/jobs?state=nonsense").status_code == 400


def test_the_counts_name_every_state(client: TestClient, stored: dict) -> None:
    response = client.get("/api/jobs/counts")
    assert response.status_code == 200
    assert response.json() == {"waiting": 1, "taken": 1, "done": 1, "failed": 1, "cancelled": 0}
