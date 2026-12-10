// The detail of a change: the header with the retry of step 4, the line of the workflow, and four tabs.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ChangeDetail as Detail } from "@/api/client";
import { NO_STEP, affectedLabel, changeOutcomeLabel } from "@/lib/labels";
import ChangeDetail, { refetchInterval } from "@/pages/ChangeDetail";
import { UUID, codeChange, detail, doneTrunk, step, uid, withCode } from "@/test/fixtures";

function show(body: unknown = detail) {
  const fetch = vi.fn(async (_url: RequestInfo | URL) => new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/changes/ARI-C12"]}>
        <Routes><Route path="/changes/:id" element={<ChangeDetail />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return fetch;
}

const loaded = () => screen.findByRole("heading", { name: "ARI-C12" });
const panel = () => screen.getByRole("tabpanel");
const openTab = (name: string) => userEvent.click(screen.getByRole("tab", { name }));
const withProcess = (process: Partial<Detail["process"]>): Detail => ({ ...detail, process: { ...detail.process, ...process } });

afterEach(() => vi.unstubAllGlobals());

describe("ChangeDetail: the header and the line", () => {
  it("names the change by its code and never shows a UUID", async () => {
    show();
    await loaded();
    expect(document.body.textContent).not.toMatch(UUID);
  });

  it("shows the summary and the line of the workflow at first sight", async () => {
    const fetch = show();
    await loaded();
    expect(String(fetch.mock.calls[0][0])).toBe("/api/changes/ARI-C12");
    expect(screen.getByText("payment-config")).toBeInTheDocument();
    expect(screen.getByText("Give customers more time to pay")).toBeInTheDocument();
    expect(screen.getByText(changeOutcomeLabel("documents_processed"))).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Change" })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Documents" })).toBeInTheDocument();
  });

  it("shows the outcome with its reason and that it is updating while the worker is busy", async () => {
    show({ ...withProcess({ active: true }), outcome: "unprocessed", outcome_reason: "The catalog is invalid." });
    await loaded();
    expect(screen.getByText(changeOutcomeLabel("unprocessed"))).toBeInTheDocument();
    expect(screen.getAllByText("The catalog is invalid.").length).toBeGreaterThan(0);
    expect(screen.getByRole("status")).toBeInTheDocument();
  });

  it("does not say it is updating when nothing runs", async () => {
    show();
    await loaded();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("links the versions, the comparison, and the data of the screen to their source", async () => {
    show();
    await loaded();
    expect(screen.getByRole("link", { name: "aaaaaaa" })).toHaveAttribute("href", detail.before_link);
    expect(screen.getByRole("link", { name: "bbbbbbb" })).toHaveAttribute("href", detail.commit_link);
    expect(screen.getByRole("link", { name: /Compare/ })).toHaveAttribute("href", detail.compare_link);
    expect(screen.getByRole("link", { name: /API data/ })).toHaveAttribute("href", "/api/changes/ARI-C12");
    for (const name of ["aaaaaaa", "bbbbbbb", /Compare/]) {
      expect(screen.getByRole("link", { name })).toHaveAttribute("target", "_blank");
      expect(screen.getByRole("link", { name })).toHaveAttribute("rel", expect.stringContaining("noreferrer"));
    }
  });

  it("shows the versions as text when the source has no link pattern", async () => {
    show({ ...detail, commit_link: null, before_link: null, compare_link: null });
    await loaded();
    expect(screen.getByText(/aaaaaaa/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "aaaaaaa" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Compare/ })).not.toBeInTheDocument();
  });

  it("reloads while the worker has something to do, not while people do", () => {
    expect(refetchInterval(withProcess({ active: true }))).toBeGreaterThan(0);
    expect(refetchInterval(detail)).toBe(false);
    expect(refetchInterval(undefined)).toBe(false);
  });

  it("shows that a change does not exist", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ error: "not_found", message: "change 12 does not exist" }), { status: 404 })));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/changes/ARI-C12"]}>
          <Routes><Route path="/changes/:id" element={<ChangeDetail />} /></Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("change 12 does not exist");
  });
});

