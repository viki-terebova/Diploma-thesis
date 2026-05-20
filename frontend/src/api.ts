export type Workspace = {
  id: string;
  name: string;
  slug: string;
  description: string;
};

export type Project = {
  id: string;
  workspace_id: string;
  name: string;
  slug: string;
  description: string;
  default_branch: string;
  is_active: boolean;
};

export type DocumentationTarget = {
  id: string;
  workspace_id: string;
  type: string;
  name: string;
  config: Record<string, unknown>;
  is_active: boolean;
};

export type SourceEvent = {
  id: string;
  project_id: string;
  source_connection_id: string | null;
  event_type: string;
  title: string;
  raw_payload: Record<string, unknown>;
  normalized_summary: string;
  created_at: string;
};

export type CandidateChange = {
  id: string;
  documentation_target_id: string;
  documentation_target: DocumentationTarget | null;
  document_external_id: string;
  document_path: string;
  document_title: string;
  base_version_identifier: string;
  original_content_snapshot: string;
  candidate_content: string;
  diff: string;
};

export type Proposal = {
  id: string;
  source_event_id: string;
  review_workspace_id: string;
  review_workspace: Workspace | null;
  title: string;
  summary: string;
  rationale: string;
  status: "draft" | "ready_for_review" | "accepted" | "rejected";
  created_at: string;
  updated_at: string;
  source_event: SourceEvent | null;
  candidate_changes: CandidateChange[];
};

export type DocumentSummary = {
  document_external_id: string;
  document_path: string;
  document_title: string;
  score: number;
};

export type DocumentDetail = DocumentSummary & {
  content: string;
  version_identifier: string;
};

export type DocumentRevision = {
  id: string;
  documentation_target_id: string;
  document_external_id: string;
  document_path: string;
  document_title: string;
  change_type: string;
  version_identifier: string;
  created_at: string;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {})
    },
    ...init
  });
  if (!response.ok) {
    const message = await response.text();
    throw new Error(message || response.statusText);
  }
  return response.json() as Promise<T>;
}

export const api = {
  workspaces: () => request<Workspace[]>("/api/workspaces"),
  projects: () => request<Project[]>("/api/projects"),
  documentationTargets: () => request<DocumentationTarget[]>("/api/documentation-targets"),
  proposals: () => request<Proposal[]>("/api/proposals"),
  proposal: (id: string) => request<Proposal>(`/api/proposals/${id}`),
  acceptProposal: (id: string, comment = "") =>
    request<Proposal>(`/api/proposals/${id}/accept`, {
      method: "POST",
      body: JSON.stringify({ comment })
    }),
  rejectProposal: (id: string, comment = "") =>
    request<Proposal>(`/api/proposals/${id}/reject`, {
      method: "POST",
      body: JSON.stringify({ comment })
    }),
  createSourceEvent: (projectId: string, title: string, summary: string) =>
    request<SourceEvent>("/api/source-events", {
      method: "POST",
      body: JSON.stringify({
        project_id: projectId,
        event_type: "manual_event",
        title,
        normalized_summary: summary,
        raw_payload: { title, summary }
      })
    }),
  processSourceEvent: (id: string) => request<Proposal>(`/api/source-events/${id}/process`, { method: "POST" }),
  documents: (targetId: string, q = "") =>
    request<DocumentSummary[]>(`/api/documentation-targets/${targetId}/documents?q=${encodeURIComponent(q)}`),
  document: (targetId: string, documentId: string) =>
    request<DocumentDetail>(`/api/documentation-targets/${targetId}/documents/${encodeURIComponent(documentId)}`),
  updateDocument: (targetId: string, documentId: string, content: string) =>
    request<DocumentDetail>(`/api/documentation-targets/${targetId}/documents/${encodeURIComponent(documentId)}`, {
      method: "PUT",
      body: JSON.stringify({ content })
    }),
  revisions: (targetId?: string, documentId?: string) => {
    const params = new URLSearchParams();
    if (targetId) params.set("documentation_target_id", targetId);
    if (documentId) params.set("document_external_id", documentId);
    return request<DocumentRevision[]>(`/api/document-revisions?${params.toString()}`);
  }
};
