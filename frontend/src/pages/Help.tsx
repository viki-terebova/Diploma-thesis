// The help page: a short guide and a glossary of the terms the screens use.
import { useId, type ReactNode } from "react";
import {
  ANSWERS_LABEL, CANCEL_LABEL, REPROCESS_LABEL, RETRY_LABEL, SECRET_WARNING, WRONG_TEXT_LABEL,
  cardKindLabel, changeOutcomeLabel, decisionLabel, endLabel, markingLabel, problemLabel, proposalStateLabel, reasonKindLabel,
} from "@/lib/labels";

type Entry = { term: string; text: ReactNode };

const WORKFLOW: { name: string; text: string }[] = [
  { name: "Receive", text: "A pipeline sends a trigger: a configuration repository changed up to a commit. Ariadne processes everything since the last version it processed." },
  { name: "Extract and mask", text: "Ariadne finds the changed configuration keys in the watched files and hides values that look sensitive as ***." },
  { name: "Choose sections", text: "A search finds candidate sections in the documentation. The model decides which of them the change affects, or whether the change needs documentation that no section has (a documentation gap)." },
  { name: "Prepare", text: "For each affected document, the model writes the new text of its sections. Program checks then look for secrets, broken formatting, and values that appear in no input." },
  { name: "Review", text: "The proposal goes to the team that owns the document. A person accepts it, rejects it, or asks for a new version." },
  { name: "Write", text: "After Accept, Ariadne commits the final text to the documentation repository. If an edited section changed outside Ariadne meanwhile, the proposal becomes outdated instead." },
];

const SCREENS: { name: string; text: string }[] = [
  { name: "Overview", text: "what needs you now, what is in progress, and what was done in the last 7 days. Start here." },
  { name: "Changes", text: "every processed change of a configuration repository, with its steps." },
  { name: "Proposals", text: "the proposals of one team, filtered by state." },
  { name: "Jobs", text: "the background work of Ariadne, read-only." },
  { name: "Models", text: "the models Ariadne may use, read-only." },
];

const ACTIONS: Entry[] = [
  { term: "Accept", text: "Approves the whole difference, with your edits, and Ariadne writes it. Review the whole text, not only the marked parts." },
  { term: "Edit", text: "Changes the new text of a section before you accept it. Both the proposed and your final text are kept." },
  { term: "Reject", text: <>Closes the proposal with a reason. <em>No documentation needed</em>: nothing is written. <em>Wrong place</em>: you name the right document, and Ariadne looks for the sections there.</> },
  { term: WRONG_TEXT_LABEL, text: "Asks for a new version of the proposal. Your comment says what is wrong." },
  { term: ANSWERS_LABEL, text: "When the model asks questions, every question needs an answer. Ariadne then prepares a new version." },
  { term: RETRY_LABEL, text: "Runs a failed step again, for example after the model did not answer or a write failed." },
  { term: CANCEL_LABEL, text: "Closes a proposal that could not be prepared or written. It is recorded as rejected, with that reason." },
  { term: REPROCESS_LABEL, text: "For an outdated proposal: prepares a new proposal from the current text of the document." },
];

const CHANGES: Entry[] = [
  { term: cardKindLabel("trigger"), text: "A signal from a pipeline that a configuration repository changed up to a commit." },
  { term: cardKindLabel("change"), text: "One processed change of a configuration repository, from the last processed version to the new one." },
  { term: "Key change", text: "One changed configuration key: added, removed, modified, its description changed, or the order of a list changed." },
  { term: "Code change", text: "A changed watched file without a key change, for example source code. The Changes tab shows its diff, each changed Python function or class before and after, and where the changed names are used." },
  { term: "Candidate section", text: "A documentation section found for a change. The model decides whether the change affects it." },
  { term: cardKindLabel("document"), text: "One documentation file that a change affects. Each document gets its own result." },
  { term: "Owner team", text: "The team that owns a document in the catalog and reviews its proposals. A document without an owner goes to the default team." },
];

const FOUND_BY: Entry[] = [
  { term: "catalog", text: "The catalog of the configuration repository links the key to this document." },
  { term: "marker", text: "A section marker links the section to the key. Not used in the current version." },
  { term: "search", text: "Full-text search found the key, its value, or a part of its path. An unverified link." },
  { term: "expansion", text: "Search for a wording the model suggested for the setting." },
  { term: "reviewer", text: "In the document a reviewer named after rejecting a proposal for the wrong place." },
];

const OUTCOMES: Entry[] = [
  { term: changeOutcomeLabel("no_key_change"), text: "Nothing changed in the watched files." },
  { term: changeOutcomeLabel("no_documentation_change_needed"), text: "No section is affected and the model sees no gap. The model's reason is shown." },
  { term: changeOutcomeLabel("documentation_gap"), text: "The change should be documented, but no section describes it and no document is linked to the key. A person has to document it." },
  { term: changeOutcomeLabel("documents_processed"), text: "One or more documents are affected. Each has its own result." },
  { term: changeOutcomeLabel("unprocessed"), text: "Ariadne could not finish a change or a document. The reason is shown." },
  { term: endLabel("no_edit_needed"), text: "The document was checked, but none of its sections needs an edit." },
  { term: reasonKindLabel("failed"), text: "Another attempt can help, maybe after a fix. Retry is shown when Ariadne can run it again." },
  { term: reasonKindLabel("by_hand"), text: "Ariadne does not continue by its rules, and a person has to act: a documentation gap, a section that looks like it contains a secret, a request that is too large, or an outdated proposal." },
];

