// The content of the tabs of a change and the jobs of a change or proposal.
import type { ChangeDetail, FileChange, Job, ModelRequest, Process } from "@/api/client";
import SourceLink from "@/components/SourceLink";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { NO_STEP, affectedLabel, shortVersion } from "@/lib/labels";

const time = (value: string | null) => (value ? new Date(value).toLocaleString() : "");

function Heading({ children }: { children: React.ReactNode }) {
  return <h3 className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">{children}</h3>;
}

export function Triggers({ change }: { change: ChangeDetail }) {
  return (
    <div className="flex flex-col gap-3 text-sm">
      <p>
        Versions{" "}
        <span className="font-mono">
          <SourceLink href={change.before_link}>{shortVersion(change.version_before)}</SourceLink>
          {" → "}
          <SourceLink href={change.commit_link}>{shortVersion(change.version_after)}</SourceLink>
        </span>
      </p>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Trigger</TableHead><TableHead>Version</TableHead><TableHead>Received</TableHead>
            <TableHead>Result</TableHead><TableHead>Reason</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {change.triggers.map((t) => (
            <TableRow key={t.id}>
              <TableCell>{t.code}</TableCell>
              <TableCell className="font-mono"><SourceLink href={t.commit_link}>{shortVersion(t.version)}</SourceLink></TableCell>
              <TableCell>{time(t.received_at)}</TableCell>
              <TableCell>{t.result}</TableCell>
              <TableCell className="whitespace-normal">{t.reason}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function DiffLines({ diff }: { diff: string }) {
  const lines = diff.split("\n");
  const body = lines.length >= 2 && lines[0].startsWith("--- ") && lines[1].startsWith("+++ ") ? lines.slice(2) : lines;
  return (
    <pre className="overflow-x-auto rounded-md border bg-muted/40 p-2 font-mono text-xs leading-5">
      {body.map((line, i) => {
        if (line.startsWith("+")) {
          return <ins key={i} className="block bg-green-500/15 text-green-800 no-underline dark:text-green-300">{line}</ins>;
        }
        if (line.startsWith("-")) {
          return <del key={i} className="block bg-red-500/15 text-red-800 no-underline dark:text-red-300">{line}</del>;
        }
        return <span key={i} className={line.startsWith("@@") ? "block text-muted-foreground" : "block"}>{line}</span>;
      })}
    </pre>
  );
}

function Code({ label, text }: { label: string; text: string }) {
  return (
    <figure className="flex min-w-0 flex-col gap-1">
      <figcaption className="text-xs text-muted-foreground">{label}</figcaption>
      <pre className="overflow-x-auto rounded-md border bg-muted/40 p-2 font-mono text-xs leading-5">{text || "none"}</pre>
    </figure>
  );
}

function FileDiff({ change }: { change: FileChange }) {
  const blocks = change.blocks
    .map((b) => ({ name: String(b.name ?? ""), before: String(b.before ?? ""), after: String(b.after ?? "") }))
    .filter((b) => b.name !== "" && !b.name.includes(" "));
  const snippets = change.snippets.map((s) => ({ file: String(s.file ?? ""), line: Number(s.line), text: String(s.text ?? "") }));
  return (
    <section className="flex flex-col gap-2">
      <p className="font-mono"><SourceLink href={change.file_link}>{change.file}</SourceLink></p>
      <DiffLines diff={change.diff} />
      {blocks.length > 0 && (
        <details className="rounded-md border p-2">
          <summary className="cursor-pointer">Code around the change ({blocks.length})</summary>
          <div className="mt-2 flex flex-col gap-3">
            {blocks.map((b, i) => (
              <div key={i} className="flex flex-col gap-1">
                <p className="font-mono font-medium">{b.name}</p>
                <div className="grid gap-2 md:grid-cols-2">
                  <Code label="Before" text={b.before} />
                  <Code label="After" text={b.after} />
                </div>
              </div>
            ))}
          </div>
        </details>
      )}
      {snippets.length > 0 && (
        <details className="rounded-md border p-2">
          <summary className="cursor-pointer">Where the changed names are used ({snippets.length})</summary>
          <ul className="mt-2 flex flex-col gap-1">
            {snippets.map((s, i) => (
              <li key={i} className="flex flex-col gap-0.5">
                <span className="font-mono text-xs text-muted-foreground">{s.file}:{s.line}</span>
                <code className="overflow-x-auto font-mono text-xs whitespace-pre">{s.text}</code>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

export function KeyChanges({ change }: { change: ChangeDetail }) {
  const masked = change.key_changes.filter((k) => k.masked);
  return (
    <div className="flex flex-col gap-4 text-sm">
      {change.file_changes.length === 0 && (
        <p>
          Changed files:{" "}
          <span className="font-mono">
            {change.changed_files.length === 0 ? "none" : change.changed_files.map((path, i) => (
              <span key={path}>
                {i > 0 && ", "}
                <SourceLink href={change.changed_file_links[path]}>{path}</SourceLink>
              </span>
            ))}
          </span>
        </p>
      )}
      {change.file_notes.length > 0 && (
        <ul className="list-disc pl-5">
          {change.file_notes.map((note, i) => <li key={i}>{String(note.detail ?? note.kind)}</li>)}
        </ul>
      )}
      {change.description && <p className="whitespace-pre-wrap text-muted-foreground">Commit message: {change.description}</p>}
      {change.file_changes.map((f) => <FileDiff key={f.file} change={f} />)}
      <Heading>Key changes</Heading>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Key</TableHead><TableHead>Type</TableHead><TableHead>Old</TableHead><TableHead>New</TableHead>
            <TableHead>Comment</TableHead><TableHead>File</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {change.key_changes.map((k, i) => (
            <TableRow key={i}>
              <TableCell className="font-mono">{k.key}</TableCell>
              <TableCell>{k.type}</TableCell>
              <TableCell className="font-mono">{k.old_value}</TableCell>
              <TableCell className="font-mono">{k.new_value}</TableCell>
              <TableCell className="whitespace-normal">{k.comment}</TableCell>
              <TableCell className="font-mono"><SourceLink href={k.file_link}>{k.file}</SourceLink></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <Heading>Masked values (step 3)</Heading>
      {masked.length === 0 ? <p>No value of this change is sensitive.</p> : (
        <>
          <p>The values of these keys are shown as <span className="font-mono">***</span> everywhere in Ariadne and are never sent to the model:</p>
          <ul aria-label="Masked keys" className="flex flex-wrap gap-2">
            {masked.map((k, i) => <li key={i}><Badge variant="outline" className="font-mono">{k.key}</Badge></li>)}
          </ul>
        </>
      )}
    </div>
  );
}

export function Candidates({ change }: { change: ChangeDetail }) {
  return (
    <div className="flex flex-col gap-3 text-sm">
      {change.outcome_reason && <p className="text-muted-foreground">{change.outcome_reason}</p>}
      {change.candidates.length === 0 ? <p>No candidate sections.</p> : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Section</TableHead><TableHead>Document</TableHead><TableHead>Found by</TableHead>
              <TableHead>Decision</TableHead><TableHead>Reason</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {change.candidates.map((c) => (
              <TableRow key={`${c.target}:${c.document_path}${c.section_id}`}>
                <TableCell>{c.heading ?? c.section_id}</TableCell>
                <TableCell className="font-mono"><SourceLink href={c.document_link}>{c.target}:{c.document_path}</SourceLink></TableCell>
                <TableCell>
                  {c.found_by.map((way, i) => (
                    <span key={way}>
                      {i > 0 && ", "}
                      {way === "catalog" ? <SourceLink href={c.catalog_link}>{way}</SourceLink> : way}
                    </span>
                  ))}
                </TableCell>
                <TableCell>
                  {c.selected === null ? "Not decided" : (
                    <Badge variant={c.selected ? "default" : "outline"}>{affectedLabel(c.selected)}</Badge>
                  )}
                </TableCell>
                <TableCell className="whitespace-normal">{c.reason}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}

function range(steps: number[]): string {
  if (steps.length === 0) return NO_STEP;
  const sorted = [...new Set(steps)].sort((a, b) => a - b);
  const consecutive = sorted.every((s, i) => i === 0 || s === sorted[i - 1] + 1);
  return consecutive && sorted.length > 1 ? `${sorted[0]}–${sorted.at(-1)}` : sorted.join(", ");
}

export function stepsOfJobs(process: Process | null): (id: string) => string {
  const steps = new Map<string, number[]>();
  if (process) {
    for (const s of [...process.trunk, ...process.branches.flatMap((b) => b.steps)]) {
      for (const id of s.job_ids) steps.set(id, [...(steps.get(id) ?? []), s.step]);
    }
  }
  return (id) => range(steps.get(id) ?? []);
}

export function JobsTable({ jobs, requests, stepOf }: { jobs: Job[]; requests: ModelRequest[]; stepOf: (id: string) => string }) {
  const codes = new Map(jobs.map((j) => [j.id, j.code]));
  if (jobs.length === 0) return <p className="text-sm text-muted-foreground">No jobs.</p>;
  return (
    <div className="flex flex-col gap-3 text-sm">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Job</TableHead><TableHead>Step</TableHead><TableHead>Type</TableHead><TableHead>State</TableHead>
            <TableHead>Attempts</TableHead><TableHead>Last error</TableHead><TableHead>Started</TableHead>
            <TableHead>Finished</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {jobs.map((j) => (
            <TableRow key={j.id}>
              <TableCell>{j.code}</TableCell>
              <TableCell>{stepOf(j.id)}</TableCell>
              <TableCell className="font-mono">{j.type}</TableCell>
              <TableCell>{j.state}</TableCell>
              <TableCell>{j.attempts} / {j.max_attempts}</TableCell>
              <TableCell className="whitespace-normal">{j.last_error}</TableCell>
              <TableCell>{time(j.started_at)}</TableCell>
              <TableCell>{time(j.finished_at)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {requests.length > 0 && <Heading>Model requests ({requests.length})</Heading>}
      {requests.map((m, i) => (
        <details key={m.id} className="rounded-lg border bg-muted/40 px-3 py-2">
          <summary className="cursor-pointer font-medium">
            Request {i + 1}, {m.purpose}, <span className="font-mono">{m.model}</span>
            {m.job_id && codes.has(m.job_id) && <>, job {codes.get(m.job_id)}</>}
            {m.validation_error && <span className="text-destructive"> (rejected)</span>}
          </summary>
          <div className="mt-2 flex flex-col gap-2">
            <p className="text-muted-foreground">
              {time(m.created_at)}. Tokens: {m.input_tokens ?? "?"} in ({m.cached_input_tokens ?? 0} cached), {m.output_tokens ?? "?"} out.
              Settings: <span className="font-mono">{JSON.stringify(m.settings)}</span>
            </p>
            {m.validation_error && <p className="text-destructive">Rejected: {m.validation_error}</p>}
            {m.parts.map((part, i) => (
              <details key={i} className="rounded-md border bg-card px-2 py-1">
                <summary className="cursor-pointer">Request part {i + 1}</summary>
                <pre className="overflow-x-auto py-2 text-xs whitespace-pre-wrap">{part}</pre>
              </details>
            ))}
            <p className="font-medium">Answer</p>
            <pre className="overflow-x-auto rounded-md border bg-card p-2 text-xs whitespace-pre-wrap">{m.answer}</pre>
          </div>
        </details>
      ))}
    </div>
  );
}
