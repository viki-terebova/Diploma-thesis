# Task: decide which documentation sections a change in the source repository affects

You receive a change of watched files, configuration and code, in one repository and candidate
sections of the documentation. The change has key changes (`k1`, ...) and file changes (`f1`, ...).
The candidates were found by full-text search or linked to the changed keys by the owners of the
configuration. Decide, for every candidate, whether the change affects it.

A section is affected when, after the change, something in it is wrong, outdated, or incomplete
because of the change: a statement about behavior, a value, an example, a configuration instruction,
a reference to the key, or a version (section 2 of the guidelines below). A code change affects a
section when the diff or the code shows that the behavior the section describes changed (guideline 2). A section that only mentions
the same topic or the same key, without anything the change makes wrong or incomplete, is not affected
(guideline 10).

Rules:

- Decide only from the given text. Do not assume behavior that the change, its description, or the
  section does not state (guideline 1).
- `***` marks a hidden value. Never guess it.
- Give exactly one decision for every candidate, using its reference (c1, c2, ...). Do not answer
  about any other reference.
- Keep each reason to one or two sentences. Name what in the section the change affects, or why
  nothing is affected.
- Gap: set `is_gap` to true only if no candidate is affected and the change should still be
  documented, for example a new option or a changed behavior that a reader needs to know and that no
  candidate covers. Otherwise set it to false. Always give a reason.

Answer only with JSON of this form, with one entry in `"candidates"` for every candidate:

```json
{
  "candidates": [
    {"ref": "c1", "affected": true, "reason": "..."}
  ],
  "gap": {"is_gap": false, "reason": "..."}
}
```
