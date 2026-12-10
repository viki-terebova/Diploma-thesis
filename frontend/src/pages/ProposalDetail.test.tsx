// The detail of one proposal, read-only.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ProposalDetail as Detail } from "@/api/client";
import {
  EDITED_LABEL, PROCESSED_AGAIN_AS_LABEL, decisionLabel, endLabel, hintOutcomeLabel, linkLabel, markingLabel, problemLabel,
  proposalStateLabel, versionReasonLabel,
} from "@/lib/labels";
import ProposalDetail, { DIFF_VIEW_KEY, refetchInterval } from "@/pages/ProposalDetail";
import { UUID, uid } from "@/test/fixtures";
import { proposalDetail } from "@/test/proposalFixtures";

function show(body: unknown = proposalDetail, path = "/proposals/ARI-P7", status = 200) {
  const fetch = vi.fn(async (_url: RequestInfo | URL) =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes><Route path="/proposals/:id" element={<ProposalDetail />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return fetch;
}

const card = (heading: string) => screen.getByRole("article", { name: heading });

beforeEach(() => localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("ProposalDetail: the header", () => {
  it("names the proposal by its code and never shows a UUID", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    expect(document.body.textContent).not.toMatch(UUID);
  });

  it("shows the proposal, its document, state, team, revision, and version", async () => {
    const fetch = show();
    expect(await screen.findByRole("heading", { name: "ARI-P7" })).toBeInTheDocument();
    expect(String(fetch.mock.calls[0][0])).toBe("/api/proposals/ARI-P7");
    expect(screen.getByRole("link", { name: "customer-docs:guide/payments.md" })).toHaveAttribute("href", proposalDetail.document_link);
    expect(screen.getByText(proposalStateLabel("ready_for_review"))).toBeInTheDocument();
    expect(screen.getByText("team-b")).toBeInTheDocument();
    expect(screen.getByText(/Revision\D*3/)).toBeInTheDocument();
    expect(screen.getByText(new RegExp(`2\\D+2\\D+${versionReasonLabel("wrong_text")}`))).toBeInTheDocument();
    expect(screen.getByText(/Say one minute\./)).toBeInTheDocument();
  });

  it("links the changes it is based on and the proposal it supersedes", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    expect(screen.getByRole("link", { name: "payment-config ARI-C12" })).toHaveAttribute("href", "/changes/ARI-C12");
    expect(screen.getByRole("link", { name: "ARI-P6" })).toHaveAttribute("href", "/proposals/ARI-P6");
  });

  it("opens an earlier version read-only from History", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    await userEvent.click(screen.getByRole("tab", { name: "History" }));
    expect(screen.getByRole("link", { name: /Version 1/ })).toHaveAttribute("href", "/proposals/ARI-P7?version=1");
  });

  it("reads an earlier version from the API and says it is not the current one", async () => {
    const earlier = { ...proposalDetail, version: proposalDetail.versions[0] };
    const fetch = show(earlier, "/proposals/ARI-P7?version=1");
    expect(await screen.findByText(/an earlier version/)).toBeInTheDocument();
    expect(String(fetch.mock.calls[0][0])).toBe("/api/proposals/ARI-P7/versions/1");
  });

  it("shows the questions of the model", async () => {
    show({ ...proposalDetail, state: "needs_context", questions: [{ id: uid(1), text: "Does it apply to bank transfers?", answer: null }] });
    const questions = await screen.findByRole("region", { name: "Questions of the model" });
    expect(within(questions).getByText("Does it apply to bank transfers?")).toBeInTheDocument();
  });

  it("shows why a draft could not be prepared", async () => {
    show({ ...proposalDetail, state: "draft", failure_reason: "the answer of the model failed validation",
           version: null, versions: [], sections: [], hints: [] });
    expect(await screen.findByText("the answer of the model failed validation")).toBeInTheDocument();
    expect(screen.getByText(proposalStateLabel("draft", "the answer of the model failed validation"))).toBeInTheDocument();
  });

  it("links the commit an accepted proposal was written in", async () => {
    show({ ...proposalDetail, state: "accepted",
           written: { commit: "d".repeat(40), commit_link: `https://git.example.com/docs/-/commit/${"d".repeat(40)}`,
                      written_at: "2026-11-13T10:00:00Z" } });
    const link = await screen.findByRole("link", { name: "ddddddd" });
    expect(link).toHaveAttribute("href", `https://git.example.com/docs/-/commit/${"d".repeat(40)}`);
    expect(screen.getByRole("link", { name: "d".repeat(7) })).toBeInTheDocument();
  });

  it("shows that the proposal is being written and reloads until it is done", async () => {
    show({ ...proposalDetail, state: "applying" });
    expect(await screen.findByText(proposalStateLabel("applying"))).toBeInTheDocument();
    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(refetchInterval({ ...proposalDetail, state: "applying" })).toBeGreaterThan(0);
    expect(refetchInterval({ ...proposalDetail, state: "draft" })).toBeGreaterThan(0);
    expect(refetchInterval(proposalDetail)).toBe(false);
    expect(refetchInterval(undefined)).toBe(false);
  });

  it("shows that a proposal does not exist", async () => {
    show({ error: "not_found", message: "proposal ARI-P7 does not exist" }, "/proposals/ARI-P7", 404);
    expect(await screen.findByRole("alert")).toHaveTextContent("proposal ARI-P7 does not exist");
  });

  it("reloads an outdated proposal that is processed again until its new proposal exists", () => {
    const outdated: Detail = { ...proposalDetail, state: "outdated", failure_reason: "edited outside", failure_kind: "by_hand",
                               process: { ...proposalDetail.process!, active: true } };
    const failed = { ...outdated, reprocessed: true, process: { ...proposalDetail.process!, active: false } };
    expect(refetchInterval({ ...outdated, reprocessed: true, superseded_by: null })).toBeGreaterThan(0);
    expect(refetchInterval({ ...outdated, reprocessed: true, superseded_by: "ARI-P8" })).toBe(false);
    expect(refetchInterval(failed)).toBe(false);
    expect(refetchInterval(outdated)).toBe(false);
  });

  it("links the new proposal of an outdated proposal that was processed again", async () => {
    show({ ...proposalDetail, state: "outdated", failure_reason: "edited outside", failure_kind: "by_hand", reprocessed: true,
           superseded_by: "ARI-P8" });
    await screen.findByRole("heading", { name: "ARI-P7" });
    expect(screen.getByText(PROCESSED_AGAIN_AS_LABEL)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "ARI-P8" })).toHaveAttribute("href", "/proposals/ARI-P8");
  });
});

