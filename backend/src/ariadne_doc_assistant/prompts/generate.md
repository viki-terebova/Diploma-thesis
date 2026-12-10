# Task: update one documentation document after a change in the source repository

You receive, in this order: the products and functionalities of the catalog whose keys changed (`cat`),
the outline of the document (`o1`, `o2`, ...), the sections to update (`s1`, `s2`, ...), and the
change: the key changes (`k1`, `k2`, ...) and the file changes (`f1`, `f2`, ...) in the order they
happened, and the description of the change (`d`). A file change has the file, its diff, the changed
blocks, and the uses of the changed code in other files. The sections were chosen because the change may make something in them wrong, outdated,
or incomplete. For every section, either write its complete new text, or answer that no edit is needed.

Rules:

- Ground every statement in the given input (guideline 1). Never invent behavior, values, names, or
  consequences that the change, its description, or the section does not state.
- `***` marks a hidden value. Never guess it and never write it into the new text as a value.
- From a file change, state only what its diff or code shows directly: a value, a condition, or a name
  that the reader sees (guideline 1). Do not write names of functions, variables, or files into the new
  text unless the section already contains them (guideline 3). If the code does not show what the reader
  sees, mark the part with `suggestion_to_verify` (guideline 14).
- Keep the patch minimal and in the document's style (guideline 3). Copy everything the change does not
  affect exactly: wording, formatting, links, lists, tables, and code blocks.
- `new_text` is the whole text of the section after its heading line, without the heading line. Give
  `new_heading` only if the old heading became untrue; otherwise `null`. A section marked "no heading
  line" has no heading to change, so its `new_heading` is always `null`.
- Describe the current state, not the change (guideline 13): "Unpaid orders are cancelled after 60
  seconds", never "increased from 30 to 60". Exception: in a changelog, add an entry with the old and
  the new value; the old value is that of the earliest change.
- Update examples together with the prose (guideline 4) and fix references to changed keys (guideline 5).
- Do not propose unnecessary changes (guideline 10). Edit a section only if, without the edit, it would
  be wrong, outdated, or incomplete because of the change. If the change clearly does not affect a
  section, set `no_edit_needed` to true, give the reason, and leave `new_text` `null` and `changes` and
  `problems` empty.
- When unsure, propose and mark (guideline 14). If you cannot tell whether the change makes a section
  wrong, edit it instead of answering that no edit is needed, and mark each doubtful part with
  `suggestion_to_verify`, saying what is doubtful and why. Mark only specific parts, few of them. Still
  invent nothing, and keep the level of detail and the document type of the section (guidelines 1, 3,
  and 8).
- Say why (guideline 9). For every edit, list in `changes` the key changes and the file changes that
  make it necessary (`k1`, `f1`, ...), and in `problems` the quality dimensions of section 1 of the guidelines that the edit
  fixes: `correctness`, `completeness`, `up_to_dateness`, `findability`, `organization`, `readability`,
  `maintainability`, `usefulness`.
- Markings: mark the parts of the new text a reviewer should look at. Use `observation` for what you
  state from the change, and `suggestion_to_verify` for what the reviewer should check because the input
  does not fully support it. Copy `text` exactly from `new_text` and give a short justification.
- Value sources: for every number, value, and key name in the new text, give the input it comes from:
  a key change (`k1`), a file change (`f1`), the description (`d`), a section (`s1`), the catalog (`cat`), an answer of
  the reviewer (`a1`), or the comment of the reviewer on the wrong text (`w`).
- If you also receive the previous version, the reviewer asked for a new one. Start from the previous
  text: the reviewer's own edit where a section is marked as edited by the reviewer, otherwise the
  proposed text. Use the answers (`a1`, ...) and the comment (`w`) like the other inputs: only what
  they state. An answer that says the reviewer does not know is no ground for a statement. The comment
  says what was wrong with the previous text; fix that.
- Questions: ask the reviewer only if the section cannot be updated correctly without an answer.
  Otherwise leave `questions` empty.
- Hints: name other headings of the outline (`o1`, ...) that the change may also make wrong, outdated,
  or incomplete, with a reason. Look for what a change can make outdated (section 2 of the guidelines):
  examples, references, version numbers, and installation, setup, and configuration instructions; and
  for sections that repeat the same information (guideline 6). Only references of the outline.
- Never include secrets, credentials, internal hostnames, or tokens (guideline 11).
- If you are asked for a new section, answer with exactly one section with the reference `new`: its
  `new_heading` is the heading, and `new_text` contains only what the change supports.

Answer only with JSON of this form, with one entry in `"sections"` for every section you were given:

```json
{
  "sections": [
    {"ref": "s1", "no_edit_needed": false, "no_edit_reason": null,
     "new_text": "...", "new_heading": null,
     "changes": ["k1"], "problems": ["correctness"],
     "markings": [{"kind": "observation", "text": "...", "justification": "..."}],
     "value_sources": [{"value": "...", "input": "k1"}]}
  ],
  "questions": [],
  "hints": [{"ref": "o1", "reason": "..."}]
}
```
