"use client";

import { Badge, Card, Spinner } from "@/components/ui";
import type { Tone } from "@/components/ui";
import { pct } from "@/lib/format";
import type { AgentStep } from "@/lib/types";

const NODES: Record<string, { label: string; tone: Tone }> = {
  collect: { label: "Collect", tone: "gray" },
  plan: { label: "Plan", tone: "blue" },
  run_tool: { label: "Tool", tone: "teal" },
  propose: { label: "Propose", tone: "blue" },
  verify: { label: "Verify", tone: "amber" },
  revise: { label: "Retry", tone: "amber" },
  fallback: { label: "Fallback", tone: "amber" },
  review: { label: "Review", tone: "amber" },
};

function fmtMs(ms?: number): string {
  if (ms == null) return "";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

function formatArgs(args?: Record<string, unknown>): string {
  return Object.entries(args ?? {})
    .map(([k, v]) => `${k}=${JSON.stringify(v)}`)
    .join(", ");
}

function verificationSummary(v?: AgentStep["verification"]): string {
  if (!v) return "";
  const parts: string[] = [];
  if (v.appeared_first !== undefined) parts.push(v.appeared_first ? "appeared first" : "did not appear first");
  if (typeof v.coverage_of_failing_requests === "number") {
    parts.push(`in ${pct(v.coverage_of_failing_requests)} of failing requests`);
  }
  if (v.reason) parts.push(v.reason);
  return parts.join(" \u00b7 ");
}

function Thought({ text }: { text: string }) {
  const cls = "text-sm text-slate-600 dark:text-slate-400";
  if (text.length <= 160) return <p className={cls}>{text}</p>;
  return (
    <details className={cls}>
      <summary className="cursor-pointer">{text.slice(0, 140)}...</summary>
      <p className="mt-1">{text}</p>
    </details>
  );
}

function Cause({ service, errorType }: { service?: string; errorType?: string }) {
  return (
    <p className="text-sm">
      <span className="font-medium">{service}</span>
      <span className="font-mono text-slate-600 dark:text-slate-400"> / {errorType}</span>
    </p>
  );
}

function StepBody({ step }: { step: AgentStep }) {
  switch (step.node) {
    case "collect":
      return <p className="text-sm">{step.note}</p>;

    case "plan":
      return (
        <>
          <p className="text-sm font-medium">
            {step.action === "finish" ? (
              "Enough evidence, ready to propose a cause"
            ) : (
              <>
                Next: <code className="font-mono">{step.action}</code>
              </>
            )}
          </p>
          {step.thought && <Thought text={step.thought} />}
        </>
      );

    case "run_tool":
      return (
        <>
          <p className="break-all font-mono text-sm">
            {step.tool}({formatArgs(step.args)})
          </p>
          {step.error && <p className="text-sm text-red-700 dark:text-red-300">{step.error}</p>}
          {step.preview && (
            <details className="text-xs">
              <summary className="cursor-pointer text-slate-500">Result preview</summary>
              <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 font-mono dark:bg-slate-950">
                {step.preview}
              </pre>
            </details>
          )}
        </>
      );

    case "propose":
      return (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <Cause service={step.service} errorType={step.error_type} />
            {typeof step.confidence === "number" && <Badge tone="blue">Confidence {pct(step.confidence)}</Badge>}
          </div>
          {step.hypothesis?.explanation && <Thought text={step.hypothesis.explanation} />}
        </>
      );

    case "verify":
      return (
        <>
          <Badge tone={step.verified ? "green" : "red"}>{step.verified ? "Verified" : "Rejected"}</Badge>
          {step.verification && (
            <p className="mt-1 text-xs text-slate-500">{verificationSummary(step.verification)}</p>
          )}
        </>
      );

    case "revise":
      return <p className="text-sm">{step.note}</p>;

    case "fallback":
      return (
        <>
          <p className="text-sm font-medium">Rule-based answer</p>
          {step.hypothesis && (
            <Cause service={step.hypothesis.root_cause_service} errorType={step.hypothesis.root_cause_error_type} />
          )}
          <Badge tone={step.verified ? "green" : "red"}>{step.verified ? "Verified" : "Not verified"}</Badge>
        </>
      );

    case "review":
      return (
        <>
          <p className="text-sm font-medium">
            {step.decision === "override" ? "Changed by a human reviewer" : "Approved by a human reviewer"}
          </p>
          <Cause service={step.service} errorType={step.error_type} />
          {step.note && <Thought text={step.note} />}
        </>
      );

    default:
      return null;
  }
}

export function AgentTrace({
  steps,
  running,
  waiting = false,
}: {
  steps: AgentStep[];
  running: boolean;
  waiting?: boolean;
}) {
  if (steps.length === 0 && !running && !waiting) return null;
  const tools = steps.filter((s) => s.node === "run_tool").length;

  return (
    <Card className="animate-fade-in">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="font-semibold">Agent trace</h3>
        <span className="text-xs text-slate-500">
          {running ? "Live" : waiting ? "Waiting for you" : `${steps.length} steps, ${tools} tool call${tools === 1 ? "" : "s"}`}
        </span>
      </div>
      <ol className="mt-2 divide-y divide-slate-100 dark:divide-slate-800" aria-live="polite">
        {steps.map((step, i) => {
          const meta = NODES[step.node] ?? { label: step.node, tone: "gray" as Tone };
          return (
            <li key={`${step.node}-${i}`} className="flex gap-3 py-3">
              <div className="w-20 shrink-0">
                <Badge tone={meta.tone}>{meta.label}</Badge>
              </div>
              <div className="min-w-0 flex-1 space-y-1">
                <StepBody step={step} />
              </div>
              <span className="shrink-0 text-xs tabular-nums text-slate-500">{fmtMs(step.llm_ms ?? step.tool_ms)}</span>
            </li>
          );
        })}
        {running && (
          <li className="flex items-center gap-2 py-3 text-sm text-slate-500">
            <Spinner /> {steps.length === 0 ? "Starting..." : "Working..."}
          </li>
        )}
        {waiting && <li className="py-3 text-sm text-amber-700 dark:text-amber-300">Paused: waiting for your review.</li>}
      </ol>
    </Card>
  );
}
