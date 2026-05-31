from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ariadne_doc_assistant.storage.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class WorkspaceORM(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    projects: Mapped[list["ProjectORM"]] = relationship(back_populates="workspace")
    documentation_targets: Mapped[list["DocumentationTargetORM"]] = relationship(back_populates="workspace")


class ProjectORM(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    workspace: Mapped[WorkspaceORM] = relationship(back_populates="projects")
    source_events: Mapped[list["SourceEventORM"]] = relationship(back_populates="project")


class DocumentationTargetORM(Base):
    __tablename__ = "documentation_targets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False, default="local_markdown")
    docs_path: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    workspace: Mapped[WorkspaceORM] = relationship(back_populates="documentation_targets")
    proposals: Mapped[list["ProposalORM"]] = relationship(back_populates="documentation_target")
    revisions: Mapped[list["DocumentRevisionORM"]] = relationship(back_populates="documentation_target")


class SourceEventORM(Base):
    __tablename__ = "source_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    project: Mapped[ProjectORM] = relationship(back_populates="source_events")
    proposals: Mapped[list["ProposalORM"]] = relationship(back_populates="source_event")


class ProposalORM(Base):
    __tablename__ = "proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_event_id: Mapped[str] = mapped_column(ForeignKey("source_events.id", ondelete="CASCADE"), nullable=False)
    documentation_target_id: Mapped[str] = mapped_column(
        ForeignKey("documentation_targets.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_path: Mapped[str] = mapped_column(String(512), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ready_for_review")
    original_content: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_content: Mapped[str] = mapped_column(Text, nullable=False)
    diff: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    source_event: Mapped[SourceEventORM] = relationship(back_populates="proposals")
    documentation_target: Mapped[DocumentationTargetORM] = relationship(back_populates="proposals")
    revisions: Mapped[list["DocumentRevisionORM"]] = relationship(back_populates="proposal")


class DocumentRevisionORM(Base):
    __tablename__ = "document_revisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    documentation_target_id: Mapped[str] = mapped_column(
        ForeignKey("documentation_targets.id", ondelete="CASCADE"),
        nullable=False,
    )
    proposal_id: Mapped[str | None] = mapped_column(ForeignKey("proposals.id", ondelete="SET NULL"), nullable=True)
    document_path: Mapped[str] = mapped_column(String(512), nullable=False)
    content_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    change_type: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    documentation_target: Mapped[DocumentationTargetORM] = relationship(back_populates="revisions")
    proposal: Mapped[ProposalORM | None] = relationship(back_populates="revisions")
