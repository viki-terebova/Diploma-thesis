from __future__ import annotations

import difflib
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ariadne_doc_assistant.connectors.documentation import LocalMarkdownConnector
from ariadne_doc_assistant.storage.orm import (
    DocumentRevisionORM,
    DocumentationTargetORM,
    ProjectORM,
    ProposalORM,
    SourceEventORM,
    WorkspaceORM,
)


DEMO_WORKSPACE_ID = "demo-workspace"
DEMO_PROJECT_ID = "demo-project"
DEMO_TARGET_ID = "sample-docs"


class DemoWorkflow:
    def __init__(self, session: Session, project_root: Path) -> None:
        self.session = session
        self.project_root = project_root
        self.docs = LocalMarkdownConnector(project_root)

    def ensure_demo_data(self) -> None:
        if self.session.get(WorkspaceORM, DEMO_WORKSPACE_ID) is None:
            self.session.add(WorkspaceORM(id=DEMO_WORKSPACE_ID, name="Ariadne Demo Workspace"))
        if self.session.get(ProjectORM, DEMO_PROJECT_ID) is None:
            self.session.add(ProjectORM(id=DEMO_PROJECT_ID, workspace_id=DEMO_WORKSPACE_ID, name="Demo software project"))
        if self.session.get(DocumentationTargetORM, DEMO_TARGET_ID) is None:
            self.session.add(
                DocumentationTargetORM(
                    id=DEMO_TARGET_ID,
                    workspace_id=DEMO_WORKSPACE_ID,
                    name="Sample Markdown docs",
                    target_type="local_markdown",
                    docs_path="sample_docs",
                )
            )
        self.session.commit()

    def process_event(self, source_event_id: str) -> ProposalORM:
        source_event = self.session.get(SourceEventORM, source_event_id)
        if source_event is None:
            raise LookupError("Source event not found")

        target = self.session.get(DocumentationTargetORM, DEMO_TARGET_ID)
        if target is None:
            raise LookupError("Documentation target not found")

        document = self.docs.first_matching_document(target.docs_path, f"{source_event.title} {source_event.summary}")
        original = str(document["content"])
        proposed = self._build_proposed_content(original, source_event)

        proposal = ProposalORM(
            id=str(uuid4()),
            source_event_id=source_event.id,
            documentation_target_id=target.id,
            document_path=str(document["path"]),
            title=f"Update {document['path']} for: {source_event.title}",
            status="ready_for_review",
            original_content=original,
            proposed_content=proposed,
            diff=self._diff(original, proposed, str(document["path"])),
        )
        self.session.add(proposal)
        self.session.commit()
        return self.get_proposal(proposal.id)

    def accept_proposal(self, proposal_id: str) -> ProposalORM:
        proposal = self.get_proposal(proposal_id)
        if proposal.status == "rejected":
            raise ValueError("Rejected proposal cannot be accepted")
        if proposal.status != "accepted":
            self.docs.write_document(
                proposal.documentation_target.docs_path,
                proposal.document_path,
                proposal.proposed_content,
            )
            self.session.add(
                DocumentRevisionORM(
                    id=str(uuid4()),
                    documentation_target_id=proposal.documentation_target_id,
                    proposal_id=proposal.id,
                    document_path=proposal.document_path,
                    content_snapshot=proposal.proposed_content,
                    change_type="accepted_proposal",
                )
            )
            proposal.status = "accepted"
            self.session.commit()
        return self.get_proposal(proposal.id)

    def reject_proposal(self, proposal_id: str) -> ProposalORM:
        proposal = self.get_proposal(proposal_id)
        if proposal.status == "accepted":
            raise ValueError("Accepted proposal cannot be rejected")
        proposal.status = "rejected"
        self.session.commit()
        return self.get_proposal(proposal.id)

    def get_proposal(self, proposal_id: str) -> ProposalORM:
        proposal = self.session.scalar(
            select(ProposalORM)
            .where(ProposalORM.id == proposal_id)
            .options(
                selectinload(ProposalORM.source_event),
                selectinload(ProposalORM.documentation_target),
            )
        )
        if proposal is None:
            raise LookupError("Proposal not found")
        return proposal

    def _build_proposed_content(self, original: str, source_event: SourceEventORM) -> str:
        marker_start = "<!-- ARIADNE:DEMO-UPDATE-START -->"
        marker_end = "<!-- ARIADNE:DEMO-UPDATE-END -->"
        block = (
            f"{marker_start}\n"
            "## Ariadne Suggested Update\n\n"
            f"Source change: {source_event.title}\n\n"
            f"{source_event.summary}\n"
            f"{marker_end}"
        )
        if marker_start in original and marker_end in original:
            before = original.split(marker_start, 1)[0].rstrip()
            after = original.split(marker_end, 1)[1].lstrip()
            return f"{before}\n\n{block}\n" + (f"\n{after}" if after else "")
        return f"{original.rstrip()}\n\n{block}\n"

    def _diff(self, original: str, proposed: str, document_path: str) -> str:
        return "".join(
            difflib.unified_diff(
                original.splitlines(keepends=True),
                proposed.splitlines(keepends=True),
                fromfile=f"a/{document_path}",
                tofile=f"b/{document_path}",
            )
        )
