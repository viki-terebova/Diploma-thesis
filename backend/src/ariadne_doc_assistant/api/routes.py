from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ariadne_doc_assistant.config import settings
from ariadne_doc_assistant.connectors.sources import ManualSourceConnector
from ariadne_doc_assistant.core.service import AriadneService, DEMO_USER_ID
from ariadne_doc_assistant.storage.orm import (
    DocumentationTargetORM,
    ProjectORM,
    ProposalORM,
    CandidateChangeORM,
    SourceConnectionORM,
    SourceEventORM,
    UserORM,
    WorkflowDefinitionORM,
    WorkspaceORM,
)
from ariadne_doc_assistant.storage.session import get_db_session


router = APIRouter(prefix="/api")


class WorkspaceCreate(BaseModel):
    name: str
    slug: str
    description: str = ""


class ProjectCreate(BaseModel):
    workspace_id: str
    name: str
    slug: str
    description: str = ""
    default_branch: str = "main"
    is_active: bool = True


class SourceConnectionCreate(BaseModel):
    project_id: str
    type: str = "manual"
    name: str
    config: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True


class DocumentationTargetCreate(BaseModel):
    workspace_id: str
    type: str = "markdown_directory"
    name: str
    config: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True


class SourceEventCreate(BaseModel):
    project_id: str
    source_connection_id: str | None = None
    event_type: str = "manual_event"
    title: str
    raw_payload: dict[str, Any] = Field(default_factory=dict)
    normalized_summary: str = ""


class DocumentUpdate(BaseModel):
    content: str


class ReviewRequest(BaseModel):
    comment: str = ""


def get_service(session: Session = Depends(get_db_session)) -> AriadneService:
    service = AriadneService(session, settings.project_root)
    service.ensure_demo_data()
    return service


def current_user_id(x_ariadne_user_id: str | None = Header(default=None)) -> str:
    return x_ariadne_user_id or DEMO_USER_ID


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _workspace_payload(workspace: WorkspaceORM) -> dict[str, Any]:
    return {
        "id": workspace.id,
        "name": workspace.name,
        "slug": workspace.slug,
        "description": workspace.description,
        "created_at": _iso(workspace.created_at),
        "updated_at": _iso(workspace.updated_at),
    }


def _user_payload(user: UserORM) -> dict[str, Any]:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "is_active": user.is_active,
        "created_at": _iso(user.created_at),
        "updated_at": _iso(user.updated_at),
    }


def _project_payload(project: ProjectORM) -> dict[str, Any]:
    return {
        "id": project.id,
        "workspace_id": project.workspace_id,
        "name": project.name,
        "slug": project.slug,
        "description": project.description,
        "default_branch": project.default_branch,
        "is_active": project.is_active,
        "created_at": _iso(project.created_at),
        "updated_at": _iso(project.updated_at),
    }


def _source_connection_payload(connection: SourceConnectionORM) -> dict[str, Any]:
    return {
        "id": connection.id,
        "project_id": connection.project_id,
        "type": connection.type,
        "name": connection.name,
        "config": connection.config,
        "is_active": connection.is_active,
        "created_at": _iso(connection.created_at),
        "updated_at": _iso(connection.updated_at),
    }


def _documentation_target_payload(target: DocumentationTargetORM) -> dict[str, Any]:
    return {
        "id": target.id,
        "workspace_id": target.workspace_id,
        "type": target.type,
        "name": target.name,
        "config": target.config,
        "is_active": target.is_active,
        "created_at": _iso(target.created_at),
        "updated_at": _iso(target.updated_at),
    }


def _source_event_payload(event: SourceEventORM) -> dict[str, Any]:
    return {
        "id": event.id,
        "project_id": event.project_id,
        "source_connection_id": event.source_connection_id,
        "event_type": event.event_type,
        "title": event.title,
        "raw_payload": event.raw_payload,
        "normalized_summary": event.normalized_summary,
        "created_by_user_id": event.created_by_user_id,
        "created_at": _iso(event.created_at),
    }


def _proposal_payload(proposal) -> dict[str, Any]:
    return {
        "id": proposal.id,
        "processing_run_id": proposal.processing_run_id,
        "source_event_id": proposal.source_event_id,
        "review_workspace_id": proposal.review_workspace_id,
        "review_workspace": _workspace_payload(proposal.review_workspace) if proposal.review_workspace else None,
        "title": proposal.title,
        "summary": proposal.summary,
        "rationale": proposal.rationale,
        "status": proposal.status,
        "created_at": _iso(proposal.created_at),
        "updated_at": _iso(proposal.updated_at),
        "source_event": _source_event_payload(proposal.source_event) if proposal.source_event else None,
        "candidate_changes": [
            {
                "id": change.id,
                "proposal_id": change.proposal_id,
                "documentation_target_id": change.documentation_target_id,
                "documentation_target": _documentation_target_payload(change.documentation_target)
                if change.documentation_target
                else None,
                "document_external_id": change.document_external_id,
                "document_path": change.document_path,
                "document_title": change.document_title,
                "base_version_identifier": change.base_version_identifier,
                "original_content_snapshot": change.original_content_snapshot,
                "candidate_content": change.candidate_content,
                "diff": change.diff,
                "created_at": _iso(change.created_at),
            }
            for change in proposal.candidate_changes
        ],
        "review_decisions": [
            {
                "id": decision.id,
                "proposal_id": decision.proposal_id,
                "user_id": decision.user_id,
                "decision": decision.decision,
                "comment": decision.comment,
                "created_at": _iso(decision.created_at),
            }
            for decision in proposal.review_decisions
        ],
    }


