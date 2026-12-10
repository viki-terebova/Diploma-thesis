// The overview: what waits for a person, what runs, what is done, and the retry of what failed.
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, CircleAlert, Clock, Eye, HelpCircle, RefreshCw, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import {
  getOverview, getRepositories, getTeams, retryCard, type Card, type Overview as Data, type OverviewFilters,
} from "@/api/client";
import { Button } from "@/components/ui/button";
import { StatusDot, TEXT } from "@/components/WorkflowLine";
import {
  QUESTION_LABEL, RETRY_LABEL, UPDATING_LABEL, activityText, cardKindLabel, changeOutcomeLabel, proposalStateLabel,
  reasonKindLabel, sectionCountLabel,
} from "@/lib/labels";
import { cn } from "@/lib/utils";

export const FILTERS_KEY = "ariadne-overview-filters";
const ACTIVE = ["received", "analysing", "being_written"];

export const NEEDS_YOU = ["needs_action", "to_review"];
const IN_PROGRESS = ["received", "analysing", "being_written"];

export function refetchInterval(data: Data | undefined): number | false {
  return data?.lanes.some((lane) => ACTIVE.includes(lane.name) && lane.cards.length > 0) ? 3000 : false;
}

function remembered(): OverviewFilters {
  try {
    const stored = JSON.parse(localStorage.getItem(FILTERS_KEY) ?? "{}");
    return { team: typeof stored.team === "string" ? stored.team : "", repository: typeof stored.repository === "string" ? stored.repository : "" };
  } catch {
    return { team: "", repository: "" };
  }
}

function remember(filters: OverviewFilters): void {
  try {
    localStorage.setItem(FILTERS_KEY, JSON.stringify(filters));
  } catch {
    // the choice holds until the page is closed
  }
}

const FIELD = "h-9 rounded-lg border border-input bg-card px-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50";

interface Row {
  lane: string;
  card: Card;
}

function rowsOf(data: Data, lanes: string[]): Row[] {
  return lanes.flatMap((name) => (data.lanes.find((l) => l.name === name)?.cards ?? []).map((card) => ({ lane: name, card })));
}

function target(card: Card): string | null {
  if (card.kind === "proposal") return `/proposals/${card.code}`;
  if (card.kind === "change") return `/changes/${card.code}`;
  if (card.change_code) return `/changes/${card.change_code}`;
  return null;
}

function title(card: Card): string {
  if (card.kind === "document") return `${card.target}:${card.document_path}`;
  return card.code ?? cardKindLabel(card.kind);
}

function Marker({ lane, card }: Row) {
  if (card.reason_kind) return <StatusDot status={card.reason_kind === "by_hand" ? "by_hand" : "failed"} className="size-5" />;
  if (lane === "to_review") {
    const Icon = card.state === "needs_context" ? HelpCircle : Eye;
    return (
      <span aria-hidden className="flex size-5 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground">
        <Icon className="size-3" strokeWidth={2.5} />
      </span>
    );
  }
  return <StatusDot status={lane === "done" ? "done" : "waiting"} className="size-5" />;
}

function Status({ lane, card }: Row) {
  if (card.reason_kind) {
    const status = card.reason_kind === "by_hand" ? "by_hand" : "failed";
    return (
      <span className={TEXT[status]}>
        <span className="font-medium">{reasonKindLabel(card.reason_kind)}</span>{card.reason && `: ${card.reason}`}
      </span>
    );
  }
  if (card.activity) return <span className={TEXT.waiting}>{activityText(card.activity)}</span>;
  if (card.state === "needs_context") return <span className="font-medium text-primary">{QUESTION_LABEL}</span>;
  if (card.kind === "proposal" && card.state) {
    return <span className={lane === "to_review" ? "font-medium text-primary" : undefined}>{proposalStateLabel(card.state)}</span>;
  }
  if (card.kind === "change" && card.state) return <span>{changeOutcomeLabel(card.state)}</span>;
  if (lane === "received") return <span className={TEXT.waiting}>Received</span>;
  return null;
}

