// The list of the change history.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { changeOutcomeLabel } from "@/lib/labels";
import ChangeList from "@/pages/ChangeList";
import { summaries } from "@/test/fixtures";

const COUNTS = { in_progress: 1, no_key_change: 0, no_documentation_change_needed: 3, documentation_gap: 0,
                 documents_processed: 1, unprocessed: 2 };
const REPOSITORIES = ["payment-config", "shipping-config"];

function serve(body: unknown = summaries) {
  const fetch = vi.fn(async (url: RequestInfo | URL) => {
    const path = String(url);
    const reply = path.startsWith("/api/changes/counts") ? COUNTS : path.startsWith("/api/repositories") ? REPOSITORIES : body;
    return new Response(JSON.stringify(reply), { headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter><ChangeList /></MemoryRouter></QueryClientProvider>);
}

const listCalls = (fetch: ReturnType<typeof serve>) =>
  fetch.mock.calls.map(([url]) => String(url)).filter((url) => url.startsWith("/api/changes") && !url.includes("counts"));

afterEach(() => vi.unstubAllGlobals());

describe("ChangeList", () => {
  it("lists the changes, newest first, with the commit message, versions, counts, and outcome", async () => {
    serve();
    show();
    const first = (await screen.findByRole("link", { name: "ARI-C12" })).closest("tr")!;
    expect(within(first).getByText("payment-config")).toBeInTheDocument();
    expect(within(first).getByText("Give customers more time to pay")).toBeInTheDocument();
    expect(first).toHaveTextContent(/aaaaaaa\D+bbbbbbb/);
    expect(within(first).getByText(changeOutcomeLabel("documents_processed"))).toBeInTheDocument();
    expect(within(first).getByRole("cell", { name: "4" })).toBeInTheDocument();
    expect(within(screen.getByRole("link", { name: "ARI-C11" }).closest("tr")!).getByText("In progress")).toBeInTheDocument();
  });

  it("shows one mark per document with its status", async () => {
    serve();
    show();
    const first = (await screen.findByRole("link", { name: "ARI-C12" })).closest("tr")!;
    const marks = within(first).getByRole("list", { name: "Documents" });
    expect(within(marks).getAllByRole("listitem").map((i) => i.getAttribute("aria-label"))).toEqual([
      "guide/payments.md: waiting", "guide/keys.md: by hand",
    ]);
  });

  it("shows a short time: no seconds, and the year only when it is not this year", async () => {
    const year = new Date().getFullYear();
    serve([
      { ...summaries[0], created_at: `${year}-03-01T10:02:37Z` },
      { ...summaries[1], created_at: `${year - 2}-03-01T10:02:37Z` },
    ]);
    show();
    const timeOf = (row: HTMLElement) => within(row).getAllByRole("cell").at(-1)!;
    const recent = timeOf((await screen.findByRole("link", { name: "ARI-C12" })).closest("tr")!);
    const older = timeOf(screen.getByRole("link", { name: "ARI-C11" }).closest("tr")!);
    expect(recent).not.toHaveTextContent(/\d:\d\d:\d\d/);
    expect(recent).not.toHaveTextContent(String(year));
    expect(older).not.toHaveTextContent(/\d:\d\d:\d\d/);
    expect(older).toHaveTextContent(String(year - 2));
  });

  it("links every change to its detail", async () => {
    serve();
    show();
    expect(await screen.findByRole("link", { name: "ARI-C12" })).toHaveAttribute("href", "/changes/ARI-C12");
  });

  it("filters by outcome with buttons that show the number of changes", async () => {
    const fetch = serve();
    show();
    await screen.findByRole("link", { name: "ARI-C12" });
    expect(listCalls(fetch)[0]).toBe("/api/changes");
    const unprocessed = screen.getByRole("button", { name: /^Unprocessed/ });
    expect(unprocessed).toHaveTextContent("2");
    expect(screen.getByRole("button", { name: /^In progress/ })).toHaveTextContent("1");
    await userEvent.click(unprocessed);
    await vi.waitFor(() => expect(listCalls(fetch).at(-1)).toBe("/api/changes?outcome=unprocessed"));
    expect(unprocessed).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(screen.getByRole("button", { name: /^In progress/ }));
    await vi.waitFor(() => expect(listCalls(fetch).at(-1)).toBe("/api/changes?outcome=in_progress"));
  });

  it("filters by repository chosen from the configured sources", async () => {
    const fetch = serve();
    show();
    await screen.findByRole("link", { name: "ARI-C12" });
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Repository" }), "shipping-config");
    await vi.waitFor(() => expect(listCalls(fetch).at(-1)).toBe("/api/changes?repository=shipping-config"));
    const counts = fetch.mock.calls.map(([url]) => String(url)).filter((url) => url.startsWith("/api/changes/counts"));
    expect(counts.at(-1)).toBe("/api/changes/counts?repository=shipping-config");
  });

  it("shows the error of the API", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ error: "invalid_request", message: "unknown outcome 'x'" }), { status: 400 })));
    show();
    expect((await screen.findAllByRole("alert"))[0]).toHaveTextContent("unknown outcome 'x'");
  });
});
