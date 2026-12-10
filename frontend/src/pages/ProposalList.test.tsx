// The proposals of one team.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { proposalStateLabel } from "@/lib/labels";
import ProposalList, { TEAM_KEY } from "@/pages/ProposalList";
import { uid } from "@/test/fixtures";
import { proposalSummaries } from "@/test/proposalFixtures";

const TEAMS = ["team-b", "team-c", "team-docs"];

const COUNTS = { draft: 1, ready_for_review: 2, needs_context: 1, waiting_for_deployment: 0, applying: 0,
                 apply_failed: 1, accepted: 4, rejected: 1, outdated: 0, superseded: 2, not_needed: 0 };

function serve(proposals: unknown = proposalSummaries) {
  const fetch = vi.fn(async (url: RequestInfo | URL) => {
    const path = String(url);
    const body = path.startsWith("/api/teams") ? TEAMS : path.startsWith("/api/proposals/counts") ? COUNTS : proposals;
    return new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

const proposalCalls = (fetch: ReturnType<typeof serve>) =>
  fetch.mock.calls.map(([url]) => String(url)).filter((url) => url.startsWith("/api/proposals") && !url.includes("counts"));

function show(path = "/proposals") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}><ProposalList /></MemoryRouter>
    </QueryClientProvider>);
}

beforeEach(() => localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("ProposalList", () => {
  it("shows the proposals to review of the first team by default", async () => {
    const fetch = serve();
    show();
    expect(await screen.findByRole("link", { name: "ARI-P7" })).toHaveAttribute("href", "/proposals/ARI-P7");
    expect(proposalCalls(fetch).at(-1)).toBe("/api/proposals?team=team-b&state=ready_for_review&state=needs_context");
    expect(screen.getByRole("combobox", { name: "Team" })).toHaveValue("team-b");
  });

  it("shows one row per proposal with what the reviewer needs", async () => {
    serve();
    show();
    const row = (await screen.findByRole("link", { name: "ARI-P7" })).closest("tr")!;
    expect(within(row).getByText("customer-docs:guide/payments.md")).toBeInTheDocument();
    expect(within(row).getByText(proposalStateLabel("ready_for_review"))).toBeInTheDocument();
    expect(within(row).getByRole("cell", { name: "1" })).toBeInTheDocument();
    expect(within(row).getByRole("link", { name: "payment-config ARI-C12" })).toHaveAttribute("href", "/changes/ARI-C12");
    const other = screen.getByRole("link", { name: "ARI-P9" }).closest("tr")!;
    expect(within(other).getByText(proposalStateLabel("needs_context"))).toBeInTheDocument();
  });

  it("remembers the chosen team and asks for its proposals", async () => {
    const fetch = serve();
    show();
    await screen.findByRole("link", { name: "ARI-P7" });
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Team" }), "team-c");
    expect(localStorage.getItem(TEAM_KEY)).toBe("team-c");
    await vi.waitFor(() => expect(proposalCalls(fetch).at(-1)).toContain("team=team-c"));
  });

  it("starts with the remembered team", async () => {
    localStorage.setItem(TEAM_KEY, "team-docs");
    const fetch = serve();
    show();
    await screen.findByRole("link", { name: "ARI-P7" });
    expect(proposalCalls(fetch).at(-1)).toContain("team=team-docs");
  });

  it.each([
    ["Being prepared", "state=draft"],
    ["Being written", "state=applying&state=apply_failed&state=waiting_for_deployment"],
    ["Closed", "state=accepted&state=rejected&state=outdated&state=superseded&state=not_needed"],
  ])("filters the states as %s", async (filter, query) => {
    const fetch = serve();
    show();
    await screen.findByRole("link", { name: "ARI-P7" });
    await userEvent.click(screen.getByRole("button", { name: new RegExp(`^${filter}`) }));
    await vi.waitFor(() => expect(proposalCalls(fetch).at(-1)).toBe(`/api/proposals?team=team-b&${query}`));
    expect(screen.getByRole("button", { name: new RegExp(`^${filter}`) })).toHaveAttribute("aria-pressed", "true");
  });

  it("starts with the filter named in the address", async () => {
    const fetch = serve();
    show("/proposals?state=closed");
    await screen.findByRole("link", { name: "ARI-P7" });
    expect(proposalCalls(fetch)[0]).toBe("/api/proposals?team=team-b&state=accepted&state=rejected&state=outdated&state=superseded&state=not_needed");
    expect(screen.getByRole("button", { name: /^Closed/ })).toHaveAttribute("aria-pressed", "true");
  });

  it("shows every state with the filter All", async () => {
    const fetch = serve();
    show();
    await screen.findByRole("link", { name: "ARI-P7" });
    await userEvent.click(screen.getByRole("button", { name: /^All/ }));
    await vi.waitFor(() => expect(proposalCalls(fetch).at(-1)).toBe("/api/proposals?team=team-b"));
  });

  it("shows on every filter the number of proposals of the team", async () => {
    const fetch = serve();
    show();
    await screen.findByRole("link", { name: "ARI-P7" });
    const counts = fetch.mock.calls.map(([url]) => String(url)).filter((url) => url.startsWith("/api/proposals/counts"));
    expect(counts.at(-1)).toBe("/api/proposals/counts?team=team-b");
    await vi.waitFor(() => expect(screen.getByRole("button", { name: /^To review/ })).toHaveTextContent("3"));
    expect(screen.getByRole("button", { name: /^Being written/ })).toHaveTextContent("1");
    expect(screen.getByRole("button", { name: /^Closed/ })).toHaveTextContent("7");
    expect(screen.getByRole("button", { name: /^All/ })).toHaveTextContent("12");
  });

  it("says why a draft could not be prepared", async () => {
    serve([{ ...proposalSummaries[0], id: uid(11), code: "ARI-P11", state: "draft", failure_reason: "the answer of the model failed validation" }]);
    show();
    const row = (await screen.findByRole("link", { name: "ARI-P11" })).closest("tr")!;
    expect(within(row).getByText(proposalStateLabel("draft", "the answer of the model failed validation"))).toBeInTheDocument();
    expect(within(row).getByText("the answer of the model failed validation")).toBeInTheDocument();
  });

  it("says when there is nothing to show", async () => {
    serve([]);
    show();
    expect(await screen.findByText("No proposals of team-b in To review.")).toBeInTheDocument();
  });
});