describe("ChangeDetail: the tabs", () => {
  it("has four tabs and opens Changes when step 4 is not running", async () => {
    show();
    await loaded();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Changes", "Sections", "Jobs", "Trigger"]);
    expect(screen.getByRole("tab", { name: "Changes" })).toHaveAttribute("aria-selected", "true");
    const row = within(panel()).getByText("payment.timeout_seconds").closest("tr")!;
    expect(within(row).getByText("30")).toBeInTheDocument();
    expect(within(row).getByText("60")).toBeInTheDocument();
    expect(within(row).getByText("Seconds before an unpaid order is cancelled.")).toBeInTheDocument();
    expect(within(panel()).getByRole("list", { name: "Masked keys" })).toHaveTextContent("database.password");
  });

  it("shows the diff of every changed file with the added and removed lines marked", async () => {
    show();
    await loaded();
    expect(within(panel()).getByText("+ timeout_seconds: 60").closest("ins")).not.toBeNull();
    expect(within(panel()).getByText("- timeout_seconds: 30").closest("del")).not.toBeNull();
    const kept = within(panel()).getByText("payment:");
    expect(kept.closest("ins") ?? kept.closest("del")).toBeNull();
  });

  it("shows the code around a changed name and where the name is used", async () => {
    show(withCode);
    await loaded();
    expect(within(panel()).getByText("pay_window")).toBeInTheDocument();
    expect(within(panel()).getByText("def pay_window(): return 30")).toBeInTheDocument();
    expect(within(panel()).getByText("def pay_window(): return 60")).toBeInTheDocument();
    expect(within(panel()).getByText(/src\/checkout\.py:12/)).toBeInTheDocument();
    expect(within(panel()).getByText("deadline = pay_window()")).toBeInTheDocument();
  });

  it("does not repeat the lines of the diff as code around the change", async () => {
    const window = { name: "lines 1-6", before: "MAX_ATTEMPTS = 3", after: "MAX_ATTEMPTS = 4" };
    show({ ...withCode, file_changes: [{ ...codeChange, blocks: [...codeChange.blocks, window] }] });
    await loaded();
    expect(within(panel()).getByText("pay_window")).toBeInTheDocument();
    expect(within(panel()).queryByText("lines 1-6")).toBeNull();
    expect(within(panel()).queryByText("MAX_ATTEMPTS = 4")).toBeNull();
  });

  it("opens Sections while step 4 runs", async () => {
    show(withProcess({ trunk: [...doneTrunk.slice(0, 3), step(4, "resolve", "waiting", { waiting_for: "job_running" })],
                       branches: [] }));
    await loaded();
    expect(screen.getByRole("tab", { name: "Sections" })).toHaveAttribute("aria-selected", "true");
  });

  it("opens the tab of a step chosen in the line", async () => {
    show();
    await loaded();
    await userEvent.click(within(screen.getByRole("list", { name: "Change" })).getByRole("button", { name: /Choose sections/ }));
    expect(screen.getByRole("tab", { name: "Sections" })).toHaveAttribute("aria-selected", "true");
    await userEvent.click(within(screen.getByRole("list", { name: "Change" })).getByRole("button", { name: /Receive/ }));
    expect(screen.getByRole("tab", { name: "Trigger" })).toHaveAttribute("aria-selected", "true");
  });

  it("shows the candidates with the decision of the model and its reason in Sections", async () => {
    show();
    await loaded();
    await openTab("Sections");
    const affected = within(panel()).getByText("Payment time limit").closest("tr")!;
    expect(within(affected).getByText(affectedLabel(true))).toBeInTheDocument();
    expect(within(affected).getByText("States the old limit of 30 seconds.")).toBeInTheDocument();
    expect(within(within(panel()).getByText("Currency").closest("tr")!).getByText(affectedLabel(false))).toBeInTheDocument();
  });

  it("lists every job with its step in Jobs and keeps the model requests collapsed", async () => {
    show();
    await loaded();
    await openTab("Jobs");
    const resolve = within(panel()).getByText("resolve_change").closest("tr")!;
    expect(within(resolve).getAllByRole("cell").some((c) => /^2\D+3$/.test(c.textContent ?? ""))).toBe(true);
    expect(within(resolve).getByText("model unavailable")).toBeInTheDocument();
    expect(within(resolve).getByText("4")).toBeInTheDocument();
    expect(within(panel()).getByText("process_trigger")).toBeInTheDocument();
    const request = within(panel()).getByText(/Request 1/).closest("details")!;
    expect(request).not.toHaveAttribute("open");
    expect(request).toHaveTextContent("# Candidate sections");
  });

  it("names the jobs and the job of a model request by their codes, never by a UUID", async () => {
    show();
    await loaded();
    await openTab("Jobs");
    expect(within(within(panel()).getByText("resolve_change").closest("tr")!).getByText("ARI-J100")).toBeInTheDocument();
    expect(within(panel()).getByText(/Request 1/).closest("summary")).toHaveTextContent("job ARI-J100");
    expect(panel().textContent).not.toMatch(UUID);
  });

  it("lists the jobs of no step apart in Jobs", async () => {
    show({ ...withProcess({ other_job_ids: [uid(102)] }),
           jobs: [...detail.jobs, { ...detail.jobs[0], id: uid(102), code: "ARI-J102", type: "process_again" }] });
    await loaded();
    await openTab("Jobs");
    expect(within(within(panel()).getByText("process_again").closest("tr")!).getByText(NO_STEP)).toBeInTheDocument();
  });

  it("shows the triggers and commits in Trigger", async () => {
    show();
    await loaded();
    await openTab("Trigger");
    const row = within(panel()).getByText("ARI-T3").closest("tr")!;
    expect(within(row).getByRole("link", { name: "bbbbbbb" })).toHaveAttribute("href", detail.triggers[0].commit_link);
    expect(within(row).getByText("processed")).toBeInTheDocument();
  });

  it("keeps the chosen tab when the detail is reloaded", async () => {
    const fetch = show(withProcess({ active: true }));
    await loaded();
    await openTab("Jobs");
    await vi.waitFor(() => expect(fetch.mock.calls.length).toBeGreaterThan(1), { timeout: 8000 });
    expect(screen.getByRole("tab", { name: "Jobs" })).toHaveAttribute("aria-selected", "true");
  }, 10000);
});

