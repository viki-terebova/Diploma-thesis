// One section of a proposal: why it is edited, the difference of its Markdown source, and its edit.
import { Fragment, useState } from "react";
import { ApiError, type ProposalSection, type UnsafeFinding } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { wordDiff } from "@/lib/diff";
import { EDITED_LABEL, SECRET_WARNING, endLabel, findingLabel, linkLabel, markingLabel, problemLabel } from "@/lib/labels";
import { cn } from "@/lib/utils";

export type DiffView = "inline" | "side-by-side";

function highlight(text: string, marks: string[]): React.ReactNode[] {
  const wanted = [...new Set(marks.filter(Boolean))].sort((a, b) => b.length - a.length);
  const nodes: React.ReactNode[] = [];
  let rest = text;
  let key = 0;
  while (rest) {
    let found = -1;
    let mark = "";
    for (const m of wanted) {
      const at = rest.indexOf(m);
      if (at >= 0 && (found < 0 || at < found)) {
        found = at;
        mark = m;
      }
    }
    if (found < 0) {
      nodes.push(rest);
      break;
    }
    if (found > 0) nodes.push(rest.slice(0, found));
    nodes.push(<mark key={key++} className="rounded-sm bg-amber-200/70 text-inherit dark:bg-amber-500/30">{mark}</mark>);
    rest = rest.slice(found + mark.length);
  }
  return nodes;
}

const SOURCE = "overflow-x-auto rounded-lg border bg-background/60 p-3 font-mono text-[13px] leading-relaxed whitespace-pre-wrap break-words";

type Part = ReturnType<typeof wordDiff>[number];

function Parts({ parts, marks }: { parts: Part[]; marks: string[] }) {
  return parts.map((part, i) => (
    <Fragment key={i}>
      {part.kind === "removed" && (
        <del className="rounded-sm bg-red-100 text-red-800 decoration-red-500 dark:bg-red-950/60 dark:text-red-300">{part.text}</del>
      )}
      {part.kind === "added" && (
        <ins className="rounded-sm bg-green-200 text-green-900 no-underline dark:bg-green-800/60 dark:text-green-100">
          {highlight(part.text, marks)}
        </ins>
      )}
      {part.kind === "same" && highlight(part.text, marks)}
    </Fragment>
  ));
}

function Difference({ before, after, marks, view }: { before: string; after: string; marks: string[]; view: DiffView }) {
  const parts = wordDiff(before, after);
  if (view === "side-by-side") {
    return (
      <figure aria-label="Difference" className="grid gap-3 md:grid-cols-2">
        <section aria-label="Old" className="flex flex-col gap-1">
          <span className="text-xs text-muted-foreground">Old</span>
          <pre className={SOURCE}><Parts parts={parts.filter((p) => p.kind !== "added")} marks={[]} /></pre>
        </section>
        <section aria-label="New" className="flex flex-col gap-1">
          <span className="text-xs text-muted-foreground">New</span>
          <pre className={SOURCE}><Parts parts={parts.filter((p) => p.kind !== "removed")} marks={marks} /></pre>
        </section>
      </figure>
    );
  }
  return (
    <figure aria-label="Difference">
      <pre className={SOURCE}><Parts parts={parts} marks={marks} /></pre>
    </figure>
  );
}

