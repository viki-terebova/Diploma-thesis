// Calls of the backend API. Types come from its OpenAPI description.
import type { components } from "@/api/schema";

type Schemas = components["schemas"];
export type ChangeSummary = Schemas["ChangeSummary"];
export type ChangeDetail = Schemas["ChangeDetail"];
export type FileChange = Schemas["FileChangeOut"];
export type Process = Schemas["Process"];
export type Branch = Schemas["Branch"];
export type Step = Schemas["Step"];
export type Status = Step["status"];
export type Job = Schemas["JobOut"];
export type ModelRequest = Schemas["ModelRequestOut"];
export type Overview = Schemas["Overview"];
export type Card = Schemas["Card"];
export type JobRow = Schemas["JobRow"];
export type ModelOut = Schemas["ModelOut"];
export type Counts = Record<string, number>;

export class ApiError extends Error {
  constructor(message: string, readonly status = 0, readonly body: Record<string, unknown> = {}) {
    super(message);
  }
}

async function send<T>(method: string, path: string, payload?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET" && method !== "HEAD") headers["X-Ariadne"] = "1";
  const init: RequestInit = { method, headers };
  if (payload !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(payload);
  }
  const response = await fetch(path, init);
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`.trim();
    let body: Record<string, unknown> = {};
    try {
      body = await response.json();
      if (typeof body?.message === "string") message = body.message;
    } catch {
      // keep the status line
    }
    throw new ApiError(message, response.status, body);
  }
  return response.json() as Promise<T>;
}

const get = <T,>(path: string) => send<T>("GET", path);

// Sign-in through the backend. Without a session, /api/session answers 401.
export type SignedIn = Schemas["SessionOut"];
export type Session = SignedIn | Schemas["NoSignIn"];
export const SIGN_IN_PATH = "/auth/login";
export const getSession = () => get<Session>("/api/session");
export const signOut = () => send<{ logout_url: string | null }>("POST", "/auth/logout");

export interface ChangeFilters {
  repository?: string;
  outcome?: string;
}

export function changesPath({ repository, outcome }: ChangeFilters = {}): string {
  const params = new URLSearchParams();
  if (repository) params.set("repository", repository);
  if (outcome) params.set("outcome", outcome);
  const query = params.toString();
  return query ? `/api/changes?${query}` : "/api/changes";
}

export const getChanges = (filters: ChangeFilters = {}) => get<ChangeSummary[]>(changesPath(filters));
export const getChange = (code: string) => get<ChangeDetail>(`/api/changes/${code}`);
export const getChangeCounts = (repository: string) =>
  get<Counts>(repository ? `/api/changes/counts?repository=${encodeURIComponent(repository)}` : "/api/changes/counts");
export const getRepositories = () => get<string[]>("/api/repositories");

export interface OverviewFilters {
  team: string;
  repository: string;
}

export function overviewPath({ team, repository }: OverviewFilters): string {
  const params = new URLSearchParams();
  if (team) params.set("team", team);
  if (repository) params.set("repository", repository);
  const query = params.toString();
  return query ? `/api/overview?${query}` : "/api/overview";
}

export const getOverview = (filters: OverviewFilters) => get<Overview>(overviewPath(filters));
export const getJobs = (state: string) => get<JobRow[]>(state ? `/api/jobs?state=${state}` : "/api/jobs");
export const getJobCounts = () => get<Counts>("/api/jobs/counts");
export const getModels = () => get<ModelOut[]>("/api/models");

export type ProposalSummary = Schemas["ProposalSummary"];
export type ProposalDetail = Schemas["ProposalDetail"];
export type ProposalSection = Schemas["SectionOut"];

export function proposalsPath(team: string, states: readonly string[]): string {
  const params = new URLSearchParams();
  if (team) params.set("team", team);
  for (const state of states) params.append("state", state);
  const query = params.toString();
  return query ? `/api/proposals?${query}` : "/api/proposals";
}

export const getTeams = () => get<string[]>("/api/teams");
export const getProposalCounts = (team: string) =>
  get<Counts>(team ? `/api/proposals/counts?team=${encodeURIComponent(team)}` : "/api/proposals/counts");
export const getProposals = (team: string, states: readonly string[]) => get<ProposalSummary[]>(proposalsPath(team, states));
export const getProposal = (code: string, version?: string | null) =>
  get<ProposalDetail>(version ? `/api/proposals/${code}/versions/${version}` : `/api/proposals/${code}`);

// Actions of the reviewer. Each sends the revision the reviewer saw.
export interface UnsafeFinding {
  line: number;
  kind: "secret" | "link" | string;
  detail: string;
}

export const editSection = (code: string, sectionId: string, revision: number, finalText: string | null) =>
  send<ProposalDetail>("PUT", `/api/proposals/${code}/sections/${encodeURIComponent(sectionId)}`,
                       { revision, final_text: finalText });
export type JobAccepted = Schemas["JobAccepted"];

export const acceptProposal = (code: string, revision: number) =>
  send<JobAccepted>("POST", `/api/proposals/${code}/accept`, { revision });
export type Rejection =
  | { reason: "no_documentation_needed"; comment: string | null }
  | { reason: "wrong_place"; comment: string | null; place: string };

export const rejectProposal = (code: string, revision: number, rejection: Rejection) =>
  send<ProposalDetail>("POST", `/api/proposals/${code}/reject`, { revision, ...rejection });
// The documents a reviewer can name for the wrong place, as target:path.
export const getDocuments = () => get<string[]>("/api/documents");

// Another attempt at what failed, or closing a failed proposal.
export const retryProposal = (code: string, revision: number) =>
  send<JobAccepted>("POST", `/api/proposals/${code}/retry`, { revision });
export const cancelProposal = (code: string, revision: number) =>
  send<ProposalDetail>("POST", `/api/proposals/${code}/cancel`, { revision });
// A new proposal for an outdated one, from the current text of its document.
export const reprocessProposal = (code: string, revision: number) =>
  send<JobAccepted>("POST", `/api/proposals/${code}/reprocess`, { revision });
// A new version of a proposal from the reviewer's answers to the questions of the model.
export type Answer = Schemas["AnswerIn"];
export const answerProposal = (code: string, revision: number, answers: Answer[]) =>
  send<JobAccepted>("POST", `/api/proposals/${code}/answers`, { revision, answers });
// A new version of a proposal whose text is wrong, from the reviewer's comment and edits.
export const requestNewVersion = (code: string, revision: number, comment: string) =>
  send<JobAccepted>("POST", `/api/proposals/${code}/new-version`, { revision, comment });
export const retryChange = (code: string) => send<JobAccepted>("POST", `/api/changes/${code}/retry`);

export function retryCard(card: Card): Promise<JobAccepted> {
  switch (card.kind) {
    case "trigger":
      return send<JobAccepted>("POST", `/api/triggers/${card.code}/retry`);
    case "change":
      return retryChange(card.code ?? "");
    case "document":
      return send<JobAccepted>("POST", `/api/document-results/${card.id}/retry`);
    case "proposal":
      return retryProposal(card.code ?? "", card.revision ?? 0);
  }
}
