"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { AgentTrace } from "@/components/investigate/AgentTrace";
import { InvestigateForm } from "@/components/investigate/InvestigateForm";
import type {
  FormValues,
  Mode,
} from "@/components/investigate/InvestigateForm";
import { Progress } from "@/components/investigate/Progress";
import { ResultView } from "@/components/investigate/ResultView";
import { ReviewCard } from "@/components/investigate/ReviewCard";
import { ErrorBanner } from "@/components/ui";
import { ApiError, getInvestigation } from "@/lib/api";
import { fromInputValue, inputFromTs, msToTs, tsToMs } from "@/lib/format";
import { useInvestigate, useMeta, useOverview } from "@/lib/hooks";
import { useAgentInvestigation } from "@/lib/use-agent-investigation";
import { useUrlState } from "@/lib/use-url-state";

function InvestigateInner() {
  const { get, set } = useUrlState();
  const meta = useMeta();
  const m = meta.data;
  const mutation = useInvestigate();
  const agent = useAgentInvestigation();

  const [mode, setMode] = useState<Mode>(
    get("mode") === "agent" || get("investigation") ? "agent" : "pipeline",
  );
  const status = agent.run.status;
  const agentRunning = status === "running";
  const pending = mode === "agent" ? agentRunning : mutation.isPending;

  const [values, setValues] = useState<FormValues>({
    description: get("description"),
    start: get("start"),
    end: get("end"),
  });
  const [clientErrors, setClientErrors] = useState<Record<string, string>>({});

  // fill empty dates with the full data range once it is known
  const lo = m?.min_ts ?? null;
  const hi = m?.max_ts ?? null;
  useEffect(() => {
    if (lo && hi) {
      setValues((v) => ({
        ...v,
        start: v.start || inputFromTs(lo),
        end: v.end || inputFromTs(hi, true),
      }));
    }
  }, [lo, hi]);

  // the full-range overview is only needed for the "Around peak" preset
  const fullStart = lo ? fromInputValue(inputFromTs(lo)) : "";
  const fullEnd = hi ? fromInputValue(inputFromTs(hi, true)) : "";
  const full = useOverview(
    { start: fullStart, end: fullEnd },
    Boolean(lo && hi),
  );

  function aroundPeak() {
    const points = full.data?.points ?? [];
    if (points.length === 0) return;
    let best = points[0];
    for (const p of points)
      if (p.errors + p.warns > best.errors + best.warns) best = p;
    const ms = tsToMs(best.ts);
    setValues((v) => ({
      ...v,
      start: inputFromTs(msToTs(ms - 30 * 60000)),
      end: inputFromTs(msToTs(ms + 30 * 60000), true),
    }));
  }

  function validate(v: FormValues) {
    const errs: Record<string, string> = {};
    if (!v.description.trim()) errs.description = "Describe the incident.";
    if (!v.start) errs.start = "Required.";
    if (!v.end) errs.end = "Required.";
    if (v.start && v.end && fromInputValue(v.end) <= fromInputValue(v.start))
      errs.end = "End must be after start.";
    return errs;
  }

  function changeMode(next: Mode) {
    setMode(next);
    set({ mode: next === "agent" ? "agent" : null, investigation: null });
  }

  function run() {
    const errs = validate(values);
    setClientErrors(errs);
    if (Object.keys(errs).length > 0) return;
    const body = {
      description: values.description.trim(),
      start: fromInputValue(values.start),
      end: fromInputValue(values.end),
    };
    set({
      description: values.description,
      start: values.start,
      end: values.end,
      run: null,
      mode: mode === "agent" ? "agent" : null,
      investigation: null,
    });
    if (mode === "agent") agent.start(body);
    else mutation.mutate(body);
  }

  // a shared link with run=1 starts the investigation by itself
  const autoRan = useRef(false);
  useEffect(() => {
    if (autoRan.current) return;
    if (
      get("run") === "1" &&
      values.description &&
      values.start &&
      values.end
    ) {
      autoRan.current = true;
      run();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // a link with investigation=<id> reopens a stored agent run
  const replayed = useRef(false);
  useEffect(() => {
    const id = get("investigation");
    if (!id || replayed.current) return;
    replayed.current = true;
    agent.beginLoad();
    getInvestigation(id).then(agent.load).catch(agent.fail);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // once an agent run has finished, put its id in the URL so the page can be reloaded or shared
  const doneId = status === "done" ? agent.run.investigationId : null;
  useEffect(() => {
    if (doneId && get("investigation") !== doneId)
      set({ investigation: doneId });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doneId]);

  const error =
    mode === "agent"
      ? status === "error"
        ? agent.run.error
        : null
      : mutation.isError
        ? mutation.error
        : null;
  const serverFields = error instanceof ApiError ? error.fieldErrors : {};
  const errors = { ...serverFields, ...clientErrors };
  const showBanner = Boolean(error) && Object.keys(serverFields).length === 0;

  return (
    <div className="animate-fade-in space-y-5">
      <div>
        <h1 className="text-2xl font-semibold">Investigate an incident</h1>
        <p className="text-sm text-slate-600 dark:text-slate-400">
          Describe what happened and pick a time range. The system finds the
          anomalous period, gathers evidence, proposes a root cause and checks
          it against the logs.
        </p>
      </div>

      <InvestigateForm
        values={values}
        onChange={(next) => {
          setValues(next);
          setClientErrors({});
        }}
        onSubmit={run}
        pending={pending}
        errors={errors}
        mode={mode}
        onModeChange={changeMode}
        onCancel={mode === "agent" && agentRunning ? agent.cancel : undefined}
        presets={[
          {
            label: "Full data range",
            disabled: !lo || !hi,
            onClick: () =>
              lo &&
              hi &&
              setValues((v) => ({
                ...v,
                start: inputFromTs(lo),
                end: inputFromTs(hi, true),
              })),
          },
          {
            label: "Around the peak",
            disabled: !full.data,
            onClick: aroundPeak,
          },
        ]}
      />

      {showBanner && <ErrorBanner error={error} />}

      {mode === "pipeline" && mutation.isPending && <Progress />}
      {mode === "pipeline" && mutation.data && !mutation.isPending && (
        <>
          <p className="text-xs text-slate-500">
            Re-running the same investigation can give a slightly different
            model answer.
          </p>
          <ResultView result={mutation.data} />
        </>
      )}

      {mode === "agent" && status === "loading" && (
        <p className="text-sm text-slate-500" aria-live="polite">
          Loading the stored investigation...
        </p>
      )}
      {mode === "agent" && (
        <AgentTrace
          steps={agent.run.steps}
          running={agentRunning}
          waiting={status === "review"}
        />
      )}
      {mode === "agent" && status === "review" && agent.run.review && (
        <ReviewCard review={agent.run.review} onDecide={agent.resume} />
      )}
      {mode === "agent" && status === "stopped" && (
        <p className="text-sm text-slate-600 dark:text-slate-400">
          Stopped. The server may still finish this run in the background.
        </p>
      )}
      {mode === "agent" && agent.run.result && !agentRunning && (
        <ResultView result={agent.run.result} />
      )}
    </div>
  );
}

export default function InvestigatePage() {
  return (
    <Suspense fallback={null}>
      <InvestigateInner />
    </Suspense>
  );
}