function Editor({ name, initial, onSave, onClose }: {
  name: string; initial: string; onSave: (text: string) => Promise<void>; onClose: () => void;
}) {
  const [text, setText] = useState(initial);
  const [findings, setFindings] = useState<UnsafeFinding[]>([]);
  const [saving, setSaving] = useState(false);

  async function save() {
    setSaving(true);
    try {
      await onSave(text);
      onClose();
    } catch (error) {
      const found = error instanceof ApiError && error.status === 422 ? error.body.findings : undefined;
      setFindings(Array.isArray(found) ? (found as UnsafeFinding[]) : []);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <textarea aria-label={`New text of ${name}`} className={cn(SOURCE, "min-h-32 w-full")} rows={Math.max(4, text.split("\n").length + 1)}
                value={text} onChange={(e) => setText(e.target.value)} />
      <p className="text-xs text-amber-800 dark:text-amber-300">{SECRET_WARNING}</p>
      {findings.length > 0 && (
        <ul aria-label="Why the text was refused" className="flex flex-col gap-1 text-sm text-destructive">
          {findings.map((f, i) => <li key={i}>{findingLabel(f)}</li>)}
        </ul>
      )}
      <div className="flex gap-2">
        <Button size="sm" disabled={saving} onClick={save}>Save</Button>
        <Button size="sm" variant="ghost" onClick={onClose}>Cancel</Button>
      </div>
    </div>
  );
}

export default function SectionCard({ section, view, onSave }: {
  section: ProposalSection; view: DiffView; onSave?: (text: string | null) => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const name = section.heading ?? section.section_id;
  const newText = section.final_text ?? section.proposed_text;
  const editable = onSave !== undefined && section.proposed_text !== null && !section.no_edit_needed && !section.excluded_reason;
  return (
    <article aria-label={name} className="flex flex-col gap-4 rounded-xl border bg-card p-5 shadow-xs">
      <header className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="text-lg font-semibold">{name}</h3>
        <Badge variant="outline">{linkLabel(section.link_sources)}</Badge>
        {section.final_text !== null && section.final_text !== section.proposed_text && (
          <Badge variant="secondary">{EDITED_LABEL}</Badge>
        )}
        {section.new_heading && <span className="text-sm text-muted-foreground">{`New heading: ${section.new_heading}`}</span>}
        {editable && !editing && (
          <span className="ml-auto flex gap-2">
            {section.final_text !== null && (
              <Button size="sm" variant="ghost" onClick={() => onSave(null).catch(() => undefined)}>Use the proposed text</Button>
            )}
            <Button size="sm" variant="outline" onClick={() => setEditing(true)}>Edit</Button>
          </span>
        )}
      </header>

      {editable && editing && <Editor name={name} initial={newText ?? ""} onSave={onSave} onClose={() => setEditing(false)} />}

      {section.no_edit_needed && <p className="text-sm text-muted-foreground">{`${endLabel("no_edit_needed")}: ${section.no_edit_reason ?? ""}`}</p>}

      {section.excluded_reason && (
        <>
          <p className="text-sm text-destructive">{`Left out: ${section.excluded_reason}`}</p>
          {section.old_text && <pre className={SOURCE}>{section.old_text}</pre>}
        </>
      )}

      {newText !== null && !section.no_edit_needed && (
        <>
          <div role="group" aria-label="Why" className="flex flex-col gap-1 text-sm">
            {section.key_changes.map((k) => (
              <span key={k.id}>
                <span className="font-mono">{k.key}</span>{" "}
                <span className="font-mono text-muted-foreground">{k.old_value ?? "(none)"} → {k.new_value ?? "(none)"}</span>
              </span>
            ))}
            <span className="flex flex-wrap gap-1">
              {section.problems.map((p) => <Badge key={p} variant="secondary">{problemLabel(p)}</Badge>)}
            </span>
          </div>

          <Difference before={section.old_text ?? ""} after={newText} view={view}
                      marks={section.markings.map((m) => m.text)} />

          {section.markings.length > 0 && (
            <ul aria-label="Marked parts" className="flex flex-col gap-1 text-sm">
              {section.markings.map((m, i) => (
                <li key={i}>
                  <span className="font-medium">{markingLabel(m.kind)}</span>:{" "}
                  <mark className="rounded-sm bg-amber-200/70 text-inherit dark:bg-amber-500/30">{m.text}</mark>
                  <span className="text-muted-foreground"> {m.justification}</span>
                </li>
              ))}
            </ul>
          )}

          {section.warnings.length > 0 && (
            <ul aria-label="Warnings" className="flex flex-col gap-1 text-sm text-amber-800 dark:text-amber-300">
              {section.warnings.map((w, i) => <li key={i}>{`Check ${w.check}: ${w.detail}`}</li>)}
            </ul>
          )}

          {section.value_sources.length > 0 && (
            <details className="text-sm">
              <summary className="cursor-pointer text-muted-foreground">{`Value sources (${section.value_sources.length})`}</summary>
              <ul className="mt-1 flex flex-col gap-1 pl-4">
                {section.value_sources.map((v, i) => <li key={i}>{`${v.value} ← ${v.input}`}</li>)}
              </ul>
            </details>
          )}
        </>
      )}
    </article>
  );
}