def _revision_payload(revision) -> dict[str, Any]:
    return {
        "id": revision.id,
        "documentation_target_id": revision.documentation_target_id,
        "document_external_id": revision.document_external_id,
        "document_path": revision.document_path,
        "document_title": revision.document_title,
        "content_snapshot": revision.content_snapshot,
        "version_identifier": revision.version_identifier,
        "change_type": revision.change_type,
        "created_by_user_id": revision.created_by_user_id,
        "source_proposal_id": revision.source_proposal_id,
        "previous_revision_id": revision.previous_revision_id,
        "created_at": _iso(revision.created_at),
    }


@router.get("/me")
def get_me(service: AriadneService = Depends(get_service), user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    user = service.session.get(UserORM, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return _user_payload(user)


@router.get("/workspaces")
def list_workspaces(service: AriadneService = Depends(get_service)) -> list[dict[str, Any]]:
    workspaces = service.session.scalars(select(WorkspaceORM).order_by(WorkspaceORM.created_at.asc())).all()
    return [_workspace_payload(workspace) for workspace in workspaces]


@router.post("/workspaces")
def create_workspace(payload: WorkspaceCreate, service: AriadneService = Depends(get_service)) -> dict[str, Any]:
    workspace = WorkspaceORM(id=str(uuid4()), **payload.model_dump())
    service.session.add(workspace)
    service.session.commit()
    return _workspace_payload(workspace)


@router.get("/workspaces/{workspace_id}")
def get_workspace(workspace_id: str, service: AriadneService = Depends(get_service)) -> dict[str, Any]:
    workspace = service.session.get(WorkspaceORM, workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return _workspace_payload(workspace)


@router.get("/projects")
def list_projects(service: AriadneService = Depends(get_service)) -> list[dict[str, Any]]:
    projects = service.session.scalars(select(ProjectORM).order_by(ProjectORM.created_at.asc())).all()
    return [_project_payload(project) for project in projects]


@router.post("/projects")
def create_project(payload: ProjectCreate, service: AriadneService = Depends(get_service)) -> dict[str, Any]:
    project = ProjectORM(id=str(uuid4()), **payload.model_dump())
    service.session.add(project)
    service.session.commit()
    return _project_payload(project)


@router.get("/projects/{project_id}")
def get_project(project_id: str, service: AriadneService = Depends(get_service)) -> dict[str, Any]:
    project = service.session.get(ProjectORM, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return _project_payload(project)


@router.get("/source-connections")
def list_source_connections(service: AriadneService = Depends(get_service)) -> list[dict[str, Any]]:
    connections = service.session.scalars(select(SourceConnectionORM).order_by(SourceConnectionORM.created_at.asc())).all()
    return [_source_connection_payload(connection) for connection in connections]


@router.post("/source-connections")
def create_source_connection(
    payload: SourceConnectionCreate,
    service: AriadneService = Depends(get_service),
) -> dict[str, Any]:
    connection = SourceConnectionORM(id=str(uuid4()), **payload.model_dump())
    service.session.add(connection)
    service.session.commit()
    return _source_connection_payload(connection)


@router.get("/documentation-targets")
def list_documentation_targets(service: AriadneService = Depends(get_service)) -> list[dict[str, Any]]:
    targets = service.session.scalars(select(DocumentationTargetORM).order_by(DocumentationTargetORM.created_at.asc())).all()
    return [_documentation_target_payload(target) for target in targets]


@router.post("/documentation-targets")
def create_documentation_target(
    payload: DocumentationTargetCreate,
    service: AriadneService = Depends(get_service),
) -> dict[str, Any]:
    target = DocumentationTargetORM(id=str(uuid4()), **payload.model_dump())
    service.session.add(target)
    service.session.commit()
    return _documentation_target_payload(target)


@router.get("/documentation-targets/{target_id}/documents")
def list_documents(
    target_id: str,
    q: str = Query(default=""),
    service: AriadneService = Depends(get_service),
) -> list[dict[str, Any]]:
    target = service.session.get(DocumentationTargetORM, target_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Documentation target not found")
    return service.list_documents(target, q)


@router.get("/documentation-targets/{target_id}/documents/{document_external_id:path}")
def get_document(
    target_id: str,
    document_external_id: str,
    service: AriadneService = Depends(get_service),
) -> dict[str, Any]:
    target = service.session.get(DocumentationTargetORM, target_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Documentation target not found")
    try:
        return service.read_document(target, document_external_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/documentation-targets/{target_id}/documents/{document_external_id:path}")
def update_document(
    target_id: str,
    document_external_id: str,
    payload: DocumentUpdate,
    service: AriadneService = Depends(get_service),
    user_id: str = Depends(current_user_id),
) -> dict[str, Any]:
    target = service.session.get(DocumentationTargetORM, target_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Documentation target not found")
    try:
        return service.write_manual_document(target, document_external_id, payload.content, user_id=user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/source-events")
def list_source_events(service: AriadneService = Depends(get_service)) -> list[dict[str, Any]]:
    events = service.session.scalars(select(SourceEventORM).order_by(SourceEventORM.created_at.desc())).all()
    return [_source_event_payload(event) for event in events]


@router.post("/source-events")
def create_source_event(
    payload: SourceEventCreate,
    service: AriadneService = Depends(get_service),
    user_id: str = Depends(current_user_id),
) -> dict[str, Any]:
    source_connection = None
    if payload.source_connection_id:
        source_connection = service.session.get(SourceConnectionORM, payload.source_connection_id)
    if source_connection is None:
        source_connection = service.session.scalar(
            select(SourceConnectionORM).where(
                SourceConnectionORM.project_id == payload.project_id,
                SourceConnectionORM.type == "manual",
                SourceConnectionORM.is_active.is_(True),
            )
        )

    raw_payload = payload.raw_payload or {"title": payload.title, "summary": payload.normalized_summary}
    normalized = ManualSourceConnector().normalize_event(
        source_connection.config if source_connection else {},
        {
            **raw_payload,
            "event_type": payload.event_type,
            "title": payload.title,
            "summary": payload.normalized_summary or raw_payload.get("summary") or payload.title,
        },
    )
    event = SourceEventORM(
        id=str(uuid4()),
        project_id=payload.project_id,
        source_connection_id=source_connection.id if source_connection else None,
        event_type=str(normalized["event_type"]),
        title=str(normalized["title"]),
        raw_payload=dict(normalized["raw_payload"]),
        normalized_summary=str(normalized["normalized_summary"]),
        created_by_user_id=user_id,
    )
    service.session.add(event)
    service.session.commit()
    return _source_event_payload(event)


@router.post("/source-events/{source_event_id}/process")
def process_source_event(source_event_id: str, service: AriadneService = Depends(get_service)) -> dict[str, Any]:
    try:
        return _proposal_payload(service.process_source_event(source_event_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/proposals")
def list_proposals(service: AriadneService = Depends(get_service)) -> list[dict[str, Any]]:
    proposals = service.session.scalars(
        select(ProposalORM)
        .options(
            selectinload(ProposalORM.source_event),
            selectinload(ProposalORM.review_workspace),
            selectinload(ProposalORM.candidate_changes).selectinload(CandidateChangeORM.documentation_target),
            selectinload(ProposalORM.review_decisions),
        )
        .order_by(ProposalORM.created_at.desc())
    ).all()
    return [_proposal_payload(proposal) for proposal in proposals]


@router.get("/proposals/{proposal_id}")
def get_proposal(proposal_id: str, service: AriadneService = Depends(get_service)) -> dict[str, Any]:
    try:
        return _proposal_payload(service.get_proposal(proposal_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/proposals/{proposal_id}/accept")
def accept_proposal(
    proposal_id: str,
    payload: ReviewRequest | None = None,
    service: AriadneService = Depends(get_service),
    user_id: str = Depends(current_user_id),
) -> dict[str, Any]:
    try:
        return _proposal_payload(service.accept_proposal(proposal_id, user_id=user_id, comment=payload.comment if payload else ""))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/proposals/{proposal_id}/reject")
def reject_proposal(
    proposal_id: str,
    payload: ReviewRequest | None = None,
    service: AriadneService = Depends(get_service),
    user_id: str = Depends(current_user_id),
) -> dict[str, Any]:
    try:
        return _proposal_payload(service.reject_proposal(proposal_id, user_id=user_id, comment=payload.comment if payload else ""))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/document-revisions")
def list_document_revisions(
    documentation_target_id: str | None = None,
    document_external_id: str | None = None,
    service: AriadneService = Depends(get_service),
) -> list[dict[str, Any]]:
    from ariadne_doc_assistant.storage.orm import DocumentRevisionORM

    query = select(DocumentRevisionORM).order_by(DocumentRevisionORM.created_at.desc())
    if documentation_target_id:
        query = query.where(DocumentRevisionORM.documentation_target_id == documentation_target_id)
    if document_external_id:
        query = query.where(DocumentRevisionORM.document_external_id == document_external_id)
    revisions = service.session.scalars(query).all()
    return [_revision_payload(revision) for revision in revisions]


@router.get("/workflow-definitions")
def list_workflow_definitions(service: AriadneService = Depends(get_service)) -> list[dict[str, Any]]:
    workflows = service.session.scalars(select(WorkflowDefinitionORM).order_by(WorkflowDefinitionORM.created_at.asc())).all()
    return [
        {
            "id": workflow.id,
            "name": workflow.name,
            "workflow_type": workflow.workflow_type,
            "description": workflow.description,
            "config": workflow.config,
            "is_active": workflow.is_active,
            "created_at": _iso(workflow.created_at),
            "updated_at": _iso(workflow.updated_at),
        }
        for workflow in workflows
    ]
