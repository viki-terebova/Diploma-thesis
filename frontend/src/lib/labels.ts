// Readable English labels for the values of the API. An unknown value is shown as it is.
import type { Branch, ChangeDetail, Step } from "@/api/client";

const STEPS: Record<string, string> = {
  receive: "Receive",
  extract: "Extract key changes",
  mask: "Mask",
  resolve: "Choose sections",
  load: "Load",
  generate: "Generate",
  check: "Check",
  route: "Route",
  review: "Review",
  apply: "Apply",
};

const CHANGE_OUTCOMES: Record<string, string> = {
  no_key_change: "No key change",
  no_documentation_change_needed: "No documentation change needed",
  documentation_gap: "Documentation gap",
  documents_processed: "Documents processed",
  unprocessed: "Unprocessed",
};

const ENDS: Record<string, string> = {
  ...CHANGE_OUTCOMES,
  no_edit_needed: "No edit needed",
  accepted: "Accepted",
  rejected: "Rejected",
  outdated: "Outdated",
  superseded: "Superseded",
  not_needed: "Not needed",
};

const STATUSES: Record<Step["status"], string> = {
  done: "done",
  waiting: "waiting",
  failed: "failed",
  by_hand: "by hand",
  not_yet: "not yet",
};

export const CHANGE_OUTCOME_VALUES = Object.keys(CHANGE_OUTCOMES);
export const IN_PROGRESS = "in_progress";

export const stepLabel = (name: string) => STEPS[name] ?? name;
export const statusLabel = (status: Step["status"]) => STATUSES[status] ?? status;
export const changeOutcomeLabel = (outcome: string | null) => (outcome === null ? "In progress" : CHANGE_OUTCOMES[outcome] ?? outcome);
export const endLabel = (end: string) => ENDS[end] ?? end;

export function waitingText(step: Step): string {
  const team = step.team ? ` by ${step.team}` : "";
  switch (step.waiting_for) {
    case "job_queued":
      return "Queued";
    case "job_running":
      return "Running";
    case "job_retry":
      return "Retrying after an error";
    case "review":
      return `Waiting for review${team}`;
    case "answer":
      return step.team ? `Waiting for an answer from ${step.team}` : "Waiting for an answer";
    case "new_version":
      return "Preparing a new version";
    case "deployment":
      return "Waiting for deployment";
    case "write":
      return "Being written";
    default:
      return step.waiting_for ?? "Waiting";
  }
}

export const shortVersion = (version: string) => version.slice(0, 7);

export const shortTime = (value: string) => {
  const time = new Date(value);
  const thisYear = time.getFullYear() === new Date().getFullYear();
  return time.toLocaleString(undefined, {
    day: "numeric", month: "short", year: thisYear ? undefined : "numeric", hour: "2-digit", minute: "2-digit",
  });
};

const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

function finishedSummary(step: Step, change: ChangeDetail): string {
  switch (step.name) {
    case "receive": {
      if (change.triggers.length === 0) return "";
      const newest = change.triggers.reduce((a, b) => (b.received_at > a.received_at ? b : a)).code;
      return change.triggers.length === 1 ? newest : `${newest} (${change.triggers.length} triggers)`;
    }
    case "extract": {
      const withKeys = new Set(change.key_changes.map((k) => k.file));
      const code = change.file_changes.filter((f) => !withKeys.has(f.file)).length;
      const keys = count(change.key_changes.length, "key change", "key changes");
      const changes = code === 0 ? keys : `${keys}, ${count(code, "code change", "code changes")}`;
      return `${changes} in ${count(change.changed_files.length, "file", "files")}`;
    }
    case "mask": {
      const masked = change.key_changes.filter((k) => k.masked).length;
      return masked === 0 ? "Nothing to mask" : `${count(masked, "value", "values")} masked`;
    }
    case "resolve": {
      const affected = change.candidates.filter((c) => c.selected).length;
      return `${affected} of ${count(change.candidates.length, "section", "sections")} affected`;
    }
    case "review":
      return "Reviewed";
    case "apply":
      return "Written";
    default:
      return "";
  }
}

const attempt = (step: Step) =>
  step.attempt && step.max_attempts ? `attempt ${step.attempt} of ${step.max_attempts}` : "";

