// Accepting and rejecting a proposal, requesting a new version of a wrong text, retrying or cancelling one that failed,
// and processing an outdated one again.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { getDocuments, type Rejection } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  CANCEL_LABEL, CONFIRM_CANCEL_LABEL, DOCUMENT_LABEL, FIND_DOCUMENT_LABEL, KEEP_LABEL, NO_DOCUMENT_LABEL, REPROCESS_LABEL,
  RETRY_LABEL, SECRET_WARNING, SEND_WRONG_TEXT_LABEL, WRONG_TEXT_COMMENT_LABEL, WRONG_TEXT_FORM_LABEL, WRONG_TEXT_LABEL,
  cancelQuestion, rejectReasonLabel,
} from "@/lib/labels";

const FIELD = "w-full rounded-lg border border-input bg-background/60 p-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50";

interface Props {
  document: string;
  canAccept: boolean;
  canReject: boolean;
  canRetry?: boolean;
  canCancel?: boolean;
  canReprocess?: boolean;
  canRequestNewVersion?: boolean;
  requestedComment?: string | null;
  cancelReason?: string;
  busy: boolean;
  onAccept: () => Promise<void>;
  onReject: (rejection: Rejection) => Promise<void>;
  onRetry?: () => Promise<void>;
  onCancel?: () => Promise<void>;
  onReprocess?: () => Promise<void>;
  onNewVersion?: (comment: string) => Promise<void>;
}

