// The overview: what waits for a person, what runs, what is done, and the retry of what failed.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Overview as Data } from "@/api/client";
import { QUESTION_LABEL, activityText, reasonKindLabel, sectionCountLabel } from "@/lib/labels";
import Overview, { FILTERS_KEY, refetchInterval } from "@/pages/Overview";
import { UUID, uid } from "@/test/fixtures";
import { card, overview, quiet } from "@/test/systemFixtures";

const TEAMS = ["team-docs", "team-ops"];
const REPOSITORIES = ["payment-config", "shipping-config"];

function serve(body: unknown = overview) {
  const fetch = vi.fn(async (url: RequestInfo | URL) => {
    const path = String(url);
    const reply = path.startsWith("/api/teams") ? TEAMS : path.startsWith("/api/repositories") ? REPOSITORIES : body;
    return new Response(JSON.stringify(reply), { headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter><Overview /></MemoryRouter></QueryClientProvider>);
}

const group = (name: string) => screen.getByRole("region", { name: new RegExp(`^${name}`) });
const names = (region: HTMLElement) =>
  within(region).queryAllByRole("listitem").map((item) => within(item).getAllByText(/^ARI-[A-Z]\d+$|\.md$/)[0].textContent);
const overviewCalls = (fetch: ReturnType<typeof serve>) =>
  fetch.mock.calls.map(([url]) => String(url)).filter((url) => url.startsWith("/api/overview"));

beforeEach(() => localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("Overview", () => {
  it("names every item by its code and never shows a UUID", async () => {
    serve();
    show();
    await screen.findByText("ARI-P43");
    expect(screen.getByRole("link", { name: "ARI-C14" })).toHaveAttribute("href", "/changes/ARI-C14");
    expect(document.body.textContent).not.toMatch(UUID);
  });

  it("shows what waits for a person first, then what runs, then what is done, with their numbers", async () => {
    serve();
    show();
    await screen.findByText("ARI-P43");
    const regions = screen.getAllByRole("region");
    expect(regions).toHaveLength(3);
    expect(regions[0]).toHaveAccessibleName(/^Needs you.*\(4\)/);
    expect(regions[1]).toHaveAccessibleName(/^In progress.*\(3\)/);
    expect(regions[2]).toHaveAccessibleName(/^Done.*7 days.*\(1\)/);
  });

  it("sums up what needs a person, what waits for review, what runs, and what is done", async () => {
    serve();
    show();
    await screen.findByText("ARI-P43");
    const summary = screen.getByRole("group", { name: "Summary" });
    expect(within(summary).getAllByRole("term")).toHaveLength(4);
    expect(within(summary).getAllByRole("definition").map((d) => d.textContent)).toEqual(["4", "2", "3", "1"]);
  });

  it("puts what needs action before what waits for review", async () => {
    serve();
    show();
    await screen.findByText("ARI-P43");
    expect(names(group("Needs you"))).toEqual(["ARI-C11", "customer-docs:keys.md", "ARI-P43", "ARI-P42"]);
  });

  it("shows received, analysed, and written items in progress", async () => {
    serve();
    show();
    await screen.findByText("ARI-P43");
    expect(names(group("In progress"))).toEqual(["ARI-T22", "ARI-C14", "ARI-P40"]);
  });

  it("shows a change with its commit message and what happens now", async () => {
    serve();
    show();
    await screen.findByText("ARI-P43");
    const row = within(group("In progress")).getByRole("link", { name: /ARI-C14/ }).closest("li")!;
    expect(within(row).getByRole("link", { name: /ARI-C14/ })).toHaveAttribute("href", "/changes/ARI-C14");
    expect(row).toHaveTextContent("Give two weeks for refunds");
    expect(row).toHaveTextContent(activityText(overview.lanes[1].cards[0].activity!));
  });

  it("shows a proposal with its document, team, change, and sections", async () => {
    serve();
    show();
    const link = await screen.findByRole("link", { name: /ARI-P43/ });
    expect(link).toHaveAttribute("href", "/proposals/ARI-P43");
    const proposal = link.closest("li")!;
    expect(proposal).toHaveTextContent("faq.md");
    expect(proposal).toHaveTextContent("team-docs");
    expect(proposal).toHaveTextContent("ARI-C13");
    expect(proposal).toHaveTextContent(sectionCountLabel(2));
    expect(screen.getByText("ARI-P42").closest("li")!).toHaveTextContent(QUESTION_LABEL);
  });

  it("tells a failure from what is left to a person", async () => {
    serve();
    show();
    await screen.findByText("ARI-P43");
    const failed = within(group("Needs you")).getByText("ARI-C11").closest("li")!;
    expect(failed).toHaveTextContent(reasonKindLabel("failed"));
    expect(failed).toHaveTextContent("the model did not answer");
    const byHand = within(group("Needs you")).getByText(/keys\.md/).closest("li")!;
    expect(byHand).toHaveTextContent(reasonKindLabel("by_hand"));
    expect(byHand).toHaveTextContent("contains a value that looks like a secret");
    expect(within(byHand).getByRole("link")).toHaveAttribute("href", "/changes/ARI-C10");
  });

  it("keeps what is done folded until it is opened", async () => {
    serve();
    show();
    await screen.findByText("ARI-P43");
    const done = screen.getByText("ARI-P39");
    expect(done).not.toBeVisible();
    await userEvent.click(within(group("Done")).getByText(/^Done/));
    expect(done).toBeVisible();
  });

  it("leads to the older changes and the closed proposals", async () => {
    serve();
    show();
    await screen.findByText("ARI-P43");
    const done = group("Done");
    expect(within(done).getByRole("link", { name: "Changes" })).toHaveAttribute("href", "/changes");
    expect(within(done).getByRole("link", { name: "Proposals" })).toHaveAttribute("href", "/proposals?state=closed");
  });

  it("filters by team and repository through the API and remembers the choice", async () => {
    const fetch = serve();
    show();
    await screen.findByText("ARI-P43");
    expect(overviewCalls(fetch)[0]).toBe("/api/overview");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Team" }), "team-ops");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Repository" }), "shipping-config");
    await vi.waitFor(() => expect(overviewCalls(fetch).at(-1)).toBe("/api/overview?team=team-ops&repository=shipping-config"));
    expect(JSON.parse(localStorage.getItem(FILTERS_KEY)!)).toEqual({ team: "team-ops", repository: "shipping-config" });
  });

  it("starts with the remembered filters", async () => {
    localStorage.setItem(FILTERS_KEY, JSON.stringify({ team: "team-docs", repository: "" }));
    const fetch = serve();
    show();
    await screen.findByText("ARI-P43");
    expect(overviewCalls(fetch)[0]).toBe("/api/overview?team=team-docs");
  });

  it("reloads while something is received, analysed, or written", () => {
    expect(refetchInterval(overview)).toBeGreaterThan(0);
    expect(refetchInterval(quiet)).toBe(false);
    expect(refetchInterval(undefined)).toBe(false);
  });

  it("offers no Retry for what is left to a person or waits for review", async () => {
    serve();
    show();
    await screen.findByText("ARI-P43");
    const byHand = within(group("Needs you")).getByText(/keys\.md/).closest("li")!;
    expect(within(byHand).queryByRole("button", { name: "Retry" })).toBeNull();
    const review = within(group("Needs you")).getByText("ARI-P43").closest("li")!;
    expect(within(review).queryByRole("button", { name: "Retry" })).toBeNull();
    expect(within(group("In progress")).queryAllByRole("button", { name: "Retry" })).toHaveLength(0);
  });

  it("shows an empty group without rows", async () => {
    serve(quiet);
    show();
    await screen.findByText("ARI-P43");
    expect(group("In progress")).toHaveAccessibleName(/\(0\)/);
    expect(within(group("In progress")).queryAllByRole("listitem")).toHaveLength(0);
  });
});

describe("Overview: retrying what failed", () => {
  const failing: Data = {
    lanes: overview.lanes.map((lane) => lane.name !== "needs_action" ? lane : { ...lane, cards: [
      card("trigger", 21, { state: "failed", reason: "the Git server did not answer", reason_kind: "failed", retryable: true }),
      card("change", 11, { state: "unprocessed", reason: "the model did not answer", reason_kind: "failed", retryable: true }),
      card("change", 15, { state: "unprocessed", reason: "the file could not be read", reason_kind: "failed" }),
      card("document", 6, { target: "customer-docs", document_path: "limits.md", change_code: "ARI-C10",
                            state: "unprocessed", reason: "no valid answer", reason_kind: "failed", retryable: true }),
      card("proposal", 41, { target: "customer-docs", document_path: "refunds.md", state: "apply_failed",
                             reason: "push rejected", reason_kind: "failed", revision: 5, retryable: true }),
      card("proposal", 44, { target: "customer-docs", document_path: "replayed.md", state: "apply_failed",
                             reason: "push rejected", reason_kind: "failed", revision: 3 }),
      card("proposal", 38, { target: "customer-docs", document_path: "old.md", state: "outdated",
                             reason: "edited outside", reason_kind: "by_hand", revision: 2 }),
      card("document", 5, { target: "customer-docs", document_path: "keys.md", change_code: "ARI-C10",
                            state: "unprocessed", reason: "looks like a secret", reason_kind: "by_hand" }),
    ] }),
  };

  type Call = { method: string; url: string; body: unknown };

  function serveActions(reply: { status: number; body: unknown } = { status: 202, body: { job_id: uid(9), job_code: "ARI-J9" } }) {
    const calls: Call[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const path = String(url);
      const method = init?.method ?? "GET";
      calls.push({ method, url: path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (method === "POST") return new Response(JSON.stringify(reply.body), { status: reply.status, headers: { "Content-Type": "application/json" } });
      const body = path.startsWith("/api/teams") ? TEAMS : path.startsWith("/api/repositories") ? REPOSITORIES : failing;
      return new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
    }));
    return calls;
  }

  const row = (name: string | RegExp) => within(group("Needs you")).getByText(name).closest("li")!;
  const overviewLoads = (calls: Call[]) => calls.filter((c) => c.method === "GET" && c.url.startsWith("/api/overview")).length;

  it("offers Retry only on the rows that failed and whose retry would be accepted", async () => {
    serveActions();
    show();
    await screen.findByText("ARI-C11");
    for (const name of ["ARI-T21", "ARI-C11", /limits\.md/, "ARI-P41"]) {
      expect(within(row(name)).getByRole("button", { name: "Retry" })).toBeInTheDocument();
    }
    for (const name of ["ARI-C15", "ARI-P44", "ARI-P38", /keys\.md/, "ARI-P43"]) {
      expect(within(row(name)).queryByRole("button", { name: "Retry" })).toBeNull();
    }
  });

  it.each([
    ["a trigger", "ARI-T21", "/api/triggers/ARI-T21/retry", undefined],
    ["a change", "ARI-C11", "/api/changes/ARI-C11/retry", undefined],
    ["a document", /limits\.md/, `/api/document-results/${uid(6)}/retry`, undefined],
    ["a proposal", "ARI-P41", "/api/proposals/ARI-P41/retry", { revision: 5 }],
  ] as const)("retries %s and reloads the overview", async (_, name, url, body) => {
    const calls = serveActions();
    show();
    await screen.findByText("ARI-C11");
    const before = overviewLoads(calls);
    await userEvent.click(within(row(name)).getByRole("button", { name: "Retry" }));
    await vi.waitFor(() => expect(calls.filter((c) => c.method === "POST")).toEqual([{ method: "POST", url, body }]));
    await vi.waitFor(() => expect(overviewLoads(calls)).toBeGreaterThan(before));
  });

  it("shows why a retry was refused", async () => {
    serveActions({ status: 409, body: { error: "job_active", message: "change ARI-C11 already has job ARI-J3, which waits or runs" } });
    show();
    await screen.findByText("ARI-C11");
    await userEvent.click(within(row("ARI-C11")).getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already has job ARI-J3");
  });
});
