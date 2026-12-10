// The difference of two texts by words, for the proposal detail.
import { describe, expect, it } from "vitest";
import { wordDiff } from "@/lib/diff";

const text = (parts: ReturnType<typeof wordDiff>, kind: string) =>
  parts.filter((p) => p.kind === kind).map((p) => p.text).join("");

describe("wordDiff", () => {
  it("marks a changed word as removed and added and keeps the rest", () => {
    const parts = wordDiff("Unpaid orders are cancelled after 30 seconds.", "Unpaid orders are cancelled after 60 seconds.");
    expect(parts).toEqual([
      { kind: "same", text: "Unpaid orders are cancelled after " },
      { kind: "removed", text: "30" },
      { kind: "added", text: "60" },
      { kind: "same", text: " seconds." },
    ]);
  });

  it("rebuilds both texts exactly, including whitespace and line breaks", () => {
    const before = "# Title\n\nFirst  line.\nSecond line.\n";
    const after = "# Title\n\nFirst line.\nA new line.\nSecond line.\n";
    const parts = wordDiff(before, after);
    expect(parts.filter((p) => p.kind !== "added").map((p) => p.text).join("")).toBe(before);
    expect(parts.filter((p) => p.kind !== "removed").map((p) => p.text).join("")).toBe(after);
  });

  it("handles an empty old text, as in a new section", () => {
    expect(wordDiff("", "New text.")).toEqual([{ kind: "added", text: "New text." }]);
    expect(wordDiff("Old text.", "")).toEqual([{ kind: "removed", text: "Old text." }]);
    expect(wordDiff("", "")).toEqual([]);
  });

  it("treats punctuation apart from words, so that an unchanged full stop is not marked", () => {
    const parts = wordDiff("cancelled after 30 seconds.", "cancelled after one minute.");
    expect(parts.at(-1)).toEqual({ kind: "same", text: "." });
    expect(text(parts, "removed")).toBe("30 seconds");
  });

  it("reports equal texts as unchanged", () => {
    expect(wordDiff("Same text.", "Same text.")).toEqual([{ kind: "same", text: "Same text." }]);
  });

  it("keeps a removed and an added part together when several words change", () => {
    const parts = wordDiff("You have 30 seconds to pay.", "You have one minute to pay.");
    expect(text(parts, "removed")).toBe("30 seconds");
    expect(text(parts, "added")).toBe("one minute");
  });
});
