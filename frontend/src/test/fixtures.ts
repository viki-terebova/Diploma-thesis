import type { Branch, ChangeDetail, ChangeSummary, FileChange, Step } from "@/api/client";

// Invented data in the shape of the API.

export const A = "a".repeat(40);
export const B = "b".repeat(40);

export const uid = (n: number) => `0193a7c2-0000-7000-8000-${String(n).padStart(12, "0")}`;
export const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/;

export function step(step: number, name: string, status: Step["status"], extra: Partial<Step> = {}): Step {
  return { step, name, status, waiting_for: null, team: null, reason: null, attempt: null, max_attempts: null,
           job_ids: [], ...extra };
}

export const doneTrunk: Step[] = [
  step(1, "receive", "done"),
  step(2, "extract", "done", { job_ids: [uid(99)] }),
  step(3, "mask", "done", { job_ids: [uid(99)] }),
  step(4, "resolve", "done", { job_ids: [uid(100)] }),
];

export function branch(document_path: string, steps: Step[], extra: Partial<Branch> = {}): Branch {
  return { target: "customer-docs", document_path, new_section: false, proposal_id: null, proposal_code: null, steps,
           end: null, end_reason: null, superseded_by: null, ...extra };
}

export const waitingForReview = branch("guide/payments.md", [
  step(5, "load", "done", { job_ids: [uid(101)] }), step(6, "generate", "done", { job_ids: [uid(101)] }),
  step(7, "check", "done", { job_ids: [uid(101)] }), step(8, "route", "done", { job_ids: [uid(101)] }),
  step(9, "review", "waiting", { waiting_for: "review", team: "team-a" }), step(10, "apply", "not_yet"),
], { proposal_id: uid(50), proposal_code: "ARI-P50" });

export const failedPreparing = branch("guide/limits.md", [
  step(5, "load", "failed", { reason: "no handler" }), step(6, "generate", "failed", { reason: "no handler" }),
  step(7, "check", "failed", { reason: "no handler" }), step(8, "route", "failed", { reason: "no handler" }),
  step(9, "review", "not_yet"), step(10, "apply", "not_yet"),
], { new_section: true });

export const byHandPreparing = branch("guide/keys.md", [
  step(5, "load", "by_hand", { reason: "looks like a secret" }), step(6, "generate", "by_hand", { reason: "looks like a secret" }),
  step(7, "check", "by_hand", { reason: "looks like a secret" }), step(8, "route", "by_hand", { reason: "looks like a secret" }),
  step(9, "review", "not_yet"), step(10, "apply", "not_yet"),
]);

export const noEdit = branch("guide/currency.md", [step(5, "load", "done"), step(6, "generate", "done")],
  { end: "no_edit_needed", end_reason: "The section is still correct." });

export const summaries: ChangeSummary[] = [
  { id: uid(12), code: "ARI-C12", repository: "payment-config", version_before: A, version_after: B,
    created_at: "2026-11-10T14:02:00Z",
    title: "Give customers more time to pay", outcome: "documents_processed", outcome_reason: null, reason_kind: null,
    diverged: false, replay: false, key_change_count: 4, proposal_count: 1,
    documents: [{ target: "customer-docs", document_path: "guide/payments.md", status: "waiting" },
                { target: "customer-docs", document_path: "guide/keys.md", status: "by_hand" }] },
  { id: uid(11), code: "ARI-C11", repository: "shipping-config", version_before: A, version_after: B,
    created_at: "2026-11-10T13:00:00Z",
    title: null, outcome: null, outcome_reason: null, reason_kind: null, diverged: false, replay: false,
    key_change_count: 1, proposal_count: 0, documents: [] },
];

