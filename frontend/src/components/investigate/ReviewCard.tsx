"use client";

import { useState } from "react";
import { Badge, Button, Card, inputCls } from "@/components/ui";
import { fmtClock, pct } from "@/lib/format";
import type { ReviewDecision, ReviewRequest } from "@/lib/types";

const keyOf = (c: { service: string; error_type: string | null }) => `${c.service}|${c.error_type}`;

/** Shown while an agent run is paused: the person approves the proposed cause or picks another one. */
export function ReviewCard({
  review,
  onDecide,
  busy = false,
}: {
  review: ReviewRequest;
  onDecide: (decision: ReviewDecision) => void;
  busy?: boolean;
}) {
  const [choice, setChoice] = useState("");
  const [note, setNote] = useState("");

  const h = review.hypothesis;
  const options = review.candidates.filter((c) => c.error_type);
  const picked = options.find((c) => keyOf(c) === choice);
  const trimmed = note.trim() || undefined;

  return (
    <Card className="animate-fade-in border-amber-300 dark:border-amber-700">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-semibold">Your review is needed</h3>
        <Badge tone="amber">Paused</Badge>
      </div>

      {review.reasons.length > 0 && (
        <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-400">
          {review.reasons.map((r, i) => (
            <li key={i}>{r}</li>
          ))}
        </ul>
      )}

      <p className="mt-3 text-xs uppercase tracking-wide text-slate-500">Proposed root cause</p>
      <p className="text-sm">
        <span className="font-medium">{h.root_cause_service}</span>
        <span className="font-mono text-slate-600 dark:text-slate-400"> / {h.root_cause_error_type}</span>
        {typeof h.confidence === "number" && (
          <>
            {" "}
            <Badge tone="blue">Confidence {pct(h.confidence)}</Badge>
          </>
        )}
      </p>

      {options.length > 0 && (
        <fieldset className="mt-3 space-y-1">
          <legend className="text-sm font-medium">Or choose a different cause</legend>
          {options.map((c) => (
            <label key={keyOf(c)} className="flex cursor-pointer items-center gap-2 text-sm">
              <input
                type="radio"
                name="review-candidate"
                checked={choice === keyOf(c)}
                onChange={() => setChoice(keyOf(c))}
              />
              <span>
                {c.service} <span className="font-mono text-slate-600 dark:text-slate-400">/ {c.error_type}</span>
              </span>
              <span className="text-xs text-slate-500">
                first seen {fmtClock(c.first_seen)}, {c.occurrences.toLocaleString()} occurrences
              </span>
            </label>
          ))}
        </fieldset>
      )}

      <label className="mt-3 block text-sm font-medium" htmlFor="review-note">
        Note (optional)
      </label>
      <textarea
        id="review-note"
        rows={2}
        className={inputCls}
        value={note}
        onChange={(e) => setNote(e.target.value)}
      />

      <div className="mt-3 flex flex-wrap gap-2">
        <Button type="button" disabled={busy} onClick={() => onDecide({ action: "approve", note: trimmed })}>
          Approve proposed cause
        </Button>
        <Button
          type="button"
          variant="secondary"
          disabled={busy || !picked}
          onClick={() =>
            picked &&
            onDecide({
              action: "override",
              service: picked.service,
              error_type: picked.error_type ?? "",
              note: trimmed,
            })
          }
        >
          Use the selected cause
        </Button>
      </div>
    </Card>
  );
}
