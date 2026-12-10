// The line of the workflow: steps 1-4 of the change, then one row per document for steps 5-10.
import { Check, Clock, Flag, Hand, X } from "lucide-react";
import { Link } from "react-router";
import type { Branch, Process, Status, Step } from "@/api/client";
import {
  NEW_SECTION_LABEL, THIS_PROPOSAL_LABEL, documentSummary, endLabel, stepLabel, stepName, stepSummary,
} from "@/lib/labels";
import { cn } from "@/lib/utils";

const DOT: Record<Status, string> = {
  done: "border-emerald-600 bg-emerald-600 text-white dark:border-emerald-500",
  waiting: "border-sky-600 bg-sky-600 text-white dark:border-sky-400 dark:bg-sky-500",
  failed: "border-red-600 bg-red-600 text-white dark:border-red-500",
  by_hand: "border-orange-500 bg-orange-500 text-white dark:border-orange-400 dark:bg-orange-400 dark:text-orange-950",
  not_yet: "border-dashed border-muted-foreground/50 bg-card",
};

export const TEXT: Record<Status, string> = {
  done: "text-muted-foreground",
  waiting: "text-sky-700 dark:text-sky-300",
  failed: "text-red-700 dark:text-red-300",
  by_hand: "text-orange-700 dark:text-orange-300",
  not_yet: "text-muted-foreground/70",
};

const ICON = { done: Check, waiting: Clock, failed: X, by_hand: Hand, not_yet: null } as const;

export function StatusDot({ status, className }: { status: Status; className?: string }) {
  const Icon = ICON[status];
  return (
    <span aria-hidden className={cn("flex shrink-0 items-center justify-center rounded-full border-2", DOT[status], className)}>
      {Icon && <Icon className="size-3/5" strokeWidth={3} />}
    </span>
  );
}

function branchStatus(branch: Branch): Status {
  const statuses = new Set(branch.steps.map((s) => s.status));
  for (const status of ["failed", "by_hand", "waiting"] as const) if (statuses.has(status)) return status;
  return "done";
}

interface Props {
  process: Process;
  highlight?: string;
  onStep?: (name: string) => void;
  changeLink?: string;
}

function TrunkStep({ step, onStep, changeLink }: { step: Step; onStep?: Props["onStep"]; changeLink?: string }) {
  const content = (
    <>
      <StatusDot status={step.status} className="size-8" />
      <span className="text-sm font-medium">
        <span className="mr-1 text-muted-foreground tabular-nums">{step.step}</span>{stepLabel(step.name)}
      </span>
    </>
  );
  const node = "flex items-center gap-2 rounded-lg px-2 py-1 text-left lg:flex-col lg:text-center";
  const summary = stepSummary(step);
  return (
    <li aria-label={stepName(step)}
        className="relative flex flex-1 flex-col gap-1 lg:items-center lg:after:absolute lg:after:top-[1.3rem] lg:after:left-[calc(50%+1.25rem)] lg:after:h-0.5 lg:after:w-[calc(100%-2.5rem)] lg:after:bg-border lg:last:after:hidden">
      {changeLink ? (
        <Link to={changeLink} className={cn(node, "hover:bg-accent")}>{content}</Link>
      ) : onStep && step.status !== "not_yet" ? (
        <button type="button" onClick={() => onStep(step.name)}
                className={cn(node, "hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none")}>
          {content}
        </button>
      ) : (
        <span className={node}>{content}</span>
      )}
      {summary && <span className={cn("pl-12 text-xs break-words lg:max-w-40 lg:pl-0 lg:text-center", TEXT[step.status])}>{summary}</span>}
    </li>
  );
}

function DocumentRow({ branch, highlight }: { branch: Branch; highlight?: string }) {
  const document = `${branch.target}:${branch.document_path}`;
  const own = highlight !== undefined && branch.proposal_id === highlight;
  const status = branchStatus(branch);
  return (
    <li aria-label={document} aria-current={own ? "true" : undefined}
        className={cn("flex flex-col gap-2 rounded-xl border px-3 py-2 sm:flex-row sm:items-center sm:gap-4",
                      own ? "border-primary bg-primary/5 ring-1 ring-primary/40" : "bg-card/60",
                      highlight !== undefined && !own && "opacity-60")}>
      <ol aria-label={document} className="flex shrink-0 items-center gap-1.5">
        {branch.steps.map((s) => (
          <li key={s.step} aria-label={stepName(s)} title={`${s.step} ${stepLabel(s.name)}`}>
            <StatusDot status={s.status} className="size-5" />
          </li>
        ))}
      </ol>
      <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="font-mono text-sm [overflow-wrap:anywhere]">{document}</span>
        {branch.new_section && <span className="rounded-full bg-muted px-2 text-xs text-muted-foreground">{NEW_SECTION_LABEL}</span>}
        {branch.proposal_code && (
          <Link to={`/proposals/${branch.proposal_code}`} className="text-sm text-primary hover:underline">
            {branch.proposal_code}
          </Link>
        )}
        {own && <span className="text-xs font-medium text-primary">{THIS_PROPOSAL_LABEL}</span>}
      </span>
      <span className={cn("text-sm sm:max-w-[45%] sm:text-right", branch.end && status === "done" ? "text-muted-foreground" : TEXT[status])}>
        {documentSummary(branch)}
        {branch.superseded_by != null && (
          <> by <Link to={`/proposals/${branch.superseded_by}`} className="text-primary hover:underline">{branch.superseded_by}</Link></>
        )}
      </span>
    </li>
  );
}

export default function WorkflowLine({ process, highlight, onStep, changeLink }: Props) {
  return (
    <div className="flex flex-col gap-4">
      <ol aria-label="Change" className="flex flex-col gap-2 lg:flex-row lg:items-start lg:gap-0">
        {process.trunk.map((s) => <TrunkStep key={s.step} step={s} onStep={onStep} changeLink={changeLink} />)}
      </ol>
      {process.end && (
        <p className="flex items-center gap-2 text-sm">
          <Flag aria-hidden className="size-4 text-gold" />
          <span className="font-medium">{endLabel(process.end)}</span>
          {process.end_reason && <span className="text-muted-foreground">{process.end_reason}</span>}
        </p>
      )}
      {process.branches.length > 0 && (
        <section className="flex flex-col gap-2 border-l-2 border-gold/40 pl-3 lg:ml-[12.5%]">
          <h3 className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
            Steps 5-10 for each document ({process.branches.length})
          </h3>
          <ul aria-label="Documents" className="flex flex-col gap-2">
            {process.branches.map((b) => (
              <DocumentRow key={`${b.target}:${b.document_path}`} branch={b} highlight={highlight} />
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
