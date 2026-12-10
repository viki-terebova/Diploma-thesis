import type { Card, JobRow, ModelOut, Overview } from "@/api/client";
import { step, uid } from "@/test/fixtures";

// Invented data for the overview, the jobs, and the models.

const PREFIX = { trigger: "ARI-T", change: "ARI-C", proposal: "ARI-P" } as const;

export function card(kind: Card["kind"], n: number, extra: Partial<Card> = {}): Card {
  return { kind, id: uid(n), code: kind === "document" ? null : `${PREFIX[kind]}${n}`, time: "2026-11-16T10:00:00Z",
           repository: "payment-config", target: null, document_path: null, title: null, state: null, team: null,
           change_code: null, section_count: null, activity: null, reason: null, reason_kind: null, retryable: false, may_act: true,
           ...extra };
}

export const overview: Overview = {
  lanes: [
    { name: "received", cards: [card("trigger", 22, { state: "waiting" })] },
    { name: "analysing", cards: [card("change", 14, {
      title: "Give two weeks for refunds",
      activity: step(4, "resolve", "waiting", { waiting_for: "job_retry", attempt: 2, max_attempts: 3 }) })] },
    { name: "to_review", cards: [
      card("proposal", 43, { target: "customer-docs", document_path: "faq.md", state: "ready_for_review",
                             team: "team-docs", change_code: "ARI-C13", section_count: 2 }),
      card("proposal", 42, { target: "customer-docs", document_path: "payments.md", state: "needs_context",
                             team: "team-docs", change_code: "ARI-C13", section_count: 1 }),
    ] },
    { name: "being_written", cards: [card("proposal", 40, { target: "customer-docs", document_path: "database.md",
                                                           state: "applying", team: "team-ops", change_code: "ARI-C12" })] },
    { name: "needs_action", cards: [
      card("change", 11, { state: "unprocessed", reason: "the model did not answer", reason_kind: "failed" }),
      card("document", 5, { target: "customer-docs", document_path: "keys.md", change_code: "ARI-C10",
                            state: "unprocessed", reason: "contains a value that looks like a secret",
                            reason_kind: "by_hand" }),
    ] },
    { name: "done", cards: [card("proposal", 39, { target: "customer-docs", document_path: "shipping.md",
                                                  state: "accepted", team: "team-docs", change_code: "ARI-C9" })] },
  ],
};

export const quiet: Overview = {
  lanes: overview.lanes.map((lane) =>
    ["received", "analysing", "being_written"].includes(lane.name) ? { ...lane, cards: [] } : lane),
};

export const jobs: JobRow[] = [
  { id: uid(8), code: "ARI-J8", type: "write_proposal", state: "waiting", attempts: 0, max_attempts: 3, last_error: null,
    created_at: "2026-11-16T10:00:00Z", started_at: null, finished_at: null, steps: [10], trigger_code: null,
    change_code: null, proposal_code: "ARI-P40" },
  { id: uid(7), code: "ARI-J7", type: "resolve_change", state: "failed", attempts: 3, max_attempts: 3,
    last_error: "model unavailable", created_at: "2026-11-16T09:00:00Z", started_at: "2026-11-16T09:00:01Z",
    finished_at: "2026-11-16T09:05:00Z", steps: [4], trigger_code: null, change_code: "ARI-C11", proposal_code: null },
];

export const jobCounts = { waiting: 1, taken: 0, done: 5, failed: 1, cancelled: 0 };

export const models: ModelOut[] = [
  { name: "inclusionai/ling-3.2-flash:free", location: "external", steps: ["select_sections", "generate"],
    price_input_per_million_tokens: 0, price_output_per_million_tokens: 0, default_for: ["select_sections", "generate"] },
  { name: "demo-fake", location: "local", steps: ["select_sections", "generate"],
    price_input_per_million_tokens: null, price_output_per_million_tokens: null, default_for: [] },
];
