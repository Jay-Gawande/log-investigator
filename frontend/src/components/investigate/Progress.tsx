"use client";

import { useEffect, useState } from "react";
import { Card, Skeleton } from "@/components/ui";

const STAGES = [
  "Detecting the anomalous period...",
  "Collecting evidence from the logs...",
  "Asking the model for a hypothesis...",
  "Verifying the hypothesis against the logs...",
];

/** Placeholder shown while the fixed pipeline runs (it has no live steps to show). */
export function Progress() {
  const [stage, setStage] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setStage((s) => Math.min(s + 1, STAGES.length - 1)), 3000);
    return () => clearInterval(id);
  }, []);
  return (
    <Card>
      <p className="mb-3 text-sm font-medium" aria-live="polite">
        {STAGES[stage]}
      </p>
      <div className="space-y-3">
        <Skeleton className="h-24" />
        <Skeleton className="h-48" />
      </div>
    </Card>
  );
}