export default function ProposalActions({
  document, canAccept, canReject, canRetry = false, canCancel = false, canReprocess = false,
  canRequestNewVersion = false, requestedComment = null, cancelReason = "", busy,
  onAccept, onReject, onRetry, onCancel, onReprocess, onNewVersion,
}: Props) {
  const [open, setOpen] = useState<"accept" | "reject" | "wrong" | "cancel" | null>(null);
  const [comment, setComment] = useState("");
  const [reason, setReason] = useState<Rejection["reason"]>("no_documentation_needed");
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<string | null>(null);
  const documents = useQuery({ queryKey: ["documents"], queryFn: getDocuments, enabled: open === "reject" && reason === "wrong_place" });

  const needle = search.trim().toLowerCase();
  const offered = (documents.data ?? []).filter((d) => d !== document && d.toLowerCase().includes(needle));
  const place = picked !== null && offered.includes(picked) ? picked : null;
  const note = comment.trim() ? comment : null;

  function close() {
    setOpen(null);
    setComment("");
    setReason("no_documentation_needed");
    setSearch("");
    setPicked(null);
  }

  async function run(action: () => Promise<void>) {
    try {
      await action();
      close();
    } catch {
      // the page shows the error
    }
  }

  function reject() {
    if (reason === "no_documentation_needed") return run(() => onReject({ reason, comment: note }));
    if (place !== null) return run(() => onReject({ reason, comment: note, place }));
  }

  function askForNewVersion() {
    setComment(requestedComment ?? "");
    setOpen("wrong");
  }

  const wrongText = canRequestNewVersion && onNewVersion !== undefined;
  if (!canAccept && !canReject && !canRetry && !canCancel && !canReprocess && !wrongText) return null;
  return (
    <div className="flex flex-col items-end gap-3">
      {open === null && (
        <div className="flex flex-wrap gap-2">
          {canAccept && <Button onClick={() => setOpen("accept")}>Accept</Button>}
          {wrongText && <Button variant="outline" onClick={askForNewVersion}>{WRONG_TEXT_LABEL}</Button>}
          {canReject && <Button variant="outline" onClick={() => setOpen("reject")}>Reject</Button>}
          {canRetry && onRetry && <Button disabled={busy} onClick={() => run(onRetry)}>{RETRY_LABEL}</Button>}
          {canCancel && <Button variant="outline" onClick={() => setOpen("cancel")}>{CANCEL_LABEL}</Button>}
          {canReprocess && onReprocess && <Button disabled={busy} onClick={() => run(onReprocess)}>{REPROCESS_LABEL}</Button>}
        </div>
      )}

      {open === "accept" && (
        <div role="group" aria-label="Confirm acceptance" className="flex flex-col gap-2 rounded-lg border bg-background/60 p-3 text-sm">
          <p>Write the reviewed text of every edited section into <span className="font-mono">{document}</span>?</p>
          <div className="flex gap-2">
            <Button disabled={busy} onClick={() => run(onAccept)}>Accept and write</Button>
            <Button variant="ghost" onClick={() => setOpen(null)}>Cancel</Button>
          </div>
        </div>
      )}

      {open === "cancel" && onCancel && (
        <div role="group" aria-label="Confirm cancelling" className="flex flex-col gap-2 rounded-lg border bg-background/60 p-3 text-sm">
          <p>{cancelQuestion(cancelReason)}</p>
          <div className="flex gap-2">
            <Button variant="destructive" disabled={busy} onClick={() => run(onCancel)}>{CONFIRM_CANCEL_LABEL}</Button>
            <Button variant="ghost" onClick={() => setOpen(null)}>{KEEP_LABEL}</Button>
          </div>
        </div>
      )}

      {open === "wrong" && onNewVersion && (
        <form aria-label={WRONG_TEXT_FORM_LABEL} className="flex w-full max-w-md flex-col gap-3 rounded-lg border bg-background/60 p-3 text-sm"
              onSubmit={(e) => { e.preventDefault(); run(() => onNewVersion(comment)); }}>
          <label className="flex flex-col gap-1">
            {WRONG_TEXT_COMMENT_LABEL}
            <textarea className={FIELD} rows={4} value={comment} onChange={(e) => setComment(e.target.value)} />
          </label>
          <p className="text-xs text-amber-800 dark:text-amber-300">{SECRET_WARNING}</p>
          <div className="flex gap-2">
            <Button type="submit" disabled={busy || !comment.trim()}>{SEND_WRONG_TEXT_LABEL}</Button>
            <Button type="button" variant="ghost" onClick={close}>Cancel</Button>
          </div>
        </form>
      )}

      {open === "reject" && (
        <form aria-label="Reject the proposal" className="flex flex-col gap-3 rounded-lg border bg-background/60 p-3 text-sm"
              onSubmit={(e) => { e.preventDefault(); reject(); }}>
          <fieldset className="flex flex-col gap-1">
            <legend className="mb-1 font-medium">Reason</legend>
            {(["no_documentation_needed", "wrong_place"] as const).map((value) => (
              <label key={value} className="flex items-center gap-2">
                <input type="radio" name="reason" value={value} checked={reason === value} onChange={() => setReason(value)} />
                {rejectReasonLabel(value)}
              </label>
            ))}
          </fieldset>
          {reason === "wrong_place" && (
            <div className="flex flex-col gap-2">
              <label className="flex flex-col gap-1">
                {FIND_DOCUMENT_LABEL}
                <input type="search" className={FIELD} value={search} onChange={(e) => setSearch(e.target.value)} />
              </label>
              {documents.isError && <p className="text-xs text-destructive">{documents.error.message}</p>}
              {documents.isPending && <p className="text-xs text-muted-foreground">Loading…</p>}
              {documents.data && (
                <fieldset className="flex max-h-48 flex-col gap-1 overflow-y-auto">
                  <legend className="mb-1 font-medium">{DOCUMENT_LABEL}</legend>
                  {offered.map((d) => (
                    <label key={d} className="flex items-center gap-2 font-mono text-xs">
                      <input type="radio" name="place" value={d} checked={picked === d} onChange={() => setPicked(d)} />
                      {d}
                    </label>
                  ))}
                  {offered.length === 0 && <p className="text-xs text-muted-foreground">{NO_DOCUMENT_LABEL}</p>}
                </fieldset>
              )}
            </div>
          )}
          <label className="flex flex-col gap-1">
            Comment (optional)
            <textarea className={FIELD} rows={3} value={comment} onChange={(e) => setComment(e.target.value)} />
          </label>
          <p className="text-xs text-amber-800 dark:text-amber-300">{SECRET_WARNING}</p>
          <div className="flex gap-2">
            <Button type="submit" variant="destructive" disabled={busy || (reason === "wrong_place" && place === null)}>Reject</Button>
            <Button type="button" variant="ghost" onClick={close}>Cancel</Button>
          </div>
        </form>
      )}
    </div>
  );
}
