from __future__ import annotations

import difflib
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ariadne_doc_assistant.connectors.documentation import MarkdownDirectoryDocumentationConnector
from ariadne_doc_assistant.llm.client import DummyLLM
from ariadne_doc_assistant.storage.orm import (
    CandidateChangeORM,
    DocumentRevisionORM,
    DocumentationTargetORM,
    ProcessingRunORM,
    ProjectORM,
    ProposalORM,
    ReviewDecisionORM,
    SourceConnectionORM,
    SourceEventORM,
    UserORM,
    WorkflowDefinitionORM,
    WorkspaceMembershipORM,
    WorkspaceORM,
    utc_now,
)


DEMO_USER_ID = "00000000-0000-4000-8000-000000000001"
DEMO_WORKSPACE_ID = "00000000-0000-4000-8000-000000000002"
DEMO_PROJECT_ID = "00000000-0000-4000-8000-000000000003"
DEMO_SOURCE_CONNECTION_ID = "00000000-0000-4000-8000-000000000004"
DEMO_DOCUMENTATION_TARGET_ID = "00000000-0000-4000-8000-000000000005"
DEMO_WORKFLOW_ID = "00000000-0000-4000-8000-000000000006"
DEMO_MEMBERSHIP_ID = "00000000-0000-4000-8000-000000000007"


