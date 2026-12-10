// The difference of two texts by words: the longest common subsequence of words and whitespace.
export type DiffPart = { kind: "same" | "removed" | "added"; text: string };

const tokens = (text: string) => text.match(/\s+|[\p{L}\p{N}_]+|[^\s\p{L}\p{N}_]/gu) ?? [];

function operations(a: string[], b: string[]): DiffPart[] {
  const rows = a.length + 1;
  const cols = b.length + 1;
  const lcs = new Uint32Array(rows * cols);
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      lcs[i * cols + j] = a[i] === b[j] ? lcs[(i + 1) * cols + j + 1] + 1
        : Math.max(lcs[(i + 1) * cols + j], lcs[i * cols + j + 1]);
    }
  }
  const parts: DiffPart[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      parts.push({ kind: "same", text: a[i] });
      i++;
      j++;
    } else if (lcs[(i + 1) * cols + j] >= lcs[i * cols + j + 1]) {
      parts.push({ kind: "removed", text: a[i++] });
    } else {
      parts.push({ kind: "added", text: b[j++] });
    }
  }
  while (i < a.length) parts.push({ kind: "removed", text: a[i++] });
  while (j < b.length) parts.push({ kind: "added", text: b[j++] });
  return parts;
}

export function wordDiff(before: string, after: string): DiffPart[] {
  const parts = operations(tokens(before), tokens(after));
  // whitespace kept between two changes belongs to the change, so that "30 seconds" stays one removed part
  for (let k = 1; k < parts.length - 1; k++) {
    if (parts[k].kind === "same" && !parts[k].text.trim()
        && parts[k - 1].kind !== "same" && parts[k + 1].kind !== "same") {
      parts.splice(k, 1, { kind: "removed", text: parts[k].text }, { kind: "added", text: parts[k].text });
      k++;
    }
  }
  const result: DiffPart[] = [];
  let removed = "";
  let added = "";
  const flush = () => {
    if (removed) result.push({ kind: "removed", text: removed });
    if (added) result.push({ kind: "added", text: added });
    removed = "";
    added = "";
  };
  for (const part of parts) {
    if (part.kind === "removed") removed += part.text;
    else if (part.kind === "added") added += part.text;
    else {
      flush();
      const last = result[result.length - 1];
      if (last?.kind === "same") last.text += part.text;
      else result.push({ ...part });
    }
  }
  flush();
  return result;
}
