// Readable English labels for the values of the API. The wording is free; the tests check
// that every value gets its own readable label and that the summaries carry the right data.
import { describe, expect, it } from "vitest";
import {
  changeOutcomeLabel, documentSummary, endLabel, hintOutcomeLabel, linkLabel, stepLabel, stepSummary, waitingText,
} from "@/lib/labels";
import { branch, detail, failedPreparing, noEdit, step, uid, waitingForReview, withCode } from "@/test/fixtures";

function readableAndDistinct(codes: string[], label: (code: string) => string) {
  const labels = codes.map(label);
  for (const [i, text] of labels.entries()) {
    expect(text).not.toBe("");
    expect(text).not.toBe(codes[i]);
    expect(text).not.toContain("_");
  }
  expect(new Set(labels).size).toBe(codes.length);
}

describe("labels", () => {
  it("names every step of section 5.2 readably and differently", () => {
    readableAndDistinct(["receive", "extract", "mask", "resolve", "load", "generate", "check", "route", "review", "apply"],
      stepLabel);
  });

  it("says what a waiting step waits for, with the team it waits for", () => {
    const w = (waiting_for: string, team: string | null = null) =>
      waitingText(step(9, "review", "waiting", { waiting_for, team }));
    readableAndDistinct(["job_queued", "job_running", "job_retry", "review", "answer", "new_version", "deployment", "write"],
      (code) => w(code));
    expect(w("review", "team-a")).toContain("team-a");
    expect(w("answer", "team-a")).toContain("team-a");
  });

  it("labels the outcomes of a change, with one for a change still in progress", () => {
    const outcomes = ["no_key_change", "no_documentation_change_needed", "documentation_gap", "documents_processed",
                      "unprocessed"];
    readableAndDistinct(outcomes, changeOutcomeLabel);
    expect(outcomes.map(changeOutcomeLabel)).not.toContain(changeOutcomeLabel(null));
  });

  it("labels the ends of a branch", () => {
    readableAndDistinct(["no_edit_needed", "accepted", "rejected", "outdated", "superseded", "not_needed"], endLabel);
  });

  it("tells a declared link, a search result, and a document named by a reviewer apart", () => {
    const labels = [linkLabel(["catalog", "search"]), linkLabel(["search"]), linkLabel(["reviewer", "search"]), linkLabel(["reviewer"])];
    expect(new Set(labels).size).toBe(3);
    expect(labels[2]).toBe(labels[3]);
  });

  it("tells a section added from a hint apart from the other links", () => {
    const others = [linkLabel(["catalog", "search"]), linkLabel(["search"]), linkLabel(["reviewer"])];
    expect(others).not.toContain(linkLabel(["hint"]));
  });

  it("labels what happened to a hint", () => {
    readableAndDistinct(["added", "in_another_proposal", "could_not_be_prepared", "only_shown"], hintOutcomeLabel);
  });

  it("shows an unknown value as it is instead of hiding it", () => {
    expect(changeOutcomeLabel("something_new")).toBe("something_new");
    expect(stepLabel("something_new")).toBe("something_new");
  });
});

describe("summaries of the timeline", () => {
  const [receive, extract, mask, resolve] = detail.process.trunk;
  const numbers = (text: string) => (text.match(/\d+/g) ?? []).map(Number);

  it("says what a finished step produced", () => {
    expect(stepSummary(receive, detail)).toContain("ARI-T3");
    expect(numbers(stepSummary(extract, detail))).toEqual([2, 1]);
    expect(numbers(stepSummary(mask, detail))).toEqual([1]);
    expect(numbers(stepSummary(resolve, detail))).toEqual([1, 2]);
  });

  it("counts the key changes, files, and masked values of the change", () => {
    const one = { ...detail, key_changes: [detail.key_changes[0]], changed_files: ["a.yaml", "b.yaml"] };
    expect(numbers(stepSummary(extract, one))).toEqual([1, 2]);
    expect(numbers(stepSummary(mask, { ...detail, key_changes: [...detail.key_changes, { ...detail.key_changes[1], key: "x" }] })))
      .toEqual([2]);
    expect(stepSummary(mask, one)).not.toBe("");
    expect(stepSummary(mask, one)).not.toBe(stepSummary(mask, detail));
  });

  it("counts the changed files without a key change as code changes", () => {
    expect(numbers(stepSummary(extract, withCode))).toEqual([2, 1, 2]);
  });

  it("names the newest trigger and how many there were", () => {
    const two = { ...detail, triggers: [detail.triggers[0], { ...detail.triggers[0], id: uid(4), code: "ARI-T4", received_at: "2026-11-10T14:05:00Z" }] };
    const summary = stepSummary(receive, two);
    expect(summary).toContain("ARI-T4");
    expect(summary).not.toContain("ARI-T3");
    expect(summary).toContain("2");
  });

  it("says what a waiting step waits for and why a step failed", () => {
    expect(stepSummary(step(4, "resolve", "waiting", { waiting_for: "job_retry", reason: "timeout" }), detail))
      .toContain("timeout");
    expect(stepSummary(step(4, "resolve", "waiting", { waiting_for: "job_running" }), detail))
      .toBe(waitingText(step(4, "resolve", "waiting", { waiting_for: "job_running" })));
    expect(stepSummary(step(5, "load", "failed", { reason: "no handler" }), detail)).toContain("no handler");
    expect(stepSummary(step(5, "load", "failed"), detail)).not.toBe("");
    expect(stepSummary(step(10, "apply", "not_yet"), detail)).toBe("");
  });

  it("names the attempt of a step that follows a job, and what is left to a person", () => {
    const attempt = stepSummary(step(4, "resolve", "waiting", { waiting_for: "job_running", attempt: 2, max_attempts: 3 }));
    expect(numbers(attempt)).toEqual([2, 3]);
    expect(stepSummary(step(5, "load", "by_hand", { reason: "looks like a secret" }))).toContain("looks like a secret");
    expect(stepSummary(step(5, "load", "by_hand"))).not.toBe(stepSummary(step(5, "load", "failed")));
  });

  it("leaves a finished step of a document without a summary unless it is the review or the write", () => {
    expect(stepSummary(step(5, "load", "done"), detail)).toBe("");
    expect(stepSummary(step(9, "review", "done"), detail)).not.toBe("");
    expect(stepSummary(step(10, "apply", "done"), detail)).not.toBe("");
  });

  it("states where a document is", () => {
    expect(documentSummary(waitingForReview)).toContain("team-a");
    expect(documentSummary(failedPreparing)).toContain("no handler");
    expect(documentSummary(noEdit)).toBe(endLabel("no_edit_needed"));
    const running = documentSummary(branch("a.md", [step(5, "load", "done"), step(6, "generate", "not_yet")]));
    expect(running).not.toBe("");
    expect([documentSummary(waitingForReview), documentSummary(failedPreparing), documentSummary(noEdit)])
      .not.toContain(running);
  });
});
