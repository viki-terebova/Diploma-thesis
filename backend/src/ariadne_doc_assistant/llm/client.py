from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class DocumentationUpdate:
    summary: str
    rationale: str
    candidate_content: str


class LLMClient:
    def generate_documentation_update(
        self,
        *,
        source_summary: str,
        document_content: str,
        document_path: str,
    ) -> DocumentationUpdate:
        raise NotImplementedError


class DummyLLM(LLMClient):
    def generate_documentation_update(
        self,
        *,
        source_summary: str,
        document_content: str,
        document_path: str,
    ) -> DocumentationUpdate:
        marker_start = "<!-- ARIADNE:PATCH-START -->"
        marker_end = "<!-- ARIADNE:PATCH-END -->"
        generated_section = (
            f"{marker_start}\n"
            "## Proposed Documentation Update\n\n"
            "### Change summary\n"
            f"{source_summary.strip() or 'A source change was submitted for documentation review.'}\n\n"
            "### Suggested documentation work\n"
            f"- Review `{document_path}` against the submitted change.\n"
            "- Confirm examples, setup notes, and user-facing behavior remain accurate.\n"
            "- Replace this deterministic draft with final wording during review if needed.\n"
            f"{marker_end}"
        )

        if marker_start in document_content and marker_end in document_content:
            before = document_content.split(marker_start, 1)[0].rstrip()
            after = document_content.split(marker_end, 1)[1].lstrip()
            candidate = f"{before}\n\n{generated_section}\n"
            if after:
                candidate = f"{candidate}\n{after}"
        else:
            candidate = f"{document_content.rstrip()}\n\n{generated_section}\n"

        return DocumentationUpdate(
            summary="Ariadne prepared a deterministic documentation update candidate.",
            rationale="The candidate is based on the normalized source event and the selected Markdown document.",
            candidate_content=candidate,
        )
