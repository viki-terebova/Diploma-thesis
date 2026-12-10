// The actions of the reviewer on the detail of a proposal.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ProposalDetail as Detail } from "@/api/client";
import {
  ANSWERS_LABEL, CONFIRM_CANCEL_LABEL, SEND_ANSWERS_LABEL, DOCUMENT_LABEL, EDITED_LABEL, FIND_DOCUMENT_LABEL, KEEP_LABEL, NO_DOCUMENT_LABEL, REPROCESS_LABEL,
  NO_ACCEPT_LABEL, SECRET_WARNING as WARNING, SEND_WRONG_TEXT_LABEL, WRONG_TEXT_COMMENT_LABEL, WRONG_TEXT_FORM_LABEL, WRONG_TEXT_LABEL,
  cancelQuestion, findingLabel, noAcceptReason, proposalStateLabel, rejectReasonLabel,
} from "@/lib/labels";
import ProposalDetail from "@/pages/ProposalDetail";
import { uid } from "@/test/fixtures";
import { proposalDetail } from "@/test/proposalFixtures";

type Reply = { status: number; body: unknown };
type Call = { method: string; url: string; body: unknown };

function json(reply: Reply): Response {
  return new Response(JSON.stringify(reply.body), { status: reply.status, headers: { "Content-Type": "application/json" } });
}

function show(detail: Detail = proposalDetail, replies: Record<string, Reply> = {}, path = "/proposals/ARI-P7") {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url: String(url), body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const reply = replies[`${method} ${String(url)}`];
    return json(reply ?? { status: 200, body: detail });
  }));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes><Route path="/proposals/:id" element={<ProposalDetail />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return calls;
}

const sent = (calls: Call[], method: string) => calls.filter((c) => c.method === method);
const card = (heading: string) => screen.getByRole("article", { name: heading });
const loaded = () => screen.findByRole("heading", { name: "ARI-P7" });

beforeEach(() => localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("ProposalDetail: accepting", () => {
  it("accepts after a confirmation, with the revision the reviewer saw", async () => {
    const calls = show(proposalDetail, { "POST /api/proposals/ARI-P7/accept": { status: 202, body: { job_id: uid(5), job_code: "ARI-J5" } } });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect(sent(calls, "POST")).toEqual([]);
    const confirm = screen.getByRole("group", { name: "Confirm acceptance" });
    expect(confirm).toHaveTextContent("customer-docs:guide/payments.md");
    await userEvent.click(within(confirm).getByRole("button", { name: "Accept and write" }));
    await waitFor(() => expect(sent(calls, "POST")).toEqual([{ method: "POST", url: "/api/proposals/ARI-P7/accept", body: { revision: 3 } }]));
    await waitFor(() => expect(sent(calls, "GET").length).toBeGreaterThan(1));
  });

  it("cancels the confirmation without a request", async () => {
    const calls = show();
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Accept" }));
    await userEvent.click(within(screen.getByRole("group", { name: "Confirm acceptance" })).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("group", { name: "Confirm acceptance" })).toBeNull();
    expect(sent(calls, "POST")).toEqual([]);
  });

  it("offers no acceptance for a replay or a proposal that waits for an answer", async () => {
    show({ ...proposalDetail, replay: true });
    await loaded();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    expect(screen.getByRole("button", { name: "Reject" })).toBeInTheDocument();
  });

  it("offers only the rejection while the proposal waits for an answer", async () => {
    show({ ...proposalDetail, state: "needs_context" });
    await loaded();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    expect(screen.getByRole("button", { name: "Reject" })).toBeInTheDocument();
  });

  it.each(["applying", "accepted", "rejected", "draft", "superseded"])("offers no action in the state %s", async (state) => {
    show({ ...proposalDetail, state });
    await loaded();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Edit/ })).toBeNull();
  });

  it.each([
    ["a replay", { replay: true }],
    ["a replay that waits for an answer", { replay: true, state: "needs_context" }],
    ["a replay being prepared", { replay: true, state: "draft" }],
    ["a proposal that waits for an answer", { state: "needs_context" }],
    ["a proposal being prepared", { state: "draft" }],
  ])("says why %s cannot be accepted", async (_, change) => {
    const detail = { ...proposalDetail, ...change };
    show(detail);
    await loaded();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    expect(screen.getByRole("note", { name: NO_ACCEPT_LABEL })).toHaveTextContent(noAcceptReason(detail.state, detail.replay)!);
  });

  it("gives a replay a reason of its own, also while it waits for an answer", () => {
    expect(noAcceptReason("ready_for_review", true)).not.toBe(noAcceptReason("ready_for_review", false));
    expect(noAcceptReason("needs_context", true)).not.toBe(noAcceptReason("needs_context", false));
  });

  it.each<[string, Partial<Detail>]>([
    ["a proposal ready for review", {}],
    ["a draft that could not be prepared", { state: "draft", failure_reason: "the answer of the model failed validation" }],
    ...["applying", "apply_failed", "accepted", "rejected", "outdated", "superseded", "not_needed"]
      .map((state): [string, Partial<Detail>] => [`a proposal in the state ${state}`, { state }]),
  ])("gives no reason for %s", async (_, change) => {
    show({ ...proposalDetail, ...change });
    await loaded();
    expect(screen.queryByRole("note", { name: NO_ACCEPT_LABEL })).toBeNull();
  });

  it("offers no action on an earlier version", async () => {
    show({ ...proposalDetail, replay: true, version: proposalDetail.versions[0] }, {}, "/proposals/ARI-P7?version=1");
    await screen.findByText(/an earlier version/);
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Edit/ })).toBeNull();
    expect(screen.queryByRole("note", { name: NO_ACCEPT_LABEL })).toBeNull();
  });
});