const QUALITY = [
  "correctness", "completeness", "up_to_dateness", "findability", "organization", "readability", "maintainability", "usefulness",
];

const PROPOSALS: Entry[] = [
  { term: cardKindLabel("proposal"), text: "The proposed update of one document, sent to its owner team. A section is in at most one open proposal." },
  { term: "Version", text: "One prepared text of a proposal. A new version comes after an answer or after Wrong text." },
  { term: "Hint", text: "Another section the model named as possibly affected, with a reason. Ariadne may add it to the proposal." },
  { term: markingLabel("observation"), text: "A marked part that states only what the change shows, without interpreting it." },
  { term: markingLabel("suggestion_to_verify"), text: "A marked part the change does not directly support. Confirm or edit it." },
  { term: markingLabel("added_by_check"), text: "A value that a program check found in none of the inputs." },
  { term: "Quality problem", text: <>What an edit fixes: {QUALITY.map(problemLabel).join(", ")}.</> },
  { term: "Replay", text: "A past commit processed again for the evaluation of the thesis. Its proposals are never written: they cannot be accepted or answered, only rejected." },
  { term: "Job", text: "A unit of background work, such as choosing sections, preparing a proposal, or writing it. A failed job is tried again a few times." },
];

const STATES: Entry[] = [
  { term: proposalStateLabel("draft"), text: "Ariadne is preparing the text. It cannot be reviewed yet." },
  { term: proposalStateLabel("draft", "failed"), text: "Preparing failed. The reason is shown. Retry it if Retry is shown, or cancel it." },
  { term: proposalStateLabel("ready_for_review"), text: "Waiting for the decision of the owner team." },
  { term: proposalStateLabel("needs_context"), text: "The model asked questions. Answer them to get a new version." },
  { term: proposalStateLabel("applying"), text: "Accepted. Ariadne is writing it to the documentation repository." },
  { term: proposalStateLabel("apply_failed"), text: "Writing failed after its attempts. Retry it, or cancel it." },
  { term: proposalStateLabel("accepted"), text: "Approved and written." },
  { term: decisionLabel("accept", null, true), text: "Accepted without a person, because the owner team turned on automatic acceptance. Only a new proposal without warnings, marked parts, open hints, left-out sections, or a new section is accepted this way, never a new version after an answer or Wrong text." },
  { term: proposalStateLabel("rejected"), text: "Declined with a reason, or cancelled." },
  { term: proposalStateLabel("outdated"), text: "An edited section changed outside Ariadne, so it could not be written safely. Process it again to get a new proposal." },
  { term: proposalStateLabel("superseded"), text: "A newer change touched one of its sections. A newer proposal includes both changes." },
  { term: proposalStateLabel("not_needed"), text: "Prepared, but no section needed an edit. Never shown for review." },
];

function Part({ title, intro, children }: { title: string; intro?: string; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="flex flex-col gap-3 rounded-xl border bg-card p-5 shadow-xs">
      <h2 id={id} className="text-lg font-semibold tracking-tight">{title}</h2>
      {intro && <p className="text-sm text-muted-foreground">{intro}</p>}
      {children}
    </section>
  );
}

function Terms({ entries, mono = false }: { entries: Entry[]; mono?: boolean }) {
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-2 text-sm sm:grid-cols-[minmax(10rem,14rem)_1fr]">
      {entries.map((e) => (
        <div key={e.term} className="contents">
          <dt className={mono ? "font-mono" : "font-medium"}>{e.term}</dt>
          <dd className="mb-2 text-muted-foreground sm:mb-0">{e.text}</dd>
        </div>
      ))}
    </dl>
  );
}

export default function Help() {
  return (
    <div className="flex max-w-4xl flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-3xl font-semibold tracking-tight">Help</h1>
        <p className="text-sm text-muted-foreground">
          Ariadne watches configuration repositories and proposes updates of the documentation that describes them.
          A person decides every proposal, unless the owner team turned on automatic acceptance: then a proposal
          without warnings, marked parts, open hints, left-out sections, or a new section is accepted automatically.
        </p>
      </div>

      <Part title="How Ariadne works">
        <ol className="flex list-decimal flex-col gap-2 pl-5 text-sm">
          {WORKFLOW.map((s) => (
            <li key={s.name}><span className="font-medium">{s.name}.</span> <span className="text-muted-foreground">{s.text}</span></li>
          ))}
        </ol>
        <h3 className="pt-2 text-sm font-semibold">Screens</h3>
        <ul className="flex flex-col gap-1 text-sm">
          {SCREENS.map((s) => (
            <li key={s.name}><span className="font-medium">{s.name}</span>: <span className="text-muted-foreground">{s.text}</span></li>
          ))}
        </ul>
      </Part>

      <Part title="Reviewing a proposal" intro="The actions are at the top right of a proposal. Only the actions allowed in its state are shown; when Accept is missing, the proposal says why.">
        <Terms entries={ACTIONS} />
        <p className="text-sm text-muted-foreground">{SECRET_WARNING}</p>
      </Part>

      <Part title="Changes and documents">
        <Terms entries={CHANGES} />
        <h3 className="pt-2 text-sm font-semibold">Found by</h3>
        <p className="text-sm text-muted-foreground">How a candidate section was found. A section can be found in several ways.</p>
        <Terms entries={FOUND_BY} mono />
      </Part>

      <Part title="Outcomes and statuses">
        <Terms entries={OUTCOMES} />
      </Part>

      <Part title="Proposals">
        <Terms entries={PROPOSALS} />
      </Part>

      <Part title="States of a proposal">
        <Terms entries={STATES} />
      </Part>
    </div>
  );
}