describe("ProposalDetail: a section", () => {
  it("names the section, its new heading, and how it was found", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    const section = card("Payment time limit");
    expect(section).toHaveTextContent("Payment window");
    expect(within(section).getByText(linkLabel(["catalog", "search"]))).toBeInTheDocument();
    expect(within(card("Search terms")).getByText(linkLabel(["search"]))).toBeInTheDocument();
  });

  it("says why the section is edited: the key changes and the quality problems", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    const why = within(card("Payment time limit")).getByRole("group", { name: "Why" });
    expect(why).toHaveTextContent(/payment\.timeout_seconds\D*30\D*60/);
    expect(why).toHaveTextContent(problemLabel("correctness"));
    expect(why).toHaveTextContent(problemLabel("up_to_dateness"));
  });

  it("shows the difference as one text by default", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    const diff = within(card("Payment time limit")).getByRole("figure", { name: "Difference" });
    expect(within(diff).getByText("30 seconds", { selector: "del" })).toBeInTheDocument();
    expect(within(diff).getByText((_, el) => el?.tagName === "INS" && el.textContent === "one minute")).toBeInTheDocument();
  });

  it("shows the old and the new text side by side on request and remembers it", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    await userEvent.click(screen.getByRole("button", { name: "Side by side" }));
    const diff = within(card("Payment time limit")).getByRole("figure", { name: "Difference" });
    expect(within(diff).getByRole("region", { name: "Old" })).toHaveTextContent("Unpaid orders are cancelled after 30 seconds.");
    expect(within(diff).getByRole("region", { name: "New" })).toHaveTextContent("Unpaid orders are cancelled after one minute.");
    expect(localStorage.getItem(DIFF_VIEW_KEY)).toBe("side-by-side");
  });

  it("highlights the removed words on the left and the added words on the right side by side", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    await userEvent.click(screen.getByRole("button", { name: "Side by side" }));
    const diff = within(card("Payment time limit")).getByRole("figure", { name: "Difference" });
    const before = within(diff).getByRole("region", { name: "Old" });
    const after = within(diff).getByRole("region", { name: "New" });
    expect(within(before).getByText("30 seconds", { selector: "del" })).toBeInTheDocument();
    expect(before.querySelector("ins")).toBeNull();
    expect(within(after).getByText((_, el) => el?.tagName === "INS" && el.textContent === "one minute")).toBeInTheDocument();
    expect(after.querySelector("del")).toBeNull();
    expect(within(after).getByText("one minute", { selector: "mark" })).toBeInTheDocument();
  });

  it("compares with the reviewer's final text when there is one", async () => {
    const edited = structuredClone(proposalDetail) as Detail;
    edited.sections[0].final_text = "Unpaid orders are cancelled after 1 minute.\n";
    show(edited);
    await screen.findByRole("heading", { name: "ARI-P7" });
    const section = card("Payment time limit");
    expect(within(section).getByText(EDITED_LABEL)).toBeInTheDocument();
    expect(within(section).getByRole("figure", { name: "Difference" })).toHaveTextContent("1 minute");
  });

  it("does not call a section edited when its final text is the proposed text", async () => {
    const accepted = structuredClone(proposalDetail) as Detail;
    accepted.sections[0].final_text = accepted.sections[0].proposed_text;
    show(accepted);
    await screen.findByRole("heading", { name: "ARI-P7" });
    expect(within(card("Payment time limit")).queryByText(EDITED_LABEL)).toBeNull();
  });

  it("highlights the marked parts with their justification", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    const section = card("Payment time limit");
    const diff = within(section).getByRole("figure", { name: "Difference" });
    expect(within(diff).getByText("one minute", { selector: "mark" })).toBeInTheDocument();
    expect(within(diff).getByText("cancelled", { selector: "mark" })).toBeInTheDocument();
    const markings = within(section).getByRole("list", { name: "Marked parts" });
    expect(markings).toHaveTextContent(markingLabel("observation"));
    expect(markings).toHaveTextContent("60 seconds of k1.");
    expect(markings).toHaveTextContent(markingLabel("added_by_check"));
  });

  it("shows the warnings and keeps the value sources collapsed", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    const section = card("Payment time limit");
    expect(section).toHaveTextContent("only 40 % of the words of the old text are kept");
    const sources = within(section).getByText(/Value sources/).closest("details")!;
    expect(sources).not.toHaveAttribute("open");
    expect(sources).toHaveTextContent("one minute ← key change config/payment.yaml payment.timeout_seconds");
  });

  it("shows a section without an edit and a section left out with their reasons", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    expect(card("Currency")).toHaveTextContent(endLabel("no_edit_needed"));
    expect(card("Currency")).toHaveTextContent("Not about time.");
    const keys = card("Keys");
    expect(within(keys).getByText(/contains a value that looks like a secret; edit by hand/)).toBeInTheDocument();
    expect(within(keys).getByText("key = ***")).toBeInTheDocument();
  });

  it("never renders the Markdown as HTML", async () => {
    const html = structuredClone(proposalDetail) as Detail;
    html.sections[0].proposed_text = '<img src="https://tracker.example/x.png"> **bold**\n';
    show(html);
    await screen.findByRole("heading", { name: "ARI-P7" });
    expect(document.querySelector("img")).toBeNull();
    expect(document.querySelector("strong")).toBeNull();
    expect(card("Payment time limit")).toHaveTextContent('<img src="https://tracker.example/x.png"> **bold**');
  });

  it("lists the hints with their reason", async () => {
    show();
    const hints = await screen.findByRole("region", { name: "Hints" });
    expect(hints).toHaveTextContent("Support");
    expect(hints).toHaveTextContent("May mention the time limit.");
  });

  it("shows what happened to each hint and links the proposal that holds its section", async () => {
    show();
    const hints = await screen.findByRole("region", { name: "Hints" });
    const [support, fees] = within(hints).getAllByRole("listitem");
    expect(support).toHaveTextContent(hintOutcomeLabel("added"));
    expect(fees).toHaveTextContent(hintOutcomeLabel("in_another_proposal"));
    expect(within(fees).getByRole("link", { name: "ARI-P9" })).toHaveAttribute("href", "/proposals/ARI-P9");
  });
});