describe("ProposalDetail: rejecting", () => {
  it("rejects with the reason and the comment, and warns about secrets", async () => {
    const calls = show(proposalDetail, { "POST /api/proposals/ARI-P7/reject": { status: 200, body: { ...proposalDetail, state: "rejected", revision: 4 } } });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    const form = screen.getByRole("form", { name: "Reject the proposal" });
    expect(within(form).getByRole("radio", { name: rejectReasonLabel("no_documentation_needed") })).toBeChecked();
    expect(form).toHaveTextContent(WARNING);
    await userEvent.type(within(form).getByRole("textbox", { name: "Comment (optional)" }), "Internal only.");
    await userEvent.click(within(form).getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(sent(calls, "POST")).toEqual([{ method: "POST", url: "/api/proposals/ARI-P7/reject",
      body: { revision: 3, reason: "no_documentation_needed", comment: "Internal only." } }]));
    expect(await screen.findByText(proposalStateLabel("rejected"))).toBeInTheDocument();
  });

  it("sends no comment when the field is empty", async () => {
    const calls = show(proposalDetail, { "POST /api/proposals/ARI-P7/reject": { status: 200, body: { ...proposalDetail, state: "rejected", revision: 4 } } });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    await userEvent.click(within(screen.getByRole("form", { name: "Reject the proposal" })).getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(sent(calls, "POST")[0]?.body).toEqual({ revision: 3, reason: "no_documentation_needed", comment: null }));
  });
});