function problem(step: Step): string {
  if (step.status === "failed") return step.reason ? `Failed: ${step.reason}` : "Failed";
  if (step.status === "by_hand") return step.reason ? `By hand: ${step.reason}` : "By hand";
  const text = waitingText(step);
  const tried = step.waiting_for?.startsWith("job_") && attempt(step) ? `, ${attempt(step)}` : "";
  return step.waiting_for === "job_retry" && step.reason ? `${text}${tried}: ${step.reason}` : `${text}${tried}`;
}

export const activityText = (step: Step) => `Step ${step.step} ${stepLabel(step.name)}: ${problem(step)}`;

export function stepSummary(step: Step, change?: ChangeDetail): string {
  if (step.status === "done") return change ? finishedSummary(step, change) : "";
  if (step.status === "not_yet") return "";
  return problem(step);
}

export function documentSummary(branch: Branch): string {
  const stuck = branch.steps.find((s) => s.status === "failed" || s.status === "by_hand")
    ?? (branch.end ? undefined : branch.steps.find((s) => s.status === "waiting"));
  if (stuck) return problem(stuck);
  if (branch.end) return endLabel(branch.end);
  return branch.steps.every((s) => s.status === "done") ? "Done" : "In progress";
}


const PROPOSAL_STATES: Record<string, string> = {
  draft: "Being prepared",
  ready_for_review: "Ready for review",
  needs_context: "Waiting for an answer",
  waiting_for_deployment: "Waiting for deployment",
  applying: "Being written",
  apply_failed: "Write failed",
  accepted: "Accepted",
  rejected: "Rejected",
  outdated: "Outdated",
  superseded: "Superseded",
  not_needed: "Not needed",
};

export function proposalStateLabel(state: string, failureReason?: string | null): string {
  if (state === "draft" && failureReason) return "Could not be prepared";
  return PROPOSAL_STATES[state] ?? state;
}

export const NO_ACCEPT_LABEL = "Why it cannot be accepted";

const REPLAY_NOT_ACCEPTED =
  "Replay of a past commit for evaluation: Ariadne never writes it to the documentation, so it cannot be accepted " +
  "and no new version can be requested.";

export function noAcceptReason(state: string, replay: boolean): string | null {
  if (replay) {
    if (state === "ready_for_review") return `${REPLAY_NOT_ACCEPTED} You can still reject it.`;
    if (state === "needs_context") return `${REPLAY_NOT_ACCEPTED} Its questions cannot be answered either. You can still reject it.`;
    if (state === "draft") return REPLAY_NOT_ACCEPTED;
    return null;
  }
  if (state === "needs_context") return "Answer the questions below first. Ariadne then prepares a new version you can accept.";
  if (state === "draft") return "Ariadne is preparing this version. It can be accepted once it is ready for review.";
  return null;
}

export const countOf = (counts: Record<string, number> | undefined, states: readonly string[]) =>
  counts ? (states.length === 0 ? Object.values(counts) : states.map((s) => counts[s] ?? 0)).reduce((a, b) => a + b, 0) : undefined;

const KINDS: Record<string, string> = { trigger: "Trigger", change: "Change", document: "Document", proposal: "Proposal" };
export const cardKindLabel = (kind: string) => KINDS[kind] ?? kind;

export const reasonKindLabel = (kind: string | null) => (kind === "by_hand" ? "By hand" : "Failed");

const STEP_NAMES: Record<string, string> = { select_sections: "Choose sections", generate: "Generate" };
export const modelStepsLabel = (steps: readonly string[]) => steps.map((s) => STEP_NAMES[s] ?? s).join(", ");

export const JOB_FILTERS = [
  { label: "Queued", state: "waiting" },
  { label: "Running", state: "taken" },
  { label: "Failed", state: "failed" },
  { label: "Done", state: "done" },
  { label: "All", state: "" },
] as const;

export const STATE_FILTERS = [
  { key: "to_review", label: "To review", states: ["ready_for_review", "needs_context"] },
  { key: "being_prepared", label: "Being prepared", states: ["draft"] },
  { key: "being_written", label: "Being written", states: ["applying", "apply_failed", "waiting_for_deployment"] },
  { key: "closed", label: "Closed", states: ["accepted", "rejected", "outdated", "superseded", "not_needed"] },
  { key: "all", label: "All", states: [] },
] as const;

const PROBLEMS: Record<string, string> = {
  correctness: "Correctness",
  completeness: "Completeness",
  up_to_dateness: "Up-to-dateness",
  findability: "Findability",
  organization: "Organization",
  readability: "Readability",
  maintainability: "Maintainability",
  usefulness: "Usefulness",
};

export const problemLabel = (problem: string) => PROBLEMS[problem] ?? problem;

