// The change history: every change event with its outcome and the status of its documents.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { getChangeCounts, getChanges, getRepositories } from "@/api/client";
import CountButtons from "@/components/CountButtons";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { StatusDot } from "@/components/WorkflowLine";
import { CHANGE_OUTCOME_VALUES, IN_PROGRESS, changeOutcomeLabel, countOf, shortTime, shortVersion, statusLabel } from "@/lib/labels";

const NARROW_HIDDEN = "hidden xl:table-cell";

const FIELD = "h-9 rounded-lg border border-input bg-card px-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50";

const FILTERS = [
  { label: "All", outcome: "" },
  { label: changeOutcomeLabel(null), outcome: IN_PROGRESS },
  ...CHANGE_OUTCOME_VALUES.map((outcome) => ({ label: changeOutcomeLabel(outcome), outcome })),
];

export default function ChangeList() {
  const [repository, setRepository] = useState("");
  const [filter, setFilter] = useState(0);
  const filters = { repository, outcome: FILTERS[filter].outcome };
  const changes = useQuery({ queryKey: ["changes", filters], queryFn: () => getChanges(filters) });
  const counts = useQuery({ queryKey: ["change-counts", repository], queryFn: () => getChangeCounts(repository) });
  const repositories = useQuery({ queryKey: ["repositories"], queryFn: getRepositories });

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-3xl font-semibold tracking-tight">Changes</h1>
        <p className="text-sm text-muted-foreground">Every configuration change Ariadne received, and how far it got.</p>
      </div>
      <div className="flex flex-wrap items-center gap-4 text-sm text-muted-foreground">
        <label className="flex items-center gap-2">
          Repository
          <select className={FIELD} value={repository} onChange={(e) => setRepository(e.target.value)}>
            <option value="">All repositories</option>
            {(repositories.data ?? []).map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
        </label>
        <CountButtons label="Outcome" chosen={filter} onChoose={setFilter}
                      options={FILTERS.map((f) => ({ label: f.label, count: countOf(counts.data, f.outcome ? [f.outcome] : []) }))} />
      </div>
      {changes.isError && <p role="alert" className="text-sm text-destructive">{changes.error.message}</p>}
      {changes.data && changes.data.length > 0 && (
        <div className="rounded-xl border bg-card px-2 shadow-xs">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Change</TableHead>
                <TableHead>Commit message</TableHead>
                <TableHead>Repository</TableHead>
                <TableHead className={NARROW_HIDDEN}>Versions</TableHead>
                <TableHead className={NARROW_HIDDEN}>Key changes</TableHead>
                <TableHead>Outcome</TableHead>
                <TableHead>Documents</TableHead>
                <TableHead>Time</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {changes.data.map((change) => (
                <TableRow key={change.id}>
                  <TableCell><Link className="font-medium text-primary hover:underline" to={`/changes/${change.code}`}>{change.code}</Link></TableCell>
                  <TableCell className="max-w-72 truncate">{change.title}</TableCell>
                  <TableCell>{change.repository}</TableCell>
                  <TableCell className={`${NARROW_HIDDEN} font-mono`}>
                    {shortVersion(change.version_before)} → {shortVersion(change.version_after)}
                  </TableCell>
                  <TableCell className={NARROW_HIDDEN}>{change.key_change_count}</TableCell>
                  <TableCell>
                    <Badge variant={change.outcome === "unprocessed" ? "destructive" : "secondary"}>
                      {changeOutcomeLabel(change.outcome)}
                    </Badge>
                  </TableCell>
                  <TableCell>
                    {change.documents.length > 0 && (
                      <ul aria-label="Documents" className="flex gap-1">
                        {change.documents.map((d) => (
                          <li key={`${d.target}:${d.document_path}`} aria-label={`${d.document_path}: ${statusLabel(d.status)}`}
                              title={`${d.target}:${d.document_path}: ${statusLabel(d.status)}`}>
                            <StatusDot status={d.status} className="size-3.5 border" />
                          </li>
                        ))}
                      </ul>
                    )}
                  </TableCell>
                  <TableCell className="whitespace-nowrap">{shortTime(change.created_at)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {changes.data?.length === 0 && <p className="text-sm text-muted-foreground">No changes in {FILTERS[filter].label}.</p>}
    </div>
  );
}
