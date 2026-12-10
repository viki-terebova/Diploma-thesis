// The proposals of one team.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { getProposalCounts, getProposals, getTeams } from "@/api/client";
import CountButtons from "@/components/CountButtons";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { STATE_FILTERS, countOf, proposalStateLabel } from "@/lib/labels";

export const TEAM_KEY = "ariadne-team";

function remembered(): string {
  try {
    return localStorage.getItem(TEAM_KEY) ?? "";
  } catch {
    return "";
  }
}

function remember(team: string): void {
  try {
    localStorage.setItem(TEAM_KEY, team);
  } catch {
    // the choice holds until the page is closed
  }
}

const FIELD = "h-9 rounded-lg border border-input bg-card px-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50";

export default function ProposalList() {
  const teams = useQuery({ queryKey: ["teams"], queryFn: getTeams });
  const [chosen, setChosen] = useState(remembered);
  const [params, setParams] = useSearchParams();
  const filter = Math.max(0, STATE_FILTERS.findIndex((f) => f.key === params.get("state")));
  const team = teams.data?.includes(chosen) ? chosen : (teams.data?.[0] ?? "");
  const states = STATE_FILTERS[filter].states;
  const proposals = useQuery({
    queryKey: ["proposals", team, states],
    queryFn: () => getProposals(team, states),
    enabled: !!team,
  });
  const counts = useQuery({ queryKey: ["proposal-counts", team], queryFn: () => getProposalCounts(team), enabled: !!team });

  useEffect(() => {
    if (team && team !== chosen) setChosen(team);
  }, [team, chosen]);

  function choose(next: string) {
    remember(next);
    setChosen(next);
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-3xl font-semibold tracking-tight">Proposals</h1>
        <p className="text-sm text-muted-foreground">Documentation updates waiting for a decision of the team.</p>
      </div>
      <div className="flex flex-wrap items-center gap-4 text-sm text-muted-foreground">
        <label className="flex items-center gap-2">
          Team
          <select className={FIELD} value={team} onChange={(e) => choose(e.target.value)}>
            {(teams.data ?? []).map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </label>
        <CountButtons label="State" chosen={filter} onChoose={(i) => setParams({ state: STATE_FILTERS[i].key }, { replace: true })}
                      options={STATE_FILTERS.map((f) => ({ label: f.label, count: countOf(counts.data, f.states) }))} />
      </div>
      {(teams.isError || proposals.isError) && (
        <p role="alert" className="text-sm text-destructive">{(teams.error ?? proposals.error)?.message}</p>
      )}
      {proposals.data && proposals.data.length > 0 && (
        <div className="rounded-xl border bg-card px-2 shadow-xs">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Proposal</TableHead><TableHead>Document</TableHead><TableHead>State</TableHead>
                <TableHead>Sections</TableHead><TableHead>Changes</TableHead><TableHead>Last change</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {proposals.data.map((p) => (
                <TableRow key={p.id}>
                  <TableCell><Link className="font-medium text-primary hover:underline" to={`/proposals/${p.code}`}>{p.code}</Link></TableCell>
                  <TableCell className="font-mono">{p.target}:{p.document_path}</TableCell>
                  <TableCell className="whitespace-normal">
                    <div className="flex flex-col gap-1">
                      <Badge variant={p.failure_reason ? "destructive" : "secondary"}>{proposalStateLabel(p.state, p.failure_reason)}</Badge>
                      {p.failure_reason && <span className="text-xs text-muted-foreground">{p.failure_reason}</span>}
                    </div>
                  </TableCell>
                  <TableCell>{p.edited_section_count}</TableCell>
                  <TableCell>
                    {p.changes.map((c) => (
                      <Link key={c.id} className="mr-2 text-primary hover:underline" to={`/changes/${c.code}`}>{c.repository} {c.code}</Link>
                    ))}
                  </TableCell>
                  <TableCell>{new Date(p.updated_at).toLocaleString()}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {proposals.data?.length === 0 && (
        <p className="text-sm text-muted-foreground">No proposals of {team} in {STATE_FILTERS[filter].label}.</p>
      )}
    </div>
  );
}
