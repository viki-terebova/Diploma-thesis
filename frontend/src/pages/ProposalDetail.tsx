// The detail of one proposal: the header with the actions, the line of its change, and three tabs.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import {
  ApiError, acceptProposal, answerProposal, cancelProposal, editSection, getProposal, rejectProposal, reprocessProposal,
  requestNewVersion, retryProposal,
  type ProposalDetail as Detail,
} from "@/api/client";
import { JobsTable, stepsOfJobs } from "@/components/ChangeParts";
import ModelQuestions from "@/components/ModelQuestions";
import ProposalActions from "@/components/ProposalActions";
import SectionCard, { type DiffView } from "@/components/SectionCard";
import SourceLink from "@/components/SourceLink";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import WorkflowLine from "@/components/WorkflowLine";
import {
  NO_ACCEPT_LABEL, PROCESSED_AGAIN_AS_LABEL, UPDATING_LABEL, decisionLabel, hintOutcomeLabel, noAcceptReason,
  proposalStateLabel, versionReasonLabel,
} from "@/lib/labels";
import { cn } from "@/lib/utils";

export const DIFF_VIEW_KEY = "ariadne-diff-view";

export function refetchInterval(data: Detail | undefined): number | false {
  if (!data) return false;
  const working = data.state === "applying" || (data.state === "draft" && !data.failure_reason)
    || (data.state === "outdated" && data.reprocessed && !data.superseded_by && !!data.process?.active);
  return working ? 3000 : false;
}

