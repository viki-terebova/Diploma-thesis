// The allowed models, read-only.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { locationLabel, modelStepsLabel } from "@/lib/labels";
import ModelList from "@/pages/ModelList";
import { models } from "@/test/systemFixtures";

function show() {
  const fetch = vi.fn(async (_url: RequestInfo | URL) => new Response(JSON.stringify(models), { headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ModelList /></MemoryRouter></QueryClientProvider>);
  return fetch;
}

afterEach(() => vi.unstubAllGlobals());

describe("ModelList", () => {
  it("lists every model with its location, steps, defaults, and prices", async () => {
    const fetch = show();
    const ling = (await screen.findByText("inclusionai/ling-3.2-flash:free")).closest("tr")!;
    expect(String(fetch.mock.calls[0][0])).toBe("/api/models");
    expect(within(ling).getByText(locationLabel("external"))).toBeInTheDocument();
    expect(within(ling).getAllByText("Choose sections, Generate")).toHaveLength(2);
    expect(within(screen.getByText("demo-fake").closest("tr")!).getAllByText(modelStepsLabel(["select_sections", "generate"]))).toHaveLength(1);
    expect(within(ling).getAllByText("0")).toHaveLength(2);
    const fake = screen.getByText("demo-fake").closest("tr")!;
    expect(within(fake).getByText(locationLabel("local"))).toBeInTheDocument();
    expect(within(fake).getAllByText("—").length).toBeGreaterThanOrEqual(2);
  });
});
