# Documentation Best Practices for Ariadne

These rules apply to every documentation update that Ariadne proposes, and to
the human review of those proposals. Ariadne's prompts include this file when a
model prepares a proposal. People and coding agents writing Ariadne's own
documentation follow the same rules.

Every rule names its source. Add a rule only if it can be traced to a source in
the thesis bibliography or to a requirement stated in the thesis.

## Sources

- **[A]** Aghajani et al., *Software Documentation Issues Unveiled*, ICSE 2019.
- **[M]** Mohamed et al., *A Review on Detecting and Managing Documentation Drift in Software Development*, MIUCC 2025.
- **[G]** Guelman et al., *On the Quality of AI-Generated Source Code Comments: A Comprehensive Evaluation*, AI-SQE '26 (ICSE 2026 workshop), ACM, 2026, pp. 38–46, DOI 10.1145/3786175.3788344.
- **[D]** Diátaxis documentation framework, https://diataxis.fr/. It is not yet in the thesis bibliography; add it before citing it in the thesis.
- **[V]** Vasconcelos et al., *Generation Probabilities Are Not Enough: Uncertainty Highlighting in AI Code Completions*, ACM Transactions on Computer-Human Interaction, DOI 10.1145/3702320. It is not yet in the thesis bibliography; add it before citing it in the thesis.
- **[R]** Gao et al., *Does My README File Need To Be Updated? Exploring LLM-Based README Maintenance*, arXiv preprint 2603.00489, 2026. It is not yet in the thesis bibliography; add it before citing it in the thesis, as a preprint unless an official version appears.
- **[T]** Requirements stated in the thesis text (chapters 1 and 4).

## 1. Quality dimensions

A proposal is judged by whether it improves the target document on these
dimensions without making any of them worse [A]:

| Dimension | Question for the proposal |
|---|---|
| Correctness | Does every statement match the system's current behavior? |
| Completeness | Does the document now cover what the change introduced? Incompleteness was the most frequent content problem in [A]. |
| Up-to-dateness | Is everything the change made obsolete updated or removed? |
| Findability | Can a reader find the new information where they would look for it? Half of the usability problems in [A] were about findability. |
| Organization | Is the information placed in the right section and structure? |
| Readability | Is the text clear, neither too technical nor too abstract, and free of noise and errors? |
| Maintainability | Does the proposal avoid duplicating information that already exists elsewhere? |
| Usefulness | Does the content help a reader reach a real goal, e.g. through realistic examples? |

## 2. What a change can make outdated

Documentation becomes outdated mainly after a change in behavior, a new
feature, a removed feature, or a refactoring [A]. Outdated content is not
limited to prose. For each change, check these parts of the target document [A]:

- code examples and usage snippets,
- references and links, including references to code elements that were renamed or removed [M],
- version numbers and compatibility statements,
- installation, setup, and configuration instructions,
- license information,
- related code comments.

## 3. Rules for writing a proposal

1. **Ground every statement in evidence.** State only what the change artifacts
   (diff, configuration, metadata) or the existing document support. Never invent
   behavior, defaults, or reasons. LLM output can be generic, incomplete, or
   factually wrong [M], and models misread behavior even on small code units [G].
2. **Check meaning, not only names.** A renamed identifier is the easy case.
   Also check whether the documented behavior still holds [M].
3. **Keep the patch minimal and in the document's style.** Change only what the
   change requires. Keep the document's structure, template, terminology, and
   tone [A]. Keep the section's level of detail: do not add details below it,
   such as a minor internal library in a high-level overview [R].
4. **Update examples together with prose.** Examples can contain errors just
   like production code. An example that no longer works is a defect [A].
5. **Fix references.** Remove or update references to code elements, links,
   and versions that the change made invalid [M].
6. **Link instead of duplicating.** If the information is maintained in another
   document, reference it rather than copying it [A].
7. **Place content where readers expect it.** Use the existing section that
   matches the topic, clear headings, and internal links [A].
8. **Keep the document type.** Do not turn a reference page into a tutorial, or
   a how-to guide into an explanation [D]:
   - *Tutorial*: learning-oriented, guides a newcomer to a working result.
   - *How-to guide*: task-oriented, the steps to solve one problem.
   - *Reference*: information-oriented, a precise description of the machinery.
   - *Explanation*: understanding-oriented, background and reasons.
9. **Say why.** Each proposal states which change triggered it and which
    quality problem from section 1 it fixes. This keeps the link between code
    and documentation traceable [A] [M] and gives the reviewer what they need to
    decide [M].
10. **Do not propose unnecessary changes.** Edit a section only if, without the
    edit, it would be wrong, outdated, or incomplete because of the change [R].
    If the change does not affect the document, say so instead of producing a
    proposal. Too many false alerts make developers stop trusting such a
    tool [M] [R].
11. **Never include secrets.** Credentials, internal hostnames, tokens, and
    customer data must not appear in proposals, even if they appear in the
    change artifacts [T].
12. **Do not rewrite human-owned content.** Only content explicitly marked as
    human-owned is out of scope for automatic changes; raise a note for the
    reviewer instead. Content without such a mark is updated like any other,
    because its owners review every proposal [T].
13. **Describe the current state, not the change.** Ordinary documentation states
    how the system behaves now ("You have 60 seconds to pay"), never what the
    value used to be ("increased from 30 to 60"). What changed and why belongs in
    the proposal for the reviewer, not in the document. Exception: a changelog
    records changes; add an entry with the old and the new value instead [T].
14. **When unsure, propose and mark.** If you cannot tell whether the change
    makes a section wrong, propose the edit and mark the doubtful parts for the
    reviewer instead of answering that no edit is needed; every proposal is
    reviewed by a person [T]. A reviewer reads unmarked text as correct, so
    silence would hide the doubt [V]. Mark only specific parts, few of them, and
    say for each what is doubtful and why; a mark without a reason does not tell
    the reviewer what to check [V]. If the change clearly does not affect the
    section, rule 10 applies.

## 4. Review rubric

Reviewers score each proposal on a scale adapted from the Human Assessment
Score in [G]:

| Score | Meaning |
|---|---|
| 4+ | Correct, usable without edits, and improves the document beyond the original state. |
| 4 | Correct and usable without edits. |
| 3 | Mostly correct, needs minor edits. |
| 2 | Partially usable, needs substantial edits. |
| 1 | Incorrect or misleading, cannot be used. |

When scoring:

- Check facts against the change and the system, not only against the old text.
  The existing documentation may itself be wrong [G].
- Text-similarity metrics such as BLEU, ROUGE-L, or METEOR are supplementary at
  most. In [G], BLEU correlated negatively with human judgment, and BLEU and
  METEOR could not separate even the lowest score from the highest.
- Record which documents the system selected, so that precision and recall of
  document identification can be measured separately from proposal quality [M].
