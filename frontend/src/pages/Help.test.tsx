import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import {
  CANCEL_LABEL, CHANGE_OUTCOME_VALUES, REPROCESS_LABEL, RETRY_LABEL, WRONG_TEXT_LABEL,
  cardKindLabel, changeOutcomeLabel, decisionLabel, endLabel, markingLabel, problemLabel, proposalStateLabel, reasonKindLabel,
} from "@/lib/labels";
import Help from "@/pages/Help";

// The help page: a short guide and a glossary of the terms the screens use.

function show() {
  render(<MemoryRouter><Help /></MemoryRouter>);
}

const terms = (part: HTMLElement) => within(part).queryAllByRole("term").map((t) => t.textContent);
const parts = () => screen.getAllByRole("region");
const allTerms = () => parts().flatMap(terms);

const CORE_STATES = [
  "draft", "ready_for_review", "needs_context", "applying", "apply_failed",
  "accepted", "rejected", "outdated", "superseded", "not_needed",
];

describe("Help", () => {
  it("has one main heading and several parts, each with its own heading", () => {
    show();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(parts().length).toBeGreaterThanOrEqual(3);
    for (const part of parts()) expect(within(part).getAllByRole("heading").length).toBeGreaterThan(0);
  });

  it("walks through the workflow as numbered steps", () => {
    show();
    const steps = screen.getAllByRole("list").filter((l) => l.tagName === "OL");
    expect(steps.length).toBeGreaterThan(0);
    expect(within(steps[0]).getAllByRole("listitem").length).toBeGreaterThanOrEqual(4);
  });

  it("explains every action a reviewer can take on a proposal", () => {
    show();
    for (const action of ["Accept", "Reject", WRONG_TEXT_LABEL, RETRY_LABEL, CANCEL_LABEL, REPROCESS_LABEL]) {
      expect(allTerms()).toContain(action);
    }
  });

  it("explains every state a proposal can show", () => {
    show();
    const labels = [...CORE_STATES.map((s) => proposalStateLabel(s)), proposalStateLabel("draft", "failed"),
                    decisionLabel("accept", null, true)];
    for (const label of labels) expect(allTerms()).toContain(label);
  });

  it("explains every outcome of a change and of a document", () => {
    show();
    for (const label of [...CHANGE_OUTCOME_VALUES.map(changeOutcomeLabel), endLabel("no_edit_needed")]) {
      expect(allTerms()).toContain(label);
    }
  });

  it("tells a failed item from one left to a person", () => {
    show();
    expect(allTerms()).toContain(reasonKindLabel("failed"));
    expect(allTerms()).toContain(reasonKindLabel("by_hand"));
  });

  it("explains the kinds of items, the replay, and the job", () => {
    show();
    for (const kind of ["trigger", "change", "proposal"]) expect(allTerms()).toContain(cardKindLabel(kind));
    expect(allTerms()).toEqual(expect.arrayContaining(["Replay", "Job"]));
  });

  it("names every way a section can be found", () => {
    show();
    for (const way of ["catalog", "marker", "search", "reviewer", "expansion"]) expect(allTerms()).toContain(way);
  });

  it("explains every kind of marked part and names every quality problem", () => {
    show();
    for (const kind of ["observation", "suggestion_to_verify", "added_by_check"]) expect(allTerms()).toContain(markingLabel(kind));
    const text = parts().map((p) => p.textContent).join(" ");
    for (const problem of ["correctness", "completeness", "up_to_dateness", "findability", "organization", "readability",
      "maintainability", "usefulness"]) {
      expect(text).toContain(problemLabel(problem));
    }
  });

  it("explains each term only once", () => {
    show();
    const all = allTerms();
    expect(new Set(all).size).toBe(all.length);
  });
});
