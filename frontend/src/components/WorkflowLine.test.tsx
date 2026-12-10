// The line of the workflow.
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import type { Process } from "@/api/client";
import WorkflowLine from "@/components/WorkflowLine";
import {
  NEW_SECTION_LABEL, THIS_PROPOSAL_LABEL, documentSummary, endLabel, stepLabel, stepName, stepSummary,
} from "@/lib/labels";
import { byHandPreparing, detail, doneTrunk, failedPreparing, noEdit, step, uid, waitingForReview } from "@/test/fixtures";

function show(process: Partial<Process> = {}, props: Partial<React.ComponentProps<typeof WorkflowLine>> = {}) {
  return render(
    <MemoryRouter>
      <WorkflowLine process={{ ...detail.process, ...process }} {...props} />
    </MemoryRouter>,
  );
}

const trunk = () => screen.getByRole("list", { name: "Change" });
const documentRow = (path: RegExp) => within(screen.getByRole("list", { name: "Documents" })).getByRole("listitem", { name: path });

describe("WorkflowLine: steps 1-4", () => {
  it("shows steps 1-4 in order with their status in words", () => {
    show();
    expect(within(trunk()).getAllByRole("listitem").map((i) => i.getAttribute("aria-label")))
      .toEqual(doneTrunk.map(stepName));
  });

  it("says below the current step what happens now, with the attempt", () => {
    const current = step(4, "resolve", "waiting", { waiting_for: "job_running", attempt: 2, max_attempts: 3 });
    show({ trunk: [...doneTrunk.slice(0, 3), current], branches: [] });
    expect(within(trunk()).getByRole("listitem", { name: stepName(current) })).toHaveTextContent(stepSummary(current));
  });

  it("tells a failure from what is left to a person", () => {
    const resolve = step(4, "resolve", "by_hand", { reason: "Retries are new." });
    show({ trunk: [...doneTrunk.slice(0, 3), resolve], branches: [], end: "documentation_gap", end_reason: "Retries are new." });
    const item = within(trunk()).getByRole("listitem", { name: stepName(resolve) });
    expect(item).toHaveTextContent(stepSummary(resolve));
    expect(stepSummary(resolve)).not.toBe(stepSummary({ ...resolve, status: "failed" }));
    expect(screen.getByText(endLabel("documentation_gap"))).toBeInTheDocument();
  });

  it("opens the tab of a step when the step is chosen", async () => {
    const onStep = vi.fn();
    show({}, { onStep });
    await userEvent.click(within(trunk()).getByRole("button", { name: new RegExp(stepLabel("resolve")) }));
    expect(onStep).toHaveBeenCalledWith("resolve");
  });
});

describe("WorkflowLine: one row per document", () => {
  it("shows steps 5-10 of every document and ends with its proposal and state", () => {
    show({ branches: [waitingForReview, failedPreparing, noEdit] });
    const payments = documentRow(/guide\/payments\.md/);
    expect(within(payments).getByRole("link", { name: "ARI-P50" })).toHaveAttribute("href", "/proposals/ARI-P50");
    expect(payments).toHaveTextContent(documentSummary(waitingForReview));
    expect(within(within(payments).getByRole("list")).getAllByRole("listitem").map((i) => i.getAttribute("aria-label")))
      .toEqual(waitingForReview.steps.map(stepName));
    expect(documentRow(/guide\/limits\.md/)).toHaveTextContent(documentSummary(failedPreparing));
    expect(documentRow(/guide\/limits\.md/)).toHaveTextContent(NEW_SECTION_LABEL);
    expect(documentRow(/guide\/currency\.md/)).toHaveTextContent(documentSummary(noEdit));
  });

  it("marks a document left to a person apart from a failed one", () => {
    show({ branches: [byHandPreparing] });
    expect(documentRow(/guide\/keys\.md/)).toHaveTextContent(documentSummary(byHandPreparing));
    expect(documentSummary(byHandPreparing)).toContain("looks like a secret");
    const failed = { ...byHandPreparing, steps: byHandPreparing.steps.map((s) => (s.status === "by_hand" ? { ...s, status: "failed" as const } : s)) };
    expect(documentSummary(byHandPreparing)).not.toBe(documentSummary(failed));
  });

  it("highlights the row of the proposal shown and mutes the others", () => {
    show({ branches: [waitingForReview, failedPreparing] }, { highlight: uid(50) });
    expect(documentRow(/guide\/payments\.md/)).toHaveAttribute("aria-current", "true");
    expect(documentRow(/guide\/limits\.md/)).not.toHaveAttribute("aria-current");
    expect(documentRow(/guide\/payments\.md/)).toHaveTextContent(THIS_PROPOSAL_LABEL);
  });
});
