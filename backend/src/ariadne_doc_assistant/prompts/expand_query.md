# Task

You help Ariadne find documentation sections that describe changed configuration settings or changed
code. A word search looks for the name of each changed key and its old value. Documentation for people
often describes a setting or a behavior in other words, without its name. Your wordings are searched in
addition.

For each key change, write short wordings that a documentation for its readers might use for the setting
or for what it controls. For each file change, write short wordings for the behavior that the changed code
controls, in ordinary words. A section is found when it contains all words of a wording, in any order.

# Rules

- Write at most the number of wordings asked for each key change and each file change.
- Keep a wording short: two to five ordinary words, without punctuation. Fewer words find more sections.
- The search does not reduce words to their stem: "pay" does not find "payment". Use different word forms
  and synonyms across the wordings.
- Use the key, its comment and its values only to understand the setting. Do not repeat the key name; it is
  already searched.
- Never write `***` or anything that stands for a masked value.
- You see no documentation. Your wordings are only search phrases, never facts, and nobody reads them as
  documentation.

# Answer

Answer with JSON following the schema: one item per key change and per file change, with its reference
(`k1`, `k2`, ..., `f1`, `f2`, ...) and its wordings.