const VERSION_REASONS: Record<string, string> = {
  first: "First version",
  answer: "After an answer",
  wrong_text: "Wrong text",
  changed_context: "Changed context",
};

export const versionReasonLabel = (reason: string) => VERSION_REASONS[reason] ?? reason;

const HINT_OUTCOMES: Record<string, string> = {
  added: "Added to this proposal",
  in_another_proposal: "Edited in another proposal",
  could_not_be_prepared: "Its edit could not be prepared",
  only_shown: "Only shown",
};

export const hintOutcomeLabel = (outcome: string) => HINT_OUTCOMES[outcome] ?? outcome;

const MARKINGS: Record<string, string> = {
  observation: "Observation",
  suggestion_to_verify: "Suggestion to verify",
  added_by_check: "Added by check",
};

export const markingLabel = (kind: string) => MARKINGS[kind] ?? kind;

export const isDeclaredLink = (linkSources: readonly string[]) =>
  linkSources.some((s) => s !== "search" && s !== "hint");
export function linkLabel(linkSources: readonly string[]): string {
  if (linkSources.includes("reviewer")) return "In the document the reviewer named";
  if (isDeclaredLink(linkSources)) return "Declared link";
  return linkSources.includes("hint") ? "Added from a hint" : "Unverified link";
}

export const affectedLabel = (selected: boolean | null) => (selected ? "Affected" : "Not affected");
export const NO_STEP = "other";
export const locationLabel = (location: string) => (location === "local" ? "Local" : "External");
export const sectionCountLabel = (n: number) => `${n} ${n === 1 ? "section" : "sections"}`;
export const QUESTION_LABEL = "Question of the model";
export const EDITED_LABEL = "Edited by the reviewer";
export const UPDATING_LABEL = "Updating";
export const NEW_SECTION_LABEL = "new section";
export const THIS_PROPOSAL_LABEL = "this proposal";
export const stepName = (step: Step) => `${stepLabel(step.name)}: ${statusLabel(step.status)}`;

const REJECT_REASONS: Record<string, string> = {
  no_documentation_needed: "no documentation needed",
  wrong_place: "wrong place",
  could_not_be_written: "could not be written",
  could_not_be_prepared: "could not be prepared",
};

export const decisionLabel = (action: string, reason: string | null, automatic = false) =>
  action === "accept" ? (automatic ? "Accepted automatically" : "Accepted")
    : `Rejected: ${REJECT_REASONS[reason ?? ""] ?? reason}`;

export const rejectReasonLabel = (reason: string) => {
  const label = REJECT_REASONS[reason] ?? reason;
  return label.charAt(0).toUpperCase() + label.slice(1);
};
export const DOCUMENT_LABEL = "The right document";
export const FIND_DOCUMENT_LABEL = "Find the document";
export const NO_DOCUMENT_LABEL = "No document matches the search.";

export const REPROCESS_LABEL = "Process again";
export const PROCESSED_AGAIN_AS_LABEL = "Processed again as";
export const RETRY_LABEL = "Retry";
export const CANCEL_LABEL = "Cancel";
export const CONFIRM_CANCEL_LABEL = "Cancel the proposal";
export const KEEP_LABEL = "Keep it";
export const ANSWERS_LABEL = "Answer the questions of the model";
export const SEND_ANSWERS_LABEL = "Send the answers";
export const WRONG_TEXT_LABEL = "Wrong text";
export const WRONG_TEXT_FORM_LABEL = "Request a new version";
export const WRONG_TEXT_COMMENT_LABEL = "What is wrong with the text";
export const SEND_WRONG_TEXT_LABEL = "Request a new version";
export const cancelQuestion = (reason: string) =>
  `Close the proposal without writing it? It is recorded as “${decisionLabel("reject", reason)}”.`;

export const SECRET_WARNING =
  "Do not enter passwords, tokens, or other secrets. This text is stored and may be sent to the model.";

export function findingLabel(finding: { line: number; kind: string; detail: string }): string {
  if (finding.kind === "link") return `Line ${finding.line}: a link with the disallowed scheme ${finding.detail}`;
  if (finding.kind === "secret") return `Line ${finding.line}: a value that looks like a secret (${finding.detail})`;
  return `Line ${finding.line}: ${finding.detail}`;
}

export const SIGN_IN_LABEL = "Sign in";
export const SIGN_OUT_LABEL = "Sign out";
export const ADMIN_LABEL = "Administrator";