interface Retry {
  onRetry: (card: Card) => void;
  busy: boolean;
}

function RowView({ onRetry, busy, ...row }: Row & Retry) {
  const { card } = row;
  const href = target(card);
  const name = title(card);
  const subtitle = card.kind === "proposal" ? `${card.target}:${card.document_path}` : card.title;
  const facts = [
    card.repository,
    card.team,
    card.kind !== "change" ? card.change_code : null,
    card.section_count ? sectionCountLabel(card.section_count) : null,
  ].filter(Boolean);
  return (
    <li className="flex gap-3 px-4 py-3 text-sm">
      <span className="pt-0.5"><Marker {...row} /></span>
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <div className="flex items-baseline gap-3">
          {href ? <Link to={href} className="shrink-0 font-semibold text-foreground underline-offset-4 hover:underline hover:decoration-gold">{name}</Link>
            : <span className="min-w-0 font-medium [overflow-wrap:anywhere]">{name}</span>}
          {subtitle && <span title={subtitle} className={cn("min-w-0 flex-1 truncate text-muted-foreground", card.kind === "proposal" && "font-mono text-xs")}>{subtitle}</span>}
          <time className="ml-auto shrink-0 text-xs whitespace-nowrap text-muted-foreground" dateTime={card.time}>
            {new Date(card.time).toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" })}
          </time>
        </div>
        <div className="text-xs"><Status {...row} /></div>
        {facts.length > 0 && (
          <div className="flex flex-wrap gap-x-2 text-xs text-muted-foreground">
            {facts.map((fact) => <span key={fact as string} className="before:mr-2 before:content-['·'] first:before:hidden">{fact}</span>)}
          </div>
        )}
      </div>
      {card.reason_kind === "failed" && card.retryable && (
        <Button size="sm" variant="outline" className="self-center" disabled={busy} onClick={() => onRetry(card)}>
          {RETRY_LABEL}
        </Button>
      )}
    </li>
  );
}

function Rows({ rows, empty, ...retry }: { rows: Row[]; empty: string } & Retry) {
  if (rows.length === 0) return <p className="px-4 py-6 text-sm text-muted-foreground">{empty}</p>;
  return <ul className="divide-y">{rows.map((row) => <RowView key={`${row.card.kind}-${row.card.id}`} {...row} {...retry} />)}</ul>;
}

const COUNT = "rounded-full border px-2 text-xs font-medium tabular-nums text-muted-foreground";
const BOX = "flex flex-col overflow-hidden rounded-xl border bg-card shadow-xs";

function Group({ label, icon: Icon, rows, empty, ...retry }: { label: string; icon: LucideIcon; rows: Row[]; empty: string } & Retry) {
  return (
    <section aria-label={`${label} (${rows.length})`} className={cn(BOX, "min-w-0")}>
      <h2 className="flex items-center gap-2.5 border-b px-4 py-3 text-sm font-semibold">
        <span aria-hidden className="flex size-7 items-center justify-center rounded-lg border text-muted-foreground">
          <Icon className="size-3.5" />
        </span>
        {label}
        <span className={COUNT}>{rows.length}</span>
      </h2>
      <Rows rows={rows} empty={empty} {...retry} />
    </section>
  );
}

function Summary({ data }: { data: Data }) {
  const count = (lanes: string[]) => rowsOf(data, lanes).length;
  const items = [
    { label: "Needs you", value: count(NEEDS_YOU), signature: true },
    { label: "To review", value: count(["to_review"]) },
    { label: "In progress", value: count(IN_PROGRESS) },
    { label: "Done, last 7 days", value: count(["done"]) },
  ];
  return (
    <dl role="group" aria-label="Summary" className={cn(BOX, "grid grid-cols-2 lg:grid-cols-4")}>
      {items.map((item) => (
        <div key={item.label} className="flex flex-col gap-1.5 border-b border-l px-5 py-4 [&:nth-child(-n+2)]:border-t-0 lg:border-b-0 [&:nth-child(2n+1)]:border-l-0 lg:[&:nth-child(2n+1)]:border-l lg:first:border-l-0">
          <dt className="text-sm text-muted-foreground">{item.label}</dt>
          <dd className={cn("text-3xl font-semibold tracking-tight tabular-nums", item.signature && item.value > 0 && "text-gold")}>{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Done({ rows, ...retry }: { rows: Row[] } & Retry) {
  const label = "Done in the last 7 days";
  return (
    <section aria-label={`${label} (${rows.length})`} className="flex min-w-0 flex-col gap-2 lg:col-span-2">
      <details className={cn(BOX, "group")}>
        <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-3 text-sm font-semibold hover:bg-accent/40 [&::-webkit-details-marker]:hidden">
          <ChevronRight aria-hidden className="size-4 text-muted-foreground transition-transform group-open:rotate-90" />
          {label}
          <span className={COUNT}>{rows.length}</span>
        </summary>
        <div className="border-t"><Rows rows={rows} empty="Nothing was finished in these days." {...retry} /></div>
      </details>
      <p className="px-1 text-xs text-muted-foreground">
        Older: <Link to="/changes" className="text-primary hover:underline">Changes</Link>
        {" · "}<Link to="/proposals?state=closed" className="text-primary hover:underline">Proposals</Link>
      </p>
    </section>
  );
}

export default function Overview() {
  const [filters, setFilters] = useState<OverviewFilters>(remembered);
  const teams = useQuery({ queryKey: ["teams"], queryFn: getTeams });
  const repositories = useQuery({ queryKey: ["repositories"], queryFn: getRepositories });
  const overview = useQuery({
    queryKey: ["overview", filters],
    queryFn: () => getOverview(filters),
    refetchInterval: (query) => refetchInterval(query.state.data),
  });

  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function choose(next: Partial<OverviewFilters>) {
    const merged = { ...filters, ...next };
    remember(merged);
    setFilters(merged);
  }

  async function retry(card: Card) {
    setBusy(true);
    setProblem(null);
    try {
      await retryCard(card);
      await overview.refetch();
    } catch (error) {
      setProblem(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  }
  const actions = { onRetry: retry, busy };

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h1 className="text-3xl font-semibold tracking-tight">Overview</h1>
          <p className="text-sm text-muted-foreground">What waits for you, what runs, and what is done.</p>
        </div>
        <div className="flex flex-wrap items-center gap-4 text-sm text-muted-foreground">
          {refetchInterval(overview.data) !== false && (
            <span role="status" className="flex items-center gap-1 text-xs"><RefreshCw aria-hidden className="size-3 animate-spin" /> {UPDATING_LABEL}</span>
          )}
          <label className="flex items-center gap-2">
            Team
            <select className={FIELD} value={filters.team} onChange={(e) => choose({ team: e.target.value })}>
              <option value="">All teams</option>
              {(teams.data ?? []).map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-2">
            Repository
            <select className={FIELD} value={filters.repository} onChange={(e) => choose({ repository: e.target.value })}>
              <option value="">All repositories</option>
              {(repositories.data ?? []).map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </label>
        </div>
      </div>
      {overview.isError && <p role="alert" className="text-sm text-destructive">{overview.error.message}</p>}
      {problem && (
        <div role="alert" className="rounded-lg border border-destructive/50 bg-card px-3 py-2 text-sm text-destructive">{problem}</div>
      )}
      {overview.data && (
        <>
          <Summary data={overview.data} />
          <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[3fr_2fr]">
            <Group label="Needs you" icon={CircleAlert} rows={rowsOf(overview.data, NEEDS_YOU)} empty="Nothing waits for you." {...actions} />
            <Group label="In progress" icon={Clock} rows={rowsOf(overview.data, IN_PROGRESS)} empty="Nothing is running." {...actions} />
            <Done rows={rowsOf(overview.data, ["done"])} {...actions} />
          </div>
        </>
      )}
    </div>
  );
}