describe("ProposalDetail: the line and the tabs", () => {
  const documents = () => screen.getByRole("list", { name: "Documents" });

  it("shows the line of its change with its own row highlighted", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    expect(screen.getByRole("list", { name: "Change" })).toBeInTheDocument();
    const own = within(documents()).getByRole("listitem", { name: /guide\/payments\.md/ });
    expect(own).toHaveAttribute("aria-current", "true");
    expect(within(documents()).getByRole("listitem", { name: /guide\/limits\.md/ })).toHaveTextContent("Failed: no handler");
  });

  it("opens the change from a step 1-4 of the line", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    const resolve = within(screen.getByRole("list", { name: "Change" })).getByRole("link", { name: /Choose sections/ });
    expect(resolve).toHaveAttribute("href", "/changes/ARI-C12");
  });

  it("has the tabs Sections, History, and Jobs and opens Sections", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Sections (2)", "History", "Jobs"]);
    expect(screen.getByRole("tab", { name: /Sections/ })).toHaveAttribute("aria-selected", "true");
  });

  it("shows the versions and the decisions in History", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    await userEvent.click(screen.getByRole("tab", { name: "History" }));
    const history = screen.getByRole("tabpanel");
    expect(within(history).getByRole("link", { name: /Version 1/ })).toHaveAttribute("href", "/proposals/ARI-P7?version=1");
    expect(history).toHaveTextContent(versionReasonLabel("wrong_text"));
    expect(history).toHaveTextContent(decisionLabel("reject", "no_documentation_needed"));
    expect(history).toHaveTextContent("Not for customers.");
  });

  it("shows the document a reviewer named with a rejection for the wrong place", async () => {
    show({ ...proposalDetail, state: "rejected", decisions: [{ action: "reject", reason: "wrong_place", comment: "In the FAQ.",
                                                               place: "customer-docs:guide/faq.md", decided_at: "2026-11-10T16:00:00Z",
                                                               decided_by: "Jana Nováková", automatic: false }] });
    await screen.findByRole("heading", { name: "ARI-P7" });
    await userEvent.click(screen.getByRole("tab", { name: "History" }));
    const history = screen.getByRole("tabpanel");
    expect(history).toHaveTextContent(decisionLabel("reject", "wrong_place"));
    expect(history).toHaveTextContent("customer-docs:guide/faq.md");
    expect(history).toHaveTextContent("In the FAQ.");
  });

  it("tells an automatic acceptance from one by a person in History", async () => {
    show({ ...proposalDetail, state: "accepted", decisions: [{ action: "accept", reason: null, comment: null, place: null,
                                                               decided_at: "2026-11-10T16:00:00Z", decided_by: null,
                                                               automatic: true }] });
    await screen.findByRole("heading", { name: "ARI-P7" });
    await userEvent.click(screen.getByRole("tab", { name: "History" }));
    const history = screen.getByRole("tabpanel");
    expect(decisionLabel("accept", null, true)).not.toBe(decisionLabel("accept", null));
    expect(history).toHaveTextContent(decisionLabel("accept", null, true));
  });

  it("marks a section in a document a reviewer named", async () => {
    const detail = structuredClone(proposalDetail) as Detail;
    detail.sections[1].link_sources = ["reviewer", "search"];
    show(detail);
    await screen.findByRole("heading", { name: "ARI-P7" });
    expect(within(card("Search terms")).getByText(linkLabel(["reviewer", "search"]))).toBeInTheDocument();
  });

  it("shows the jobs of its own document with the model requests collapsed in Jobs", async () => {
    show();
    await screen.findByRole("heading", { name: "ARI-P7" });
    await userEvent.click(screen.getByRole("tab", { name: "Jobs" }));
    const jobs = screen.getByRole("tabpanel");
    expect(within(jobs).getByText("prepare_proposal")).toBeInTheDocument();
    expect(within(jobs).getByText(/Request 1/).closest("details")).not.toHaveAttribute("open");
  });

  it("shows the questions of the model above the tabs", async () => {
    show({ ...proposalDetail, state: "needs_context", questions: [{ id: uid(1), text: "Does it apply to transfers?", answer: null }] });
    const questions = await screen.findByRole("region", { name: "Questions of the model" });
    const tabs = screen.getByRole("tablist");
    expect(questions.compareDocumentPosition(tabs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