function rememberedView(): DiffView {
  try {
    return localStorage.getItem(DIFF_VIEW_KEY) === "side-by-side" ? "side-by-side" : "inline";
  } catch {
    return "inline";
  }
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

function History({ p }: { p: Detail }) {
  const latest = p.versions.at(-1)?.number;
  return (
    <div className="flex flex-col gap-5 text-sm">
      <section className="flex flex-col gap-2">
        <h3 className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">Versions</h3>
        {p.versions.length === 0 ? <p className="text-muted-foreground">No version yet.</p> : (
          <ol className="flex flex-col gap-1">
            {p.versions.map((v) => (
              <li key={v.number} className="flex flex-wrap items-baseline gap-x-3">
                <Link className="font-medium text-primary hover:underline"
                      to={v.number === latest ? `/proposals/${p.code}` : `/proposals/${p.code}?version=${v.number}`}>
                  {`Version ${v.number}`}
                </Link>
                <span>{versionReasonLabel(v.reason)}</span>
                {v.reason_comment && <span className="text-muted-foreground">“{v.reason_comment}”</span>}
                <span className="text-xs text-muted-foreground">{new Date(v.created_at).toLocaleString()}</span>
              </li>
            ))}
          </ol>
        )}
      </section>
      <section className="flex flex-col gap-2">
        <h3 className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">Decisions</h3>
        {p.decisions.length === 0 ? <p className="text-muted-foreground">No decision yet.</p> : (
          <ol className="flex flex-col gap-1">
            {p.decisions.map((d, i) => (
              <li key={i} className="flex flex-wrap items-baseline gap-x-3">
                <span className="font-medium">
                  {decisionLabel(d.action, d.reason, d.automatic)}
                </span>
                {d.place && <span className="font-mono text-xs">{d.place}</span>}
                {d.comment && <span className="text-muted-foreground">“{d.comment}”</span>}
                <span className="text-xs text-muted-foreground">{new Date(d.decided_at).toLocaleString()}</span>
              </li>
            ))}
          </ol>
        )}
      </section>
      {p.written && (
        <p>
          Written in commit <SourceLink href={p.written.commit_link} className="font-mono">{p.written.commit.slice(0, 7)}</SourceLink>
          <span className="text-muted-foreground">{` on ${new Date(p.written.written_at).toLocaleString()}`}</span>
        </p>
      )}
    </div>
  );
}

export default function ProposalDetail() {
  const { id = "" } = useParams();
  const [search] = useSearchParams();
  const requested = search.get("version");
  const queryKey = ["proposal", id, requested];
  const proposal = useQuery({
    queryKey,
    queryFn: () => getProposal(id, requested),
    refetchInterval: (query) => (requested === null ? refetchInterval(query.state.data) : false),
  });
  const queryClient = useQueryClient();
  const [view, setView] = useState<DiffView>(rememberedView);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState("sections");

  async function act<T>(action: () => Promise<T>, done: (result: T) => void | Promise<void>): Promise<void> {
    setBusy(true);
    setProblem(null);
    try {
      await done(await action());
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 422)) setProblem(error instanceof Error ? error.message : String(error));
      throw error;
    } finally {
      setBusy(false);
    }
  }

  const show = (detail: Detail) => { queryClient.setQueryData(queryKey, detail); };
  const reload = async () => {
    await proposal.refetch();
    setProblem(null);
  };

  function choose(next: DiffView) {
    setView(next);
    try {
      localStorage.setItem(DIFF_VIEW_KEY, next);
    } catch {
      // the choice holds until the page is closed
    }
  }

  if (proposal.isError) return <p role="alert" className="text-sm text-destructive">{proposal.error.message}</p>;
  if (!proposal.data) return <p className="text-sm text-muted-foreground">Loading…</p>;
  const p = proposal.data;
  const latest = p.versions.at(-1)?.number;
  const earlier = p.version !== null && latest !== undefined && p.version.number !== latest;
  const document = `${p.target}:${p.document_path}`;
  const current = requested === null;
  const reviewable = current && p.state === "ready_for_review";
  const failed = p.state === "apply_failed" || (p.state === "draft" && !!p.failure_reason);
  const onSave = reviewable
    ? (sectionId: string) => (text: string | null) => act(() => editSection(p.code, sectionId, p.revision, text), show)
    : undefined;
  const edited = p.sections.filter((s) => !s.no_edit_needed && !s.excluded_reason).length;
  const whyNoAccept = current && !p.failure_reason ? noAcceptReason(p.state, p.replay) : null;

  return (
    <div className="flex flex-col gap-6">
      <div className="sticky top-0 z-20 -mx-4 lg:top-12 flex flex-wrap items-center gap-3 border-b bg-background/85 px-4 py-3 backdrop-blur-md sm:-mx-6 sm:px-6">
        <h1 className="text-2xl font-semibold tracking-tight">{p.code}</h1>
        <Badge variant={p.failure_reason ? "destructive" : "secondary"}>{proposalStateLabel(p.state, p.failure_reason)}</Badge>
        {p.replay && <Badge variant="outline">Replay</Badge>}
        {current && refetchInterval(p) !== false && (
          <span role="status" className="flex items-center gap-1 text-xs text-muted-foreground">
            <RefreshCw aria-hidden className="size-3 animate-spin" /> {UPDATING_LABEL}
          </span>
        )}
        {current && (
          <div className="ml-auto">
            <ProposalActions
              document={document}
              canAccept={reviewable && !p.replay}
              canReject={p.state === "ready_for_review" || p.state === "needs_context"}
              canRetry={failed && p.failure_kind !== "by_hand" && !(p.state === "apply_failed" && p.replay)}
              canCancel={failed}
              canReprocess={p.state === "outdated" && !p.reprocessed}
              canRequestNewVersion={reviewable && !p.replay}
              requestedComment={p.requested_comment}
              cancelReason={p.state === "apply_failed" ? "could_not_be_written" : "could_not_be_prepared"}
              busy={busy}
              onAccept={() => act(() => acceptProposal(p.code, p.revision), () => proposal.refetch().then(() => undefined))}
              onReject={(rejection) => act(() => rejectProposal(p.code, p.revision, rejection), show)}
              onRetry={() => act(() => retryProposal(p.code, p.revision), () => proposal.refetch().then(() => undefined))}
              onCancel={() => act(() => cancelProposal(p.code, p.revision), show)}
              onReprocess={() => act(() => reprocessProposal(p.code, p.revision), () => proposal.refetch().then(() => undefined))}
              onNewVersion={(comment) => act(() => requestNewVersion(p.code, p.revision, comment),
                                             () => proposal.refetch().then(() => undefined))}
            />
          </div>
        )}
        {whyNoAccept && (
          <p role="note" aria-label={NO_ACCEPT_LABEL} className="basis-full text-sm text-muted-foreground">{whyNoAccept}</p>
        )}
      </div>

      <section className="flex flex-col gap-4 rounded-xl border bg-card p-5 shadow-xs">
        <SourceLink href={p.document_link} className="w-fit font-mono text-sm">{document}</SourceLink>
        {p.written && (
          <p className="text-sm">
            Written in commit <SourceLink href={p.written.commit_link} className="font-mono">{p.written.commit.slice(0, 7)}</SourceLink>
          </p>
        )}
        {p.failure_reason && <p className="text-sm text-destructive">{p.failure_reason}</p>}
        {earlier && (
          <p className="rounded-lg border border-amber-500/50 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
            You are looking at an earlier version; it cannot be changed. <Link className="underline" to={`/proposals/${p.code}`}>Show the current version</Link>
          </p>
        )}
        <dl className="grid grid-cols-1 gap-4 border-t pt-4 sm:grid-cols-3">
          <Fact label="Team">{p.owner_team ?? "not routed yet"}</Fact>
          <Fact label="Revision">{`Revision ${p.revision}`}</Fact>
          <Fact label="Version">
            {p.version
              ? <>{`Version ${p.version.number} of ${p.versions.length}: ${versionReasonLabel(p.version.reason)}`}
                  {p.version.reason_comment && <span className="text-muted-foreground"> “{p.version.reason_comment}”</span>}</>
              : "No version yet"}
          </Fact>
          <Fact label="Based on">
            {p.changes.map((c) => (
              <Link key={c.id} className="mr-2 text-primary hover:underline" to={`/changes/${c.code}`}>{c.repository} {c.code}</Link>
            ))}
          </Fact>
          {p.supersedes.length > 0 && (
            <Fact label="Supersedes">
              {p.supersedes.map((s) => <Link key={s} className="mr-2 text-primary hover:underline" to={`/proposals/${s}`}>{s}</Link>)}
            </Fact>
          )}
          {p.superseded_by && (
            <Fact label={p.state === "outdated" ? PROCESSED_AGAIN_AS_LABEL : "Superseded by"}>
              <Link className="text-primary hover:underline" to={`/proposals/${p.superseded_by}`}>{p.superseded_by}</Link>
            </Fact>
          )}
        </dl>
      </section>

      {p.process && (
        <section aria-label="Workflow" className="rounded-xl border bg-card p-5 shadow-xs">
          <WorkflowLine process={p.process} highlight={p.id}
                        changeLink={p.process.change_code ? `/changes/${p.process.change_code}` : undefined} />
        </section>
      )}

      {problem && (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border border-destructive/50 bg-card px-3 py-2 text-sm text-destructive">
          <span>{problem}</span>
          <Button size="sm" variant="outline" onClick={reload}>Reload</Button>
        </div>
      )}

      {p.questions.length > 0 && (
        <ModelQuestions
          key={p.revision}
          questions={p.questions}
          busy={busy}
          onAnswer={current && p.state === "needs_context" && !p.replay
            ? (answers) => act(() => answerProposal(p.code, p.revision, answers), () => proposal.refetch().then(() => undefined))
            : undefined}
        />
      )}

      <Tabs value={tab} onValueChange={setTab} className="rounded-xl border bg-card p-5 shadow-xs">
        <TabsList>
          <TabsTrigger value="sections">{`Sections (${edited})`}</TabsTrigger>
          <TabsTrigger value="history">History</TabsTrigger>
          <TabsTrigger value="jobs">Jobs</TabsTrigger>
        </TabsList>
        <TabsContent value="sections" className="flex flex-col gap-4">
          {p.sections.length === 0 ? <p className="text-sm text-muted-foreground">No sections yet.</p> : (
            <>
              <div role="group" aria-label="Difference view" className="flex gap-1 self-end">
                {(["inline", "side-by-side"] as const).map((v) => (
                  <button key={v} type="button" aria-pressed={view === v} onClick={() => choose(v)}
                          className={cn("rounded-full border px-3 py-1 text-xs",
                                        view === v ? "border-primary bg-primary text-primary-foreground" : "bg-card hover:bg-accent")}>
                    {v === "inline" ? "One text" : "Side by side"}
                  </button>
                ))}
              </div>
              {p.sections.map((s) => <SectionCard key={s.section_id} section={s} view={view} onSave={onSave?.(s.section_id)} />)}
            </>
          )}
          {p.hints.length > 0 && (
            <section aria-label="Hints" className="flex flex-col gap-2 rounded-xl border border-dashed p-4">
              <h2 className="text-xs font-semibold tracking-widest text-gold uppercase">Hints</h2>
              <p className="text-sm text-muted-foreground">Other sections of the document that the change may also affect.</p>
              <ul className="flex flex-col gap-1 text-sm">
                {p.hints.map((h) => (
                  <li key={h.id}>
                    <span className="font-medium">{h.section_id.replace(/^#/, "")}</span>: {h.reason}{" "}
                    <span className="text-muted-foreground">({hintOutcomeLabel(h.outcome)}
                      {h.other_proposal && (
                        <>: <Link className="text-primary hover:underline" to={`/proposals/${h.other_proposal}`}>{h.other_proposal}</Link></>
                      )})</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </TabsContent>
        <TabsContent value="history"><History p={p} /></TabsContent>
        <TabsContent value="jobs">
          <JobsTable jobs={p.jobs} requests={p.model_requests} stepOf={stepsOfJobs(p.process)} />
        </TabsContent>
      </Tabs>
    </div>
  );
}
