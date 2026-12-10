// The detail of a change: the header with the retry of a failed step 4, the line of the workflow, and four tabs.
import { useQuery } from "@tanstack/react-query";
import { Braces, GitCompare, RefreshCw } from "lucide-react";
import { useState } from "react";
import { useParams } from "react-router";
import { getChange, retryChange, type ChangeDetail as Detail } from "@/api/client";
import { Candidates, JobsTable, KeyChanges, stepsOfJobs, Triggers } from "@/components/ChangeParts";
import SourceLink from "@/components/SourceLink";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import WorkflowLine from "@/components/WorkflowLine";
import { RETRY_LABEL, UPDATING_LABEL, changeOutcomeLabel, shortVersion } from "@/lib/labels";

export function refetchInterval(data: Detail | undefined): number | false {
  return data?.process.active ? 3000 : false;
}

const TAB_OF_STEP: Record<string, string> = { receive: "trigger", extract: "keys", mask: "keys", resolve: "sections" };

function firstTab(change: Detail): string {
  return change.process.trunk[3]?.status === "waiting" ? "sections" : "keys";
}

const retryable = (change: Detail) => change.retryable && change.process.trunk[3]?.status === "failed";

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

export default function ChangeDetail() {
  const { id = "" } = useParams();
  const change = useQuery({
    queryKey: ["change", id],
    queryFn: () => getChange(id),
    refetchInterval: (query) => refetchInterval(query.state.data),
  });
  const [tab, setTab] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function retry() {
    setBusy(true);
    setProblem(null);
    try {
      await retryChange(id);
      await change.refetch();
    } catch (error) {
      setProblem(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  }

  if (change.isError) return <p role="alert" className="text-sm text-destructive">{change.error.message}</p>;
  if (!change.data) return <p className="text-sm text-muted-foreground">Loading…</p>;
  const c = change.data;
  const open = tab ?? firstTab(c);

  return (
    <div className="flex flex-col gap-6">
      <section className="flex flex-col gap-4 rounded-xl border bg-card p-5 shadow-xs">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">{c.code}</h1>
          <Badge variant={c.outcome === "unprocessed" ? "destructive" : "secondary"}>{changeOutcomeLabel(c.outcome)}</Badge>
          {c.diverged && <Badge variant="outline">Diverged history</Badge>}
          {c.replay && <Badge variant="outline">Replay</Badge>}
          {c.process.active && (
            <span role="status" className="flex items-center gap-1 text-xs text-muted-foreground">
              <RefreshCw aria-hidden className="size-3 animate-spin" /> {UPDATING_LABEL}
            </span>
          )}
          <div className="ml-auto flex items-center gap-3">
            {retryable(c) && <Button size="sm" disabled={busy} onClick={retry}>{RETRY_LABEL}</Button>}
            <a href={`/api/changes/${c.code}`} target="_blank" rel="noreferrer noopener"
               className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
              <Braces aria-hidden className="size-3.5" /> API data
            </a>
          </div>
        </div>
        {problem && <p role="alert" className="text-sm text-destructive">{problem}</p>}
        {c.title && <p className="text-lg">{c.title}</p>}
        {c.outcome_reason && <p className="text-sm text-muted-foreground">{c.outcome_reason}</p>}
        <dl className="grid grid-cols-1 gap-4 border-t pt-4 sm:grid-cols-3">
          <Fact label="Repository">{c.repository}</Fact>
          <Fact label="Versions">
            <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="font-mono">
                <SourceLink href={c.before_link}>{shortVersion(c.version_before)}</SourceLink>
                {" → "}
                <SourceLink href={c.commit_link}>{shortVersion(c.version_after)}</SourceLink>
              </span>
              {c.compare_link && (
                <SourceLink href={c.compare_link} className="flex items-center gap-1 text-xs">
                  <GitCompare aria-hidden className="size-3.5" /> Compare
                </SourceLink>
              )}
            </span>
          </Fact>
          <Fact label="Received">{new Date(c.created_at).toLocaleString()}</Fact>
        </dl>
      </section>

      <section aria-label="Workflow" className="rounded-xl border bg-card p-5 shadow-xs">
        <WorkflowLine process={c.process} onStep={(name) => setTab(TAB_OF_STEP[name] ?? open)} />
      </section>

      <Tabs value={open} onValueChange={setTab} className="rounded-xl border bg-card p-5 shadow-xs">
        <TabsList>
          <TabsTrigger value="keys">Changes</TabsTrigger>
          <TabsTrigger value="sections">Sections</TabsTrigger>
          <TabsTrigger value="jobs">Jobs</TabsTrigger>
          <TabsTrigger value="trigger">Trigger</TabsTrigger>
        </TabsList>
        <TabsContent value="keys"><KeyChanges change={c} /></TabsContent>
        <TabsContent value="sections"><Candidates change={c} /></TabsContent>
        <TabsContent value="jobs">
          <JobsTable jobs={c.jobs} requests={c.model_requests} stepOf={stepsOfJobs(c.process)} />
        </TabsContent>
        <TabsContent value="trigger"><Triggers change={c} /></TabsContent>
      </Tabs>
    </div>
  );
}
