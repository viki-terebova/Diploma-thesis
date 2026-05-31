from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ariadne_doc_assistant.config import settings
from ariadne_doc_assistant.core.workflow import DEMO_PROJECT_ID, DEMO_TARGET_ID, DemoWorkflow
from ariadne_doc_assistant.storage.orm import (
    DocumentRevisionORM,
    DocumentationTargetORM,
    ProjectORM,
    ProposalORM,
    SourceEventORM,
    WorkspaceORM,
)
from ariadne_doc_assistant.storage.session import get_db_session


router = APIRouter()


class SourceEventCreate(BaseModel):
    project_id: str = DEMO_PROJECT_ID
    title: str
    summary: str


def get_workflow(session: Session = Depends(get_db_session)) -> DemoWorkflow:
    workflow = DemoWorkflow(session, settings.project_root)
    workflow.ensure_demo_data()
    return workflow


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def source_event_payload(event: SourceEventORM) -> dict[str, Any]:
    return {
        "id": event.id,
        "project_id": event.project_id,
        "title": event.title,
        "summary": event.summary,
        "created_at": iso(event.created_at),
    }


def proposal_payload(proposal: ProposalORM) -> dict[str, Any]:
    return {
        "id": proposal.id,
        "source_event_id": proposal.source_event_id,
        "documentation_target_id": proposal.documentation_target_id,
        "document_path": proposal.document_path,
        "title": proposal.title,
        "status": proposal.status,
        "original_content": proposal.original_content,
        "proposed_content": proposal.proposed_content,
        "diff": proposal.diff,
        "created_at": iso(proposal.created_at),
        "updated_at": iso(proposal.updated_at),
        "source_event": source_event_payload(proposal.source_event) if proposal.source_event else None,
    }



@router.post("/demo/seed", include_in_schema=False)
def seed_demo_data(workflow: DemoWorkflow = Depends(get_workflow)) -> dict[str, str]:
    workflow.ensure_demo_data()
    return {
        "workspace_id": "demo-workspace",
        "project_id": DEMO_PROJECT_ID,
        "documentation_target_id": DEMO_TARGET_ID,
    }


@router.get("/workspaces", tags=["Workspace"], summary="List workspaces")
def list_workspaces(workflow: DemoWorkflow = Depends(get_workflow)) -> list[dict[str, Any]]:
    workspaces = workflow.session.scalars(select(WorkspaceORM).order_by(WorkspaceORM.created_at.asc())).all()
    return [{"id": item.id, "name": item.name, "created_at": iso(item.created_at)} for item in workspaces]


@router.get("/projects", tags=["Workspace"], summary="List projects")
def list_projects(workflow: DemoWorkflow = Depends(get_workflow)) -> list[dict[str, Any]]:
    projects = workflow.session.scalars(select(ProjectORM).order_by(ProjectORM.created_at.asc())).all()
    return [
        {
            "id": item.id,
            "workspace_id": item.workspace_id,
            "name": item.name,
            "created_at": iso(item.created_at),
        }
        for item in projects
    ]


@router.get("/documentation-targets", tags=["Documentation"], summary="List documentation targets")
def list_documentation_targets(workflow: DemoWorkflow = Depends(get_workflow)) -> list[dict[str, Any]]:
    targets = workflow.session.scalars(select(DocumentationTargetORM).order_by(DocumentationTargetORM.created_at.asc())).all()
    return [
        {
            "id": item.id,
            "workspace_id": item.workspace_id,
            "name": item.name,
            "target_type": item.target_type,
            "docs_path": item.docs_path,
            "created_at": iso(item.created_at),
        }
        for item in targets
    ]


@router.get(
    "/documentation-targets/{target_id}/documents",
    tags=["Documentation"],
    summary="List documents in a target",
)
def list_documents(target_id: str, workflow: DemoWorkflow = Depends(get_workflow)) -> list[dict[str, Any]]:
    target = workflow.session.get(DocumentationTargetORM, target_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Documentation target not found")
    return workflow.docs.list_documents(target.docs_path)


@router.get(
    "/documentation-targets/{target_id}/documents/{document_path:path}",
    tags=["Documentation"],
    summary="Read a Markdown document",
)
def get_document(target_id: str, document_path: str, workflow: DemoWorkflow = Depends(get_workflow)) -> dict[str, Any]:
    target = workflow.session.get(DocumentationTargetORM, target_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Documentation target not found")
    try:
        return workflow.docs.read_document(target.docs_path, document_path)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/source-events", tags=["Source events"], summary="List source events")
def list_source_events(workflow: DemoWorkflow = Depends(get_workflow)) -> list[dict[str, Any]]:
    events = workflow.session.scalars(select(SourceEventORM).order_by(SourceEventORM.created_at.desc())).all()
    return [source_event_payload(item) for item in events]


@router.post("/source-events", tags=["Source events"], summary="Create a manual source event")
def create_source_event(payload: SourceEventCreate, workflow: DemoWorkflow = Depends(get_workflow)) -> dict[str, Any]:
    event = SourceEventORM(
        id=str(uuid4()),
        project_id=payload.project_id,
        title=payload.title,
        summary=payload.summary,
    )
    workflow.session.add(event)
    workflow.session.commit()
    return source_event_payload(event)


@router.post(
    "/source-events/{source_event_id}/process",
    tags=["Source events"],
    summary="Process a source event into a proposal",
)
def process_source_event(source_event_id: str, workflow: DemoWorkflow = Depends(get_workflow)) -> dict[str, Any]:
    try:
        return proposal_payload(workflow.process_event(source_event_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/proposals", tags=["Proposals"], summary="List proposals")
def list_proposals(workflow: DemoWorkflow = Depends(get_workflow)) -> list[dict[str, Any]]:
    proposals = workflow.session.scalars(
        select(ProposalORM)
        .options(selectinload(ProposalORM.source_event), selectinload(ProposalORM.documentation_target))
        .order_by(ProposalORM.created_at.desc())
    ).all()
    return [proposal_payload(item) for item in proposals]


@router.get("/proposals/{proposal_id}", tags=["Proposals"], summary="Get proposal detail")
def get_proposal(proposal_id: str, workflow: DemoWorkflow = Depends(get_workflow)) -> dict[str, Any]:
    try:
        return proposal_payload(workflow.get_proposal(proposal_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/proposals/{proposal_id}/accept", tags=["Proposals"], summary="Accept and apply a proposal")
def accept_proposal(proposal_id: str, workflow: DemoWorkflow = Depends(get_workflow)) -> dict[str, Any]:
    try:
        return proposal_payload(workflow.accept_proposal(proposal_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/proposals/{proposal_id}/reject", tags=["Proposals"], summary="Reject a proposal")
def reject_proposal(proposal_id: str, workflow: DemoWorkflow = Depends(get_workflow)) -> dict[str, Any]:
    try:
        return proposal_payload(workflow.reject_proposal(proposal_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/document-revisions", tags=["Revisions"], summary="List document revisions")
def list_document_revisions(workflow: DemoWorkflow = Depends(get_workflow)) -> list[dict[str, Any]]:
    revisions = workflow.session.scalars(select(DocumentRevisionORM).order_by(DocumentRevisionORM.created_at.desc())).all()
    return [
        {
            "id": item.id,
            "documentation_target_id": item.documentation_target_id,
            "proposal_id": item.proposal_id,
            "document_path": item.document_path,
            "change_type": item.change_type,
            "created_at": iso(item.created_at),
        }
        for item in revisions
    ]