export const detail: ChangeDetail = {
  ...summaries[0],
  commit_link: `https://git.example.com/pc/-/commit/${B}`,
  before_link: `https://git.example.com/pc/-/commit/${A}`,
  compare_link: `https://git.example.com/pc/-/compare/${A}...${B}`,
  changed_files: ["config/payment.yaml"],
  changed_file_links: { "config/payment.yaml": `https://git.example.com/pc/-/blob/${B}/config/payment.yaml` },
  document_links: { "customer-docs:guide/payments.md": "https://git.example.com/docs/-/blob/c1/guide/payments.md" },
  file_notes: [],
  retryable: false,
  description: "Give customers more time to pay",
  key_changes: [
    { file: "config/payment.yaml", key: "payment.timeout_seconds", key_path: ["payment", "timeout_seconds"],
      type: "modified", old_value: "30", new_value: "60", comment: "Seconds before an unpaid order is cancelled.",
      masked: false, file_link: `https://git.example.com/pc/-/blob/${B}/config/payment.yaml` },
    { file: "config/payment.yaml", key: "database.password", key_path: ["database", "password"], type: "modified",
      old_value: "***", new_value: "***", comment: null, masked: true, file_link: null },
  ],
  file_changes: [
    { file: "config/payment.yaml",
      diff: "--- a/config/payment.yaml\n+++ b/config/payment.yaml\n@@ -1,4 +1,4 @@\n payment:\n-  timeout_seconds: 30\n"
          + "+  timeout_seconds: 60\n database:\n-  password: ***\n+  password: ***",
      blocks: [], snippets: [], file_link: `https://git.example.com/pc/-/blob/${B}/config/payment.yaml` },
  ],
  triggers: [{ id: uid(3), code: "ARI-T3", repository: "payment-config", version: B, received_at: "2026-11-10T14:02:00Z",
               result: "processed", reason: null, change_code: "ARI-C12",
               commit_link: `https://git.example.com/pc/-/commit/${B}` }],
  candidates: [
    { target: "customer-docs", document_path: "guide/payments.md", section_id: "#Payment time limit",
      heading: "Payment time limit", found_by: ["catalog", "search"], rank: 0.5, selected: true,
      reason: "States the old limit of 30 seconds.",
      document_link: "https://git.example.com/docs/-/blob/c1/guide/payments.md",
      catalog_link: `https://git.example.com/pc/-/blob/${B}/.ariadne/catalog.yaml` },
    { target: "customer-docs", document_path: "guide/currency.md", section_id: "#Currency", heading: "Currency",
      found_by: ["search"], rank: 0.1, selected: false, reason: "Only mentions payments.", document_link: null,
      catalog_link: null },
  ],
  document_results: [],
  proposals: [{ id: uid(50), code: "ARI-P50", target: "customer-docs", document_path: "guide/payments.md",
                state: "ready_for_review", owner_team: "team-a", revision: 1, failure_reason: null, superseded_by: null }],
  jobs: [
    { id: uid(99), code: "ARI-J99", type: "process_trigger", state: "done", attempts: 1, max_attempts: 3, last_error: null,
      created_at: "2026-11-10T14:02:00Z", started_at: "2026-11-10T14:02:00Z", finished_at: "2026-11-10T14:02:01Z" },
    { id: uid(100), code: "ARI-J100", type: "resolve_change", state: "done", attempts: 2, max_attempts: 3,
      last_error: "model unavailable",
      created_at: "2026-11-10T14:02:01Z", started_at: "2026-11-10T14:02:02Z", finished_at: "2026-11-10T14:03:00Z" },
    { id: uid(101), code: "ARI-J101", type: "prepare_proposal", state: "done", attempts: 1, max_attempts: 3, last_error: null,
      created_at: "2026-11-10T14:03:01Z", started_at: "2026-11-10T14:03:02Z", finished_at: "2026-11-10T14:04:00Z" },
  ],
  model_requests: [
    { id: uid(7), job_id: uid(100), purpose: "select_sections", model: "qwen/qwen3.8-27b", settings: { temperature: 0 },
      parts: ["# Task: decide which sections", "# Candidate sections", "# The change"],
      answer: '{"candidates": [{"ref": "c1", "affected": true}]}', validation_error: null, input_tokens: 900,
      cached_input_tokens: 800, output_tokens: 40, created_at: "2026-11-10T14:02:30Z" },
  ],
  process: { change_code: "ARI-C12", trunk: doneTrunk, end: null, end_reason: null, branches: [waitingForReview],
             active: false, other_job_ids: [] },
};

export const codeChange: FileChange = {
  file: "src/pay.py",
  diff: "--- a/src/pay.py\n+++ b/src/pay.py\n@@ -1,2 +1,2 @@\n def pay_window():\n-    return 30\n+    return 60",
  blocks: [{ name: "pay_window", before: "def pay_window():\n    return 30", after: "def pay_window():\n    return 60" }],
  snippets: [{ file: "src/checkout.py", line: 12, text: "deadline = pay_window()" }],
  file_link: `https://git.example.com/pc/-/blob/${B}/src/pay.py`,
};

export const withCode: ChangeDetail = {
  ...detail,
  changed_files: [...detail.changed_files, codeChange.file],
  changed_file_links: { ...detail.changed_file_links, [codeChange.file]: `https://git.example.com/pc/-/blob/${B}/src/pay.py` },
  file_changes: [...detail.file_changes, codeChange],
};