class AriadneService:
    def __init__(self, session: Session, project_root: Path) -> None:
        self.session = session
        self.project_root = project_root
        self.documentation_connector = MarkdownDirectoryDocumentationConnector(project_root)
        self.llm = DummyLLM()

    def ensure_demo_data(self) -> None:
        if self.session.get(UserORM, DEMO_USER_ID) is None:
            self.session.add(
                UserORM(
                    id=DEMO_USER_ID,
                    name="Demo Admin",
                    email="demo@ariadne.local",
                    password_hash=None,
                    is_active=True,
                )
            )
        if self.session.get(WorkspaceORM, DEMO_WORKSPACE_ID) is None:
            self.session.add(
                WorkspaceORM(
                    id=DEMO_WORKSPACE_ID,
                    name="Ariadne Demo Workspace",
                    slug="ariadne-demo",
                    description="Local workspace used by the Ariadne demo flow.",
                )
            )
        if self.session.get(WorkspaceMembershipORM, DEMO_MEMBERSHIP_ID) is None:
            self.session.add(
                WorkspaceMembershipORM(
                    id=DEMO_MEMBERSHIP_ID,
                    user_id=DEMO_USER_ID,
                    workspace_id=DEMO_WORKSPACE_ID,
                    role="admin",
                )
            )
        if self.session.get(ProjectORM, DEMO_PROJECT_ID) is None:
            self.session.add(
                ProjectORM(
                    id=DEMO_PROJECT_ID,
                    workspace_id=DEMO_WORKSPACE_ID,
                    name="Ariadne Backend",
                    slug="ariadne-backend",
                    description="Demo project that emits manual source events.",
                    default_branch="main",
                    is_active=True,
                )
            )
        if self.session.get(SourceConnectionORM, DEMO_SOURCE_CONNECTION_ID) is None:
            self.session.add(
                SourceConnectionORM(
                    id=DEMO_SOURCE_CONNECTION_ID,
                    project_id=DEMO_PROJECT_ID,
                    type="manual",
                    name="Manual source event",
                    config={},
                    is_active=True,
                )
            )
        if self.session.get(DocumentationTargetORM, DEMO_DOCUMENTATION_TARGET_ID) is None:
            self.session.add(
                DocumentationTargetORM(
                    id=DEMO_DOCUMENTATION_TARGET_ID,
                    workspace_id=DEMO_WORKSPACE_ID,
                    type="markdown_directory",
                    name="Sample Markdown documentation",
                    config={"repository_path": "sample_docs", "docs_root": ".", "default_branch": "main"},
                    is_active=True,
                )
            )
        if self.session.get(WorkflowDefinitionORM, DEMO_WORKFLOW_ID) is None:
            self.session.add(
                WorkflowDefinitionORM(
                    id=DEMO_WORKFLOW_ID,
                    name="Code change documentation update",
                    workflow_type="code_change_documentation_update",
                    description="Simple workflow that searches Markdown docs and prepares a review proposal.",
                    config={},
                    is_active=True,
                )
            )
        self.session.commit()

    def process_source_event(self, source_event_id: str) -> ProposalORM:
        source_event = self.session.get(SourceEventORM, source_event_id)
        if source_event is None:
            raise LookupError("Source event not found")

        workflow = self.session.scalar(
            select(WorkflowDefinitionORM)
            .where(WorkflowDefinitionORM.is_active.is_(True))
            .order_by(WorkflowDefinitionORM.created_at.asc())
        )
        if workflow is None:
            raise LookupError("No active workflow definition is configured")

        run = ProcessingRunORM(
            id=str(uuid4()),
            source_event_id=source_event.id,
            workflow_definition_id=workflow.id,
            status="running",
            started_at=utc_now(),
        )
        self.session.add(run)
        self.session.flush()

        try:
            target = self._select_documentation_target(source_event)
            document = self._select_document(target, source_event)
            llm_output = self.llm.generate_documentation_update(
                source_summary=source_event.normalized_summary,
                document_content=str(document["content"]),
                document_path=str(document["document_path"]),
            )

            proposal = ProposalORM(
                id=str(uuid4()),
                processing_run_id=run.id,
                source_event_id=source_event.id,
                review_workspace_id=target.workspace_id,
                title=f"Update documentation for: {source_event.title}",
                summary=llm_output.summary,
                rationale=llm_output.rationale,
                status="ready_for_review",
            )
            self.session.add(proposal)
            self.session.flush()

            candidate = CandidateChangeORM(
                id=str(uuid4()),
                proposal_id=proposal.id,
                documentation_target_id=target.id,
                document_external_id=str(document["document_external_id"]),
                document_path=str(document["document_path"]),
                document_title=str(document["document_title"]),
                base_version_identifier=str(document["version_identifier"]),
                original_content_snapshot=str(document["content"]),
                candidate_content=llm_output.candidate_content,
                diff=self._make_diff(
                    str(document["content"]),
                    llm_output.candidate_content,
                    str(document["document_path"]),
                ),
            )
            self.session.add(candidate)
            run.status = "completed"
            run.finished_at = utc_now()
            self.session.commit()
            return self.get_proposal(proposal.id)
        except Exception as exc:
            run.status = "failed"
            run.error_message = str(exc)
            run.finished_at = utc_now()
            self.session.commit()
            raise

    def accept_proposal(self, proposal_id: str, *, user_id: str, comment: str = "") -> ProposalORM:
        proposal = self.get_proposal(proposal_id)
        self._require_workspace_role(user_id, proposal.review_workspace_id, {"reviewer", "admin"})

        if proposal.status == "accepted":
            return proposal
        if proposal.status == "rejected":
            raise ValueError("Rejected proposals cannot be accepted")

        for change in proposal.candidate_changes:
            target = change.documentation_target
            self.documentation_connector.write_document(target.config, change.document_external_id, change.candidate_content)
            revision = DocumentRevisionORM(
                id=str(uuid4()),
                documentation_target_id=target.id,
                document_external_id=change.document_external_id,
                document_path=change.document_path,
                document_title=change.document_title,
                content_snapshot=change.candidate_content,
                version_identifier=self.documentation_connector.get_version(target.config, change.document_external_id),
                change_type="accepted_proposal",
                created_by_user_id=user_id,
                source_proposal_id=proposal.id,
                previous_revision_id=self._previous_revision_id(target.id, change.document_external_id),
            )
            self.session.add(revision)

        self.session.add(
            ReviewDecisionORM(
                id=str(uuid4()),
                proposal_id=proposal.id,
                user_id=user_id,
                decision="accept",
                comment=comment,
            )
        )
        proposal.status = "accepted"
        self.session.commit()
        return self.get_proposal(proposal.id)

    def reject_proposal(self, proposal_id: str, *, user_id: str, comment: str = "") -> ProposalORM:
        proposal = self.get_proposal(proposal_id)
        self._require_workspace_role(user_id, proposal.review_workspace_id, {"reviewer", "admin"})

        if proposal.status == "accepted":
            raise ValueError("Accepted proposals cannot be rejected")
        proposal.status = "rejected"
        self.session.add(
            ReviewDecisionORM(
                id=str(uuid4()),
                proposal_id=proposal.id,
                user_id=user_id,
                decision="reject",
                comment=comment,
            )
        )
        self.session.commit()
        return self.get_proposal(proposal.id)

    def list_documents(self, target: DocumentationTargetORM, query: str = "") -> list[dict]:
        return self.documentation_connector.search_documents(target.config, query)

    def read_document(self, target: DocumentationTargetORM, document_external_id: str) -> dict:
        return self.documentation_connector.read_document(target.config, document_external_id)

    def write_manual_document(
        self,
        target: DocumentationTargetORM,
        document_external_id: str,
        content: str,
        *,
        user_id: str,
    ) -> dict:
        self._require_workspace_role(user_id, target.workspace_id, {"editor", "admin"})
        written = self.documentation_connector.write_document(target.config, document_external_id, content)
        revision = DocumentRevisionORM(
            id=str(uuid4()),
            documentation_target_id=target.id,
            document_external_id=str(written["document_external_id"]),
            document_path=str(written["document_path"]),
            document_title=Path(str(written["document_path"])).stem.replace("-", " ").title(),
            content_snapshot=content,
            version_identifier=str(written["version_identifier"]),
            change_type="manual_edit",
            created_by_user_id=user_id,
            previous_revision_id=self._previous_revision_id(target.id, str(written["document_external_id"])),
        )
        self.session.add(revision)
        self.session.commit()
        return self.documentation_connector.read_document(target.config, str(written["document_external_id"]))

    def get_proposal(self, proposal_id: str) -> ProposalORM:
        proposal = self.session.scalar(
            select(ProposalORM)
            .where(ProposalORM.id == proposal_id)
            .options(
                selectinload(ProposalORM.source_event),
                selectinload(ProposalORM.review_workspace),
                selectinload(ProposalORM.candidate_changes).selectinload(CandidateChangeORM.documentation_target),
                selectinload(ProposalORM.review_decisions),
            )
        )
        if proposal is None:
            raise LookupError("Proposal not found")
        return proposal

    def _select_documentation_target(self, source_event: SourceEventORM) -> DocumentationTargetORM:
        project = self.session.get(ProjectORM, source_event.project_id)
        workspace_id = project.workspace_id if project else DEMO_WORKSPACE_ID
        target = self.session.scalar(
            select(DocumentationTargetORM)
            .where(DocumentationTargetORM.workspace_id == workspace_id, DocumentationTargetORM.is_active.is_(True))
            .order_by(DocumentationTargetORM.created_at.asc())
        )
        if target is None:
            raise LookupError("No active documentation target is configured")
        return target

    def _select_document(self, target: DocumentationTargetORM, source_event: SourceEventORM) -> dict:
        query = f"{source_event.title} {source_event.normalized_summary}"
        matches = self.documentation_connector.search_documents(target.config, query)
        if not matches:
            matches = self.documentation_connector.search_documents(target.config, "")
        if not matches:
            raise LookupError("No Markdown documents found in the documentation target")
        return self.documentation_connector.read_document(target.config, str(matches[0]["document_external_id"]))

    def _require_workspace_role(self, user_id: str, workspace_id: str, allowed_roles: set[str]) -> None:
        membership = self.session.scalar(
            select(WorkspaceMembershipORM).where(
                WorkspaceMembershipORM.user_id == user_id,
                WorkspaceMembershipORM.workspace_id == workspace_id,
            )
        )
        if membership is None or membership.role not in allowed_roles:
            raise PermissionError("User does not have the required workspace role")

    def _previous_revision_id(self, target_id: str, document_external_id: str) -> str | None:
        revision = self.session.scalar(
            select(DocumentRevisionORM)
            .where(
                DocumentRevisionORM.documentation_target_id == target_id,
                DocumentRevisionORM.document_external_id == document_external_id,
            )
            .order_by(DocumentRevisionORM.created_at.desc())
        )
        return revision.id if revision else None

    def _make_diff(self, original: str, candidate: str, document_path: str) -> str:
        return "".join(
            difflib.unified_diff(
                original.splitlines(keepends=True),
                candidate.splitlines(keepends=True),
                fromfile=f"a/{document_path}",
                tofile=f"b/{document_path}",
            )
        )
