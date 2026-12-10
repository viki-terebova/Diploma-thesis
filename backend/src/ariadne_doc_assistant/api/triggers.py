"""Trigger API: "repository R changed up to version X", and the retry of a failed trigger."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import select

from ariadne_doc_assistant import trigger_tokens
from ariadne_doc_assistant.api.changes import JobAccepted
from ariadne_doc_assistant.api.errors import ApiError, invalid_request
from ariadne_doc_assistant.connectors.git_source import InvalidVersion, check_version
from ariadne_doc_assistant.jobs import queue
from ariadne_doc_assistant.storage.enums import JobType
from ariadne_doc_assistant.storage.models import SourceRepository, Trigger
from ariadne_doc_assistant.workflow import retry
from ariadne_doc_assistant.workflow.process_trigger import serial_key_of_source

router = APIRouter(prefix="/api")


class TriggerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository: str
    version: str
    documentation_versions: dict[str, str] | None = None  # replay sources only

    @field_validator("version")
    @classmethod
    def _commit_hash(cls, value: str) -> str:
        try:
            return check_version(value)
        except InvalidVersion as error:
            raise ValueError(str(error)) from None


class TriggerAccepted(BaseModel):
    trigger_id: uuid.UUID
    trigger_code: str
    job_id: uuid.UUID
    job_code: str


def _bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else None


@router.post("/triggers", status_code=202, response_model=TriggerAccepted)
def receive_trigger(body: TriggerBody, request: Request, authorization: str | None = Header(default=None)) -> TriggerAccepted:
    config = request.app.state.config
    source = config.source(body.repository)
    if source is None:
        raise ApiError(404, "unknown_repository", f"{body.repository} is not a configured source repository")
    with request.app.state.session_factory.begin() as session:
        authorized = trigger_tokens.accept(session, source.name, _bearer(authorization))
    if not authorized:
        raise ApiError(401, "unauthorized", "missing or wrong token of the source")

    documentation_versions = _documentation_versions(body, source.replay, config)

    with request.app.state.session_factory.begin() as session:
        row = session.scalars(select(SourceRepository).where(SourceRepository.name == source.name)).one()
        trigger = Trigger(source_repository_id=row.id, version=body.version, documentation_versions=documentation_versions)
        session.add(trigger)
        session.flush()
        job = queue.enqueue(
            session,
            JobType.PROCESS_TRIGGER,
            {"trigger_id": trigger.id},
            serial_key=serial_key_of_source(source.name),
            max_attempts=config.limits.job_max_attempts,
        )
        return TriggerAccepted(trigger_id=trigger.id, trigger_code=trigger.code, job_id=job.id, job_code=job.code)


@router.post("/triggers/{code}/retry", status_code=202, response_model=JobAccepted)
def retry_trigger(code: str, request: Request) -> JobAccepted:
    """A failed trigger waits again."""
    with request.app.state.session_factory.begin() as session:
        job = retry.retry_trigger(session, request.app.state.config, code)
        return JobAccepted(job_id=job.id, job_code=job.code)


def _documentation_versions(body: TriggerBody, replay: bool, config) -> dict[str, str] | None:
    if not replay:
        if body.documentation_versions is not None:
            raise invalid_request("documentation_versions is accepted only for a replay source")
        return None
    if not body.documentation_versions:
        raise invalid_request("a replay source requires documentation_versions")
    versions = {}
    for target, version in body.documentation_versions.items():
        if config.target(target) is None:
            raise invalid_request(f"documentation_versions: {target} is not a configured documentation target")
        try:
            versions[target] = check_version(version)
        except InvalidVersion as error:
            raise invalid_request(f"documentation_versions.{target}: {error}") from None
    return versions
