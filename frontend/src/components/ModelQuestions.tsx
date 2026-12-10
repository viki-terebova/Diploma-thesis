// The questions of the model on the detail of a proposal, with the reviewer's answers.
import { useState } from "react";
import type { Answer, ProposalDetail } from "@/api/client";
import { Button } from "@/components/ui/button";
import { ANSWERS_LABEL, SECRET_WARNING, SEND_ANSWERS_LABEL } from "@/lib/labels";

const FIELD = "w-full rounded-lg border border-input bg-background/60 p-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50";

type Props = {
  questions: ProposalDetail["questions"];
  busy: boolean;
  onAnswer?: (answers: Answer[]) => Promise<void>;
};

export default function ModelQuestions({ questions, busy, onAnswer }: Props) {
  const [texts, setTexts] = useState<Record<string, string>>(
    () => Object.fromEntries(questions.map((q) => [q.id, q.answer ?? ""])),
  );
  const complete = questions.every((q) => (texts[q.id] ?? "").trim() !== "");

  async function send() {
    if (!onAnswer) return;
    try {
      await onAnswer(questions.map((q) => ({ question_id: q.id, text: texts[q.id] })));
    } catch {
      // the page shows the problem
    }
  }

  return (
    <section aria-label="Questions of the model" className="flex flex-col gap-2 rounded-xl border border-sky-500/50 bg-card p-5">
      <h2 className="text-xs font-semibold tracking-widest text-gold uppercase">Questions of the model</h2>
      {onAnswer ? (
        <form aria-label={ANSWERS_LABEL} className="flex flex-col gap-3 text-sm"
              onSubmit={(e) => { e.preventDefault(); void send(); }}>
          {questions.map((q) => (
            <label key={q.id} className="flex flex-col gap-1">
              <span>{q.text}</span>
              <textarea className={FIELD} rows={2} value={texts[q.id] ?? ""}
                        onChange={(e) => setTexts((t) => ({ ...t, [q.id]: e.target.value }))} />
            </label>
          ))}
          <p className="text-xs text-amber-800 dark:text-amber-300">{SECRET_WARNING}</p>
          <Button type="submit" size="sm" className="self-start" disabled={busy || !complete}>{SEND_ANSWERS_LABEL}</Button>
        </form>
      ) : (
        <ul className="list-disc pl-5 text-sm">
          {questions.map((q) => <li key={q.id}>{q.text}{q.answer && <span className="text-muted-foreground"> Answer: {q.answer}</span>}</li>)}
        </ul>
      )}
    </section>
  );
}