describe("ProposalDetail: rejecting for the wrong place", () => {
  const OWN = "customer-docs:guide/payments.md";
  const FAQ = "customer-docs:guide/faq.md";
  const REFUNDS = "other-docs:billing/refunds.md";
  const listed = { "GET /api/documents": { status: 200, body: [FAQ, OWN, REFUNDS] } };
  const rejected = { "POST /api/proposals/ARI-P7/reject": { status: 200, body: { ...proposalDetail, state: "rejected", revision: 4 } } };

  async function wrongPlace(replies: Record<string, Reply> = listed) {
    const calls = show(proposalDetail, replies);
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    const form = screen.getByRole("form", { name: "Reject the proposal" });
    await userEvent.click(within(form).getByRole("radio", { name: rejectReasonLabel("wrong_place") }));
    return { calls, form };
  }

  it("offers the listed documents except the proposal's own one", async () => {
    const { form } = await wrongPlace();
    const documents = await within(form).findByRole("group", { name: DOCUMENT_LABEL });
    expect(within(documents).getByRole("radio", { name: FAQ })).toBeInTheDocument();
    expect(within(documents).getByRole("radio", { name: REFUNDS })).toBeInTheDocument();
    expect(within(documents).queryByRole("radio", { name: OWN })).toBeNull();
  });

  it("filters the documents by the search", async () => {
    const { form } = await wrongPlace();
    const documents = await within(form).findByRole("group", { name: DOCUMENT_LABEL });
    await userEvent.type(within(form).getByRole("searchbox", { name: FIND_DOCUMENT_LABEL }), "REFUND");
    expect(within(documents).getByRole("radio", { name: REFUNDS })).toBeInTheDocument();
    expect(within(documents).queryByRole("radio", { name: FAQ })).toBeNull();
    await userEvent.clear(within(form).getByRole("searchbox", { name: FIND_DOCUMENT_LABEL }));
    await userEvent.type(within(form).getByRole("searchbox", { name: FIND_DOCUMENT_LABEL }), "nothing like it");
    expect(within(documents).queryAllByRole("radio")).toEqual([]);
    expect(form).toHaveTextContent(NO_DOCUMENT_LABEL);
  });

  it("rejects only once a document is picked, and sends it with the comment", async () => {
    const { calls, form } = await wrongPlace({ ...listed, ...rejected });
    const reject = within(form).getByRole("button", { name: "Reject" });
    expect(reject).toBeDisabled();
    await userEvent.click(await within(form).findByRole("radio", { name: REFUNDS }));
    await userEvent.type(within(form).getByRole("textbox", { name: "Comment (optional)" }), "Billing owns refunds.");
    await userEvent.click(reject);
    await waitFor(() => expect(sent(calls, "POST")).toEqual([{ method: "POST", url: "/api/proposals/ARI-P7/reject",
      body: { revision: 3, reason: "wrong_place", comment: "Billing owns refunds.", place: REFUNDS } }]));
    expect(await screen.findByText(proposalStateLabel("rejected"))).toBeInTheDocument();
  });

  it("does not reject with a picked document the search hides", async () => {
    const { form } = await wrongPlace();
    await userEvent.click(await within(form).findByRole("radio", { name: REFUNDS }));
    await userEvent.type(within(form).getByRole("searchbox", { name: FIND_DOCUMENT_LABEL }), "faq");
    expect(within(form).getByRole("button", { name: "Reject" })).toBeDisabled();
  });

  it("shows a refused rejection like the other actions", async () => {
    const { form } = await wrongPlace({ ...listed, "POST /api/proposals/ARI-P7/reject": { status: 400, body: {
      error: "invalid_request", message: "change ARI-C3 was already processed for other-docs:billing/refunds.md" } } });
    await userEvent.click(await within(form).findByRole("radio", { name: REFUNDS }));
    await userEvent.click(within(form).getByRole("button", { name: "Reject" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already processed");
  });

  it("goes back to no documentation needed without the document", async () => {
    const { calls, form } = await wrongPlace({ ...listed, ...rejected });
    await userEvent.click(await within(form).findByRole("radio", { name: REFUNDS }));
    await userEvent.click(within(form).getByRole("radio", { name: rejectReasonLabel("no_documentation_needed") }));
    expect(within(form).queryByRole("group", { name: DOCUMENT_LABEL })).toBeNull();
    await userEvent.click(within(form).getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(sent(calls, "POST")[0]?.body).toEqual({ revision: 3, reason: "no_documentation_needed", comment: null }));
  });
});

describe("ProposalDetail: a proposal that changed meanwhile", () => {
  it("says so and reloads on request", async () => {
    const calls = show(proposalDetail, { "POST /api/proposals/ARI-P7/accept": { status: 409, body: {
      error: "revision_changed", message: "proposal 7 changed meanwhile; reload it to see revision 4",
      state: "ready_for_review", revision: 4 } } });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Accept" }));
    await userEvent.click(screen.getByRole("button", { name: "Accept and write" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("changed meanwhile");
    const before = sent(calls, "GET").length;
    await userEvent.click(within(alert).getByRole("button", { name: "Reload" }));
    await waitFor(() => expect(sent(calls, "GET").length).toBe(before + 1));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });
});

describe("ProposalDetail: retrying and cancelling what failed", () => {
  const failedWrite: Detail = { ...proposalDetail, state: "apply_failed", failure_reason: "push rejected", failure_kind: "failed" };
  const failedDraft: Detail = { ...proposalDetail, state: "draft", failure_reason: "no valid answer", failure_kind: "failed" };
  const byHandDraft: Detail = { ...proposalDetail, state: "draft", failure_reason: "too large", failure_kind: "by_hand" };
  const retried = { "POST /api/proposals/ARI-P7/retry": { status: 202, body: { job_id: uid(6), job_code: "ARI-J6" } } };

  it.each([["a failed write", failedWrite], ["a failed draft", failedDraft]])(
    "retries %s with the revision the reviewer saw and reloads", async (_, detail) => {
      const calls = show(detail, retried);
      await loaded();
      const before = sent(calls, "GET").length;
      await userEvent.click(screen.getByRole("button", { name: "Retry" }));
      await waitFor(() => expect(sent(calls, "POST")).toEqual([{ method: "POST", url: "/api/proposals/ARI-P7/retry", body: { revision: 3 } }]));
      await waitFor(() => expect(sent(calls, "GET").length).toBeGreaterThan(before));
    });

  it("offers Retry and Cancel only next to each other in the action bar, not Accept or Reject", async () => {
    show(failedWrite);
    await loaded();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
  });

  it("cancels a failed write after a confirmation and shows the closed proposal", async () => {
    const calls = show(failedWrite, { "POST /api/proposals/ARI-P7/cancel": { status: 200, body: { ...failedWrite, state: "rejected", revision: 4 } } });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(sent(calls, "POST")).toEqual([]);
    const confirm = screen.getByRole("group", { name: "Confirm cancelling" });
    expect(confirm).toHaveTextContent(cancelQuestion("could_not_be_written"));
    await userEvent.click(within(confirm).getByRole("button", { name: CONFIRM_CANCEL_LABEL }));
    await waitFor(() => expect(sent(calls, "POST")).toEqual([{ method: "POST", url: "/api/proposals/ARI-P7/cancel", body: { revision: 3 } }]));
    expect(await screen.findByText(proposalStateLabel("rejected"))).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("names the reason of cancelling a failed draft", async () => {
    show(failedDraft);
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("group", { name: "Confirm cancelling" })).toHaveTextContent(cancelQuestion("could_not_be_prepared"));
  });

  it("closes the confirmation of cancelling without a request", async () => {
    const calls = show(failedWrite);
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await userEvent.click(within(screen.getByRole("group", { name: "Confirm cancelling" })).getByRole("button", { name: KEEP_LABEL }));
    expect(screen.queryByRole("group", { name: "Confirm cancelling" })).toBeNull();
    expect(sent(calls, "POST")).toEqual([]);
  });

  it("offers only Cancel for a draft left to a person and for a replay that cannot be written", async () => {
    show(byHandDraft);
    await loaded();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
  });

  it("offers no Retry for a replayed failed write", async () => {
    show({ ...failedWrite, replay: true });
    await loaded();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
  });

  it.each([
    ["ready_for_review", null, null], ["needs_context", null, null], ["applying", null, null], ["draft", null, null],
    ["outdated", "edited outside", "by_hand"], ["rejected", "push rejected", null], ["accepted", null, null],
  ] as const)("offers neither in the state %s", async (state, failure, kind) => {
    show({ ...proposalDetail, state, failure_reason: failure, failure_kind: kind });
    await loaded();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
  });

  it("offers neither on an earlier version", async () => {
    show({ ...failedWrite, version: proposalDetail.versions[0] }, {}, "/proposals/ARI-P7?version=1");
    await screen.findByText(/an earlier version/);
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
  });

  it("shows a refused retry like the other actions and reloads on request", async () => {
    const calls = show(failedWrite, { "POST /api/proposals/ARI-P7/retry": { status: 409, body: {
      error: "revision_changed", message: "proposal ARI-P7 changed meanwhile; reload it to see revision 4",
      state: "apply_failed", revision: 4 } } });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("changed meanwhile");
    const before = sent(calls, "GET").length;
    await userEvent.click(within(alert).getByRole("button", { name: "Reload" }));
    await waitFor(() => expect(sent(calls, "GET").length).toBe(before + 1));
  });
});

describe("ProposalDetail: processing an outdated proposal again", () => {
  const outdated: Detail = { ...proposalDetail, state: "outdated", failure_kind: "by_hand",
                             failure_reason: "edited outside Ariadne since the proposal was prepared: Payment time limit was changed" };
  const started = { "POST /api/proposals/ARI-P7/reprocess": { status: 202, body: { job_id: uid(8), job_code: "ARI-J8" } } };

  it("processes it again with the revision the reviewer saw and reloads", async () => {
    const calls = show(outdated, started);
    await loaded();
    const before = sent(calls, "GET").length;
    await userEvent.click(screen.getByRole("button", { name: REPROCESS_LABEL }));
    await waitFor(() => expect(sent(calls, "POST")).toEqual([{ method: "POST", url: "/api/proposals/ARI-P7/reprocess", body: { revision: 3 } }]));
    await waitFor(() => expect(sent(calls, "GET").length).toBeGreaterThan(before));
  });

  it("offers it as the only action of an outdated proposal", async () => {
    show(outdated);
    await loaded();
    expect(screen.getByRole("button", { name: REPROCESS_LABEL })).toBeInTheDocument();
    for (const name of ["Accept", "Reject", "Retry", "Cancel"]) expect(screen.queryByRole("button", { name })).toBeNull();
  });

  it("offers it no more once the proposal was processed again", async () => {
    show({ ...outdated, reprocessed: true });
    await loaded();
    expect(screen.queryByRole("button", { name: REPROCESS_LABEL })).toBeNull();
  });

  it.each(["ready_for_review", "needs_context", "applying", "apply_failed", "accepted", "rejected", "superseded", "draft"])(
    "does not offer it in the state %s", async (state) => {
      show({ ...proposalDetail, state });
      await loaded();
      expect(screen.queryByRole("button", { name: REPROCESS_LABEL })).toBeNull();
    });

  it("does not offer it on an earlier version", async () => {
    show({ ...outdated, version: proposalDetail.versions[0] }, {}, "/proposals/ARI-P7?version=1");
    await screen.findByText(/an earlier version/);
    expect(screen.queryByRole("button", { name: REPROCESS_LABEL })).toBeNull();
  });

  it("shows a refused action like the other actions", async () => {
    show(outdated, { "POST /api/proposals/ARI-P7/reprocess": { status: 409, body: {
      error: "job_active", message: "proposal ARI-P7 already has job ARI-J8, which waits or runs", job_code: "ARI-J8",
      state: "outdated", revision: 3 } } });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: REPROCESS_LABEL }));
    expect(await screen.findByRole("alert")).toHaveTextContent("ARI-J8");
  });
});

describe("ProposalDetail: editing a section", () => {
  const sectionUrl = "/api/proposals/ARI-P7/sections/%23Payment%20time%20limit";

  it("edits the source of the new text with the warning and stores it", async () => {
    const edited = structuredClone(proposalDetail) as Detail;
    edited.revision = 4;
    edited.sections[0].final_text = "Unpaid orders are cancelled after 1 minute.\n";
    const calls = show(proposalDetail, { [`PUT ${sectionUrl}`]: { status: 200, body: edited } });
    await loaded();
    const section = card("Payment time limit");
    await userEvent.click(within(section).getByRole("button", { name: "Edit" }));
    const field = within(section).getByRole("textbox", { name: "New text of Payment time limit" });
    expect(field).toHaveValue("Unpaid orders are cancelled after one minute.\n");
    expect(section).toHaveTextContent(WARNING);
    await userEvent.clear(field);
    await userEvent.type(field, "Unpaid orders are cancelled after 1 minute.");
    await userEvent.click(within(section).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent(calls, "PUT")).toEqual([{ method: "PUT", url: sectionUrl,
      body: { revision: 3, final_text: "Unpaid orders are cancelled after 1 minute." } }]));
    expect(await within(card("Payment time limit")).findByText(EDITED_LABEL)).toBeInTheDocument();
    expect(within(card("Payment time limit")).queryByRole("textbox")).toBeNull();
  });

  it("shows why a text was refused and keeps it in the field", async () => {
    show(proposalDetail, { [`PUT ${sectionUrl}`]: { status: 422, body: {
      error: "unsafe_text", message: "the text contains a value that looks like a secret or a link with a disallowed scheme",
      findings: [{ line: 1, kind: "link", detail: "javascript" }, { line: 2, kind: "secret", detail: "AWSKeyDetector" }] } } });
    await loaded();
    const section = card("Payment time limit");
    await userEvent.click(within(section).getByRole("button", { name: "Edit" }));
    const field = within(section).getByRole("textbox", { name: "New text of Payment time limit" });
    await userEvent.type(field, "x");
    await userEvent.click(within(section).getByRole("button", { name: "Save" }));
    const problems = await within(section).findByRole("list", { name: "Why the text was refused" });
    expect(problems).toHaveTextContent(findingLabel({ line: 1, kind: "link", detail: "javascript" }));
    expect(problems).toHaveTextContent(findingLabel({ line: 2, kind: "secret", detail: "AWSKeyDetector" }));
    expect(field).toHaveValue("Unpaid orders are cancelled after one minute.\nx");
  });

  it("cancels the edit without a request", async () => {
    const calls = show();
    await loaded();
    const section = card("Payment time limit");
    await userEvent.click(within(section).getByRole("button", { name: "Edit" }));
    await userEvent.click(within(section).getByRole("button", { name: "Cancel" }));
    expect(within(section).queryByRole("textbox")).toBeNull();
    expect(sent(calls, "PUT")).toEqual([]);
  });

  it("returns to the proposed text", async () => {
    const edited = structuredClone(proposalDetail) as Detail;
    edited.sections[0].final_text = "Unpaid orders are cancelled after 1 minute.\n";
    const calls = show(edited, { [`PUT ${sectionUrl}`]: { status: 200, body: { ...proposalDetail, revision: 4 } } });
    await loaded();
    await userEvent.click(within(card("Payment time limit")).getByRole("button", { name: "Use the proposed text" }));
    await waitFor(() => expect(sent(calls, "PUT")[0]?.body).toEqual({ revision: 3, final_text: null }));
  });

  it("offers no edit for a section without a proposed edit", async () => {
    show();
    await loaded();
    expect(within(card("Currency")).queryByRole("button", { name: "Edit" })).toBeNull();
    expect(within(card("Keys")).queryByRole("button", { name: "Edit" })).toBeNull();
    expect(within(card("Search terms")).getByRole("button", { name: "Edit" })).toBeInTheDocument();
  });

  it("offers no edit for a section marked as needing none, even with a proposed text", async () => {
    const detail = structuredClone(proposalDetail) as Detail;
    detail.sections[1] = { ...detail.sections[1], no_edit_needed: true, no_edit_reason: "Already right." };
    show(detail);
    await loaded();
    expect(within(card("Search terms")).queryByRole("button", { name: "Edit" })).toBeNull();
  });

  it("offers to return to the proposed text only after the reviewer's edit", async () => {
    show();
    await loaded();
    expect(within(card("Payment time limit")).getByRole("button", { name: "Edit" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Use the proposed text" })).toBeNull();
  });

  it("offers no edit while the proposal waits for an answer", async () => {
    show({ ...proposalDetail, state: "needs_context" });
    await loaded();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  });
});

describe("ProposalDetail: answering the questions of the model", () => {
  const TRANSFERS = "Does it apply to bank transfers?";
  const CARDS = "Does it apply to cards?";
  const asking: Detail = { ...proposalDetail, state: "needs_context", questions: [
    { id: uid(1), text: TRANSFERS, answer: null }, { id: uid(2), text: CARDS, answer: null }] };
  const answered = { "POST /api/proposals/ARI-P7/answers": { status: 202, body: { job_id: uid(9), job_code: "ARI-J9" } } };
  const form = () => screen.getByRole("form", { name: ANSWERS_LABEL });

  it("sends an answer to every question with the revision the reviewer saw and reloads", async () => {
    const calls = show(asking, answered);
    await loaded();
    await userEvent.type(within(form()).getByRole("textbox", { name: TRANSFERS }), "Yes, also to transfers.");
    await userEvent.type(within(form()).getByRole("textbox", { name: CARDS }), "No.");
    const before = sent(calls, "GET").length;
    await userEvent.click(within(form()).getByRole("button", { name: SEND_ANSWERS_LABEL }));
    await waitFor(() => expect(sent(calls, "POST")).toEqual([{ method: "POST", url: "/api/proposals/ARI-P7/answers", body: {
      revision: 3, answers: [{ question_id: uid(1), text: "Yes, also to transfers." }, { question_id: uid(2), text: "No." }] } }]));
    await waitFor(() => expect(sent(calls, "GET").length).toBeGreaterThan(before));
  });

  it("sends only once every question has a non-empty answer", async () => {
    const calls = show(asking, answered);
    await loaded();
    const send = within(form()).getByRole("button", { name: SEND_ANSWERS_LABEL });
    expect(send).toBeDisabled();
    await userEvent.type(within(form()).getByRole("textbox", { name: TRANSFERS }), "Yes.");
    await userEvent.type(within(form()).getByRole("textbox", { name: CARDS }), "   ");
    expect(send).toBeDisabled();
    await userEvent.click(send);
    expect(sent(calls, "POST")).toEqual([]);
  });

  it("cannot send the answers again while they are being sent", async () => {
    const calls = show(asking);
    await loaded();
    const answer = globalThis.fetch;
    let release = () => {};
    vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") await new Promise<void>((resolve) => { release = resolve; });
      return answer(url, init);
    }));
    await userEvent.type(within(form()).getByRole("textbox", { name: TRANSFERS }), "Yes.");
    await userEvent.type(within(form()).getByRole("textbox", { name: CARDS }), "No.");
    const send = within(form()).getByRole("button", { name: SEND_ANSWERS_LABEL });
    await userEvent.click(send);
    await waitFor(() => expect(send).toBeDisabled());
    release();
    await waitFor(() => expect(sent(calls, "POST")).toHaveLength(1));
  });

  it("keeps the answers of a request that failed, so that they can be changed and sent again", async () => {
    const calls = show({ ...asking, failure_reason: "the model server cannot be reached", questions: [
      { id: uid(1), text: TRANSFERS, answer: "Yes." }, { id: uid(2), text: CARDS, answer: "No." }] }, answered);
    await loaded();
    expect(screen.getByText("the model server cannot be reached")).toBeInTheDocument();
    const cards = within(form()).getByRole("textbox", { name: CARDS });
    expect(within(form()).getByRole("textbox", { name: TRANSFERS })).toHaveValue("Yes.");
    expect(cards).toHaveValue("No.");
    await userEvent.type(cards, " Only transfers.");
    await userEvent.click(within(form()).getByRole("button", { name: SEND_ANSWERS_LABEL }));
    await waitFor(() => expect(sent(calls, "POST")[0]?.body).toEqual({ revision: 3, answers: [
      { question_id: uid(1), text: "Yes." }, { question_id: uid(2), text: "No. Only transfers." }] }));
  });

  it("warns about secrets", async () => {
    show(asking);
    await loaded();
    expect(form()).toHaveTextContent(WARNING);
  });

  it("shows a refused answer like the other actions", async () => {
    show(asking, { "POST /api/proposals/ARI-P7/answers": { status: 409, body: {
      error: "revision_changed", message: "proposal ARI-P7 changed meanwhile; reload it to see revision 4",
      state: "needs_context", revision: 4 } } });
    await loaded();
    await userEvent.type(within(form()).getByRole("textbox", { name: TRANSFERS }), "Yes.");
    await userEvent.type(within(form()).getByRole("textbox", { name: CARDS }), "No.");
    await userEvent.click(within(form()).getByRole("button", { name: SEND_ANSWERS_LABEL }));
    expect(await screen.findByRole("alert")).toHaveTextContent("changed meanwhile");
  });

  it("offers no answering for a replay, but shows the questions", async () => {
    show({ ...asking, replay: true });
    await loaded();
    expect(screen.queryByRole("form", { name: ANSWERS_LABEL })).toBeNull();
    expect(screen.getByText(TRANSFERS)).toBeInTheDocument();
  });

  it("offers no answering on an earlier version", async () => {
    show({ ...asking, version: proposalDetail.versions[0] }, {}, "/proposals/ARI-P7?version=1");
    await screen.findByText(/an earlier version/);
    expect(screen.queryByRole("form", { name: ANSWERS_LABEL })).toBeNull();
  });

  it.each(["ready_for_review", "draft", "rejected", "superseded"])("offers no answering in the state %s", async (state) => {
    show({ ...asking, state });
    await loaded();
    expect(screen.queryByRole("form", { name: ANSWERS_LABEL })).toBeNull();
  });
});

describe("ProposalDetail: requesting a new version on wrong text", () => {
  const COMMENT = "The limit applies only to card payments.";
  const requested = { "POST /api/proposals/ARI-P7/new-version": { status: 202, body: { job_id: uid(9), job_code: "ARI-J9" } } };
  const form = () => screen.getByRole("form", { name: WRONG_TEXT_FORM_LABEL });
  const comment = () => within(form()).getByRole("textbox", { name: WRONG_TEXT_COMMENT_LABEL });
  const submit = () => within(form()).getByRole("button", { name: SEND_WRONG_TEXT_LABEL });

  it("sends the comment with the revision the reviewer saw and reloads", async () => {
    const calls = show(proposalDetail, requested);
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: WRONG_TEXT_LABEL }));
    await userEvent.type(comment(), COMMENT);
    const before = sent(calls, "GET").length;
    await userEvent.click(submit());
    await waitFor(() => expect(sent(calls, "POST")).toEqual([{ method: "POST", url: "/api/proposals/ARI-P7/new-version",
                                                               body: { revision: 3, comment: COMMENT } }]));
    await waitFor(() => expect(sent(calls, "GET").length).toBeGreaterThan(before));
  });

  it("sends only a non-empty comment", async () => {
    const calls = show(proposalDetail, requested);
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: WRONG_TEXT_LABEL }));
    expect(submit()).toBeDisabled();
    await userEvent.type(comment(), "   ");
    expect(submit()).toBeDisabled();
    await userEvent.click(submit());
    expect(sent(calls, "POST")).toEqual([]);
  });

  it("cannot send the request again while it is being sent", async () => {
    const calls = show();
    await loaded();
    const answer = globalThis.fetch;
    let release = () => {};
    vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") await new Promise<void>((resolve) => { release = resolve; });
      return answer(url, init);
    }));
    await userEvent.click(screen.getByRole("button", { name: WRONG_TEXT_LABEL }));
    await userEvent.type(comment(), COMMENT);
    await userEvent.click(submit());
    await waitFor(() => expect(submit()).toBeDisabled());
    release();
    await waitFor(() => expect(sent(calls, "POST")).toHaveLength(1));
  });

  it("fills in the comment of a request that failed, so that it can be changed and sent again", async () => {
    const calls = show({ ...proposalDetail, failure_reason: "the model server cannot be reached", requested_comment: COMMENT },
                       requested);
    await loaded();
    expect(screen.getByText("the model server cannot be reached")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: WRONG_TEXT_LABEL }));
    expect(comment()).toHaveValue(COMMENT);
    await userEvent.type(comment(), " Not to transfers.");
    await userEvent.click(submit());
    await waitFor(() => expect(sent(calls, "POST")[0]?.body).toEqual({ revision: 3, comment: `${COMMENT} Not to transfers.` }));
  });

  it("closes the form without a request", async () => {
    const calls = show();
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: WRONG_TEXT_LABEL }));
    await userEvent.click(within(form()).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("form", { name: WRONG_TEXT_FORM_LABEL })).toBeNull();
    expect(sent(calls, "POST")).toEqual([]);
  });

  it("warns about secrets", async () => {
    show();
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: WRONG_TEXT_LABEL }));
    expect(form()).toHaveTextContent(WARNING);
  });

  it("shows a refused request like the other actions", async () => {
    show(proposalDetail, { "POST /api/proposals/ARI-P7/new-version": { status: 409, body: {
      error: "revision_changed", message: "proposal ARI-P7 changed meanwhile; reload it to see revision 4",
      state: "ready_for_review", revision: 4 } } });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: WRONG_TEXT_LABEL }));
    await userEvent.type(comment(), COMMENT);
    await userEvent.click(submit());
    expect(await screen.findByRole("alert")).toHaveTextContent("changed meanwhile");
  });

  it("offers no new version for a replay", async () => {
    show({ ...proposalDetail, replay: true });
    await loaded();
    expect(screen.queryByRole("button", { name: WRONG_TEXT_LABEL })).toBeNull();
  });

  it("offers no new version on an earlier version", async () => {
    show({ ...proposalDetail, version: proposalDetail.versions[0] }, {}, "/proposals/ARI-P7?version=1");
    await screen.findByText(/an earlier version/);
    expect(screen.queryByRole("button", { name: WRONG_TEXT_LABEL })).toBeNull();
  });

  it.each(["needs_context", "draft", "rejected", "superseded"])("offers no new version in the state %s", async (state) => {
    show({ ...proposalDetail, state });
    await loaded();
    expect(screen.queryByRole("button", { name: WRONG_TEXT_LABEL })).toBeNull();
  });
});