describe("ChangeDetail: retrying step 4", () => {
  const failedTrunk = [...doneTrunk.slice(0, 3), step(4, "resolve", "failed", { reason: "the model did not answer" })];
  const failed: Detail = { ...withProcess({ trunk: failedTrunk, branches: [] }), outcome: "unprocessed",
                           outcome_reason: "the model did not answer", reason_kind: "failed", retryable: true };
  type Call = { method: string; url: string };

  function serve(body: Detail, reply: { status: number; body: unknown } = { status: 202, body: { job_id: uid(9), job_code: "ARI-J9" } }) {
    const calls: Call[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      calls.push({ method, url: String(url) });
      const answer = method === "POST" ? reply : { status: 200, body };
      return new Response(JSON.stringify(answer.body), { status: answer.status, headers: { "Content-Type": "application/json" } });
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/changes/ARI-C12"]}>
          <Routes><Route path="/changes/:id" element={<ChangeDetail />} /></Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    return calls;
  }

  it("retries an unprocessed change whose step 4 failed and reloads it", async () => {
    const calls = serve(failed);
    await loaded();
    const before = calls.filter((c) => c.method === "GET").length;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await vi.waitFor(() => expect(calls.filter((c) => c.method === "POST")).toEqual([{ method: "POST", url: "/api/changes/ARI-C12/retry" }]));
    await vi.waitFor(() => expect(calls.filter((c) => c.method === "GET").length).toBeGreaterThan(before));
  });

  const withStep4 = (resolve: ReturnType<typeof step>, extra: Partial<Detail> = {}): Detail =>
    ({ ...failed, ...extra, process: { ...failed.process, trunk: [...doneTrunk.slice(0, 3), resolve] } });

  it.each([
    ["left to a person", withStep4(step(4, "resolve", "by_hand"), { reason_kind: "by_hand" })],
    ["running again", withStep4(step(4, "resolve", "waiting", { waiting_for: "job_queued" }), { retryable: false })],
    ["whose job was cancelled before it had an outcome", withStep4(step(4, "resolve", "failed", { reason: "the job was cancelled" }),
                                                                   { outcome: null, outcome_reason: null, reason_kind: null,
                                                                     retryable: false })],
    ["without key changes, such as an unreadable file", { ...failed, retryable: false }],
    ["processed", detail],
  ])("offers no Retry for a change %s", async (_, body) => {
    serve(body);
    await loaded();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("shows why a retry was refused", async () => {
    serve(failed, { status: 409, body: { error: "job_active", message: "change ARI-C12 already has job ARI-J3, which waits or runs" } });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already has job ARI-J3");
  });
});

describe("ChangeDetail: links to the source of truth in the tabs", () => {
  it("links every changed file and the file of every key change", async () => {
    show();
    await loaded();
    const url = detail.changed_file_links["config/payment.yaml"];
    expect(new Set(within(panel()).getAllByRole("link", { name: "config/payment.yaml" }).map((a) => a.getAttribute("href"))))
      .toEqual(new Set([url]));
    const secret = within(panel()).getAllByText("database.password")[0].closest("tr")!;
    expect(within(secret).queryByRole("link")).toBeNull();
  });

  it("links the diff of a file to the file at the new version", async () => {
    show(withCode);
    await loaded();
    const links = within(panel()).getAllByRole("link", { name: "src/pay.py" }).map((a) => a.getAttribute("href"));
    expect(links).toContain(codeChange.file_link);
  });

  it("names a changed file with a diff only once, at its diff", async () => {
    show(withCode);
    await loaded();
    expect(within(panel()).getAllByRole("link", { name: "src/pay.py" })).toHaveLength(1);
  });

  it("still lists the changed files of a change without stored diffs", async () => {
    show({ ...withCode, file_changes: [] });
    await loaded();
    expect(within(panel()).getByRole("link", { name: "src/pay.py" })).toHaveAttribute("href", withCode.changed_file_links["src/pay.py"]);
  });

  it("links the document of a candidate at the indexed version and the catalog that linked it", async () => {
    show();
    await loaded();
    await openTab("Sections");
    const affected = within(panel()).getByText("Payment time limit").closest("tr")!;
    expect(within(affected).getByRole("link", { name: "customer-docs:guide/payments.md" }))
      .toHaveAttribute("href", detail.candidates[0].document_link);
    expect(within(affected).getByRole("link", { name: "catalog" })).toHaveAttribute("href", detail.candidates[0].catalog_link);
    expect(within(within(panel()).getByText("Currency").closest("tr")!).queryByRole("link")).toBeNull();
  });
});
