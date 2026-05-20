from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ariadne_doc_assistant.storage.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )


class UserORM(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    memberships: Mapped[list["WorkspaceMembershipORM"]] = relationship(back_populates="user")
    review_decisions: Mapped[list["ReviewDecisionORM"]] = relationship(back_populates="user")


class WorkspaceORM(TimestampMixin, Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    memberships: Mapped[list["WorkspaceMembershipORM"]] = relationship(back_populates="workspace")
    projects: Mapped[list["ProjectORM"]] = relationship(back_populates="workspace")
    documentation_targets: Mapped[list["DocumentationTargetORM"]] = relationship(back_populates="workspace")
    proposals: Mapped[list["ProposalORM"]] = relationship(back_populates="review_workspace")


class WorkspaceMembershipORM(Base):
    __tablename__ = "workspace_memberships"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )

    user: Mapped[UserORM] = relationship(back_populates="memberships")
    workspace: Mapped[WorkspaceORM] = relationship(back_populates="memberships")


class ProjectORM(TimestampMixin, Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    default_branch: Mapped[str] = mapped_column(String(128), nullable=False, default="main")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    workspace: Mapped[WorkspaceORM] = relationship(back_populates="projects")
    source_connections: Mapped[list["SourceConnectionORM"]] = relationship(back_populates="project")
    source_events: Mapped[list["SourceEventORM"]] = relationship(back_populates="project")


class SourceConnectionORM(TimestampMixin, Base):
    __tablename__ = "source_connections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    project: Mapped[ProjectORM] = relationship(back_populates="source_connections")
    source_events: Mapped[list["SourceEventORM"]] = relationship(back_populates="source_connection")


class DocumentationTargetORM(TimestampMixin, Base):
    __tablename__ = "documentation_targets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    workspace: Mapped[WorkspaceORM] = relationship(back_populates="documentation_targets")
    candidate_changes: Mapped[list["CandidateChangeORM"]] = relationship(back_populates="documentation_target")
    revisions: Mapped[list["DocumentRevisionORM"]] = relationship(back_populates="documentation_target")


class WorkflowDefinitionORM(TimestampMixin, Base):
    __tablename__ = "workflow_definitions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    workflow_type: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    processing_runs: Mapped[list["ProcessingRunORM"]] = relationship(back_populates="workflow_definition")


class SourceEventORM(Base):
    __tablename__ = "source_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    source_connection_id: Mapped[str | None] = mapped_column(
        ForeignKey("source_connections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    normalized_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)

    project: Mapped[ProjectORM] = relationship(back_populates="source_events")
    source_connection: Mapped[SourceConnectionORM | None] = relationship(back_populates="source_events")
    processing_runs: Mapped[list["ProcessingRunORM"]] = relationship(back_populates="source_event")
    proposals: Mapped[list["ProposalORM"]] = relationship(back_populates="source_event")


class ProcessingRunORM(TimestampMixin, Base):
    __tablename__ = "processing_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_event_id: Mapped[str] = mapped_column(ForeignKey("source_events.id", ondelete="CASCADE"), nullable=False, index=True)
    workflow_definition_id: Mapped[str] = mapped_column(
        ForeignKey("workflow_definitions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    source_event: Mapped[SourceEventORM] = relationship(back_populates="processing_runs")
    workflow_definition: Mapped[WorkflowDefinitionORM] = relationship(back_populates="processing_runs")
    proposals: Mapped[list["ProposalORM"]] = relationship(back_populates="processing_run")


class ProposalORM(TimestampMixin, Base):
    __tablename__ = "proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    processing_run_id: Mapped[str] = mapped_column(ForeignKey("processing_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    source_event_id: Mapped[str] = mapped_column(ForeignKey("source_events.id", ondelete="CASCADE"), nullable=False, index=True)
    review_workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft", index=True)

    processing_run: Mapped[ProcessingRunORM] = relationship(back_populates="proposals")
    source_event: Mapped[SourceEventORM] = relationship(back_populates="proposals")
    review_workspace: Mapped[WorkspaceORM] = relationship(back_populates="proposals")
    candidate_changes: Mapped[list["CandidateChangeORM"]] = relationship(back_populates="proposal", cascade="all, delete-orphan")
    review_decisions: Mapped[list["ReviewDecisionORM"]] = relationship(back_populates="proposal")
    revisions: Mapped[list["DocumentRevisionORM"]] = relationship(back_populates="source_proposal")


class CandidateChangeORM(Base):
    __tablename__ = "candidate_changes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    proposal_id: Mapped[str] = mapped_column(ForeignKey("proposals.id", ondelete="CASCADE"), nullable=False, index=True)
    documentation_target_id: Mapped[str] = mapped_column(
        ForeignKey("documentation_targets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    document_external_id: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    document_path: Mapped[str] = mapped_column(String(512), nullable=False)
    document_title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    base_version_identifier: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    original_content_snapshot: Mapped[str] = mapped_column(Text, nullable=False, default="")
    candidate_content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    diff: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    proposal: Mapped[ProposalORM] = relationship(back_populates="candidate_changes")
    documentation_target: Mapped[DocumentationTargetORM] = relationship(back_populates="candidate_changes")


class ReviewDecisionORM(Base):
    __tablename__ = "review_decisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    proposal_id: Mapped[str] = mapped_column(ForeignKey("proposals.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    decision: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    proposal: Mapped[ProposalORM] = relationship(back_populates="review_decisions")
    user: Mapped[UserORM] = relationship(back_populates="review_decisions")


class DocumentRevisionORM(Base):
    __tablename__ = "document_revisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    documentation_target_id: Mapped[str] = mapped_column(
        ForeignKey("documentation_targets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    document_external_id: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    document_path: Mapped[str] = mapped_column(String(512), nullable=False)
    document_title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    content_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    version_identifier: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    change_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_by_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    source_proposal_id: Mapped[str | None] = mapped_column(ForeignKey("proposals.id", ondelete="SET NULL"), nullable=True, index=True)
    previous_revision_id: Mapped[str | None] = mapped_column(ForeignKey("document_revisions.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)

    documentation_target: Mapped[DocumentationTargetORM] = relationship(back_populates="revisions")
    source_proposal: Mapped[ProposalORM | None] = relationship(back_populates="revisions")
