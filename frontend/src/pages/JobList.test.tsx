// The jobs of the queue, read-only.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import JobList from "@/pages/JobList";
import { UUID } from "@/test/fixtures";
import { jobCounts, jobs } from "@/test/systemFixtures";

function serve() {
  const fetch = vi.fn(async (url: RequestInfo | URL) => {
    const body = String(url).startsWith("/api/jobs/counts") ? jobCounts : jobs;
    return new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter><JobList /></MemoryRouter></QueryClientProvider>);
}

const listCalls = (fetch: ReturnType<typeof serve>) =>
  fetch.mock.calls.map(([url]) => String(url)).filter((url) => url.startsWith("/api/jobs") && !url.includes("counts"));

afterEach(() => vi.unstubAllGlobals());

describe("JobList", () => {
  it("names every job by its code and never shows a UUID", async () => {
    serve();
    show();
    expect(await screen.findByText("ARI-J8")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(UUID);
  });

  it("lists the jobs with their step, state, attempts, error, and what they belong to", async () => {
    serve();
    show();
    const failed = (await screen.findByText("resolve_change")).closest("tr")!;
    expect(within(failed).getByText("4")).toBeInTheDocument();
    expect(within(failed).getAllByRole("cell").some((c) => /^3\D+3$/.test(c.textContent ?? ""))).toBe(true);
    expect(within(failed).getByText("model unavailable")).toBeInTheDocument();
    expect(within(failed).getByRole("link", { name: "ARI-C11" })).toHaveAttribute("href", "/changes/ARI-C11");
    const write = screen.getByText("write_proposal").closest("tr")!;
    expect(within(write).getByRole("link", { name: "ARI-P40" })).toHaveAttribute("href", "/proposals/ARI-P40");
  });

  it("filters by state with buttons that show the number of jobs", async () => {
    const fetch = serve();
    show();
    await screen.findByText("resolve_change");
    expect(listCalls(fetch)[0]).toBe("/api/jobs");
    const failed = screen.getByRole("button", { name: /^Failed/ });
    expect(failed).toHaveTextContent("1");
    expect(screen.getByRole("button", { name: /^Done/ })).toHaveTextContent("5");
    await userEvent.click(failed);
    await vi.waitFor(() => expect(listCalls(fetch).at(-1)).toBe("/api/jobs?state=failed"));
    expect(failed).toHaveAttribute("aria-pressed", "true");
  });
});
