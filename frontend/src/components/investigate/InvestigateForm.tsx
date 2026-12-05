"use client";

import { Button, Card, Field, Spinner, inputCls } from "@/components/ui";

export type FormValues = { description: string; start: string; end: string };
export type Mode = "pipeline" | "agent";

export type Preset = { label: string; onClick: () => void; disabled?: boolean };

const MODES: { id: Mode; label: string; hint: string }[] = [
  { id: "pipeline", label: "Fixed pipeline", hint: "Fixed steps and one model call." },
  { id: "agent", label: "Agent", hint: "The model chooses which evidence to look at, and its steps appear live." },
];

export function InvestigateForm({
  values,
  onChange,
  onSubmit,
  pending,
  errors,
  presets,
  mode,
  onModeChange,
  onCancel,
}: {
  values: FormValues;
  onChange: (next: FormValues) => void;
  onSubmit: () => void;
  pending: boolean;
  errors: Record<string, string>;
  presets: Preset[];
  mode: Mode;
  onModeChange: (next: Mode) => void;
  onCancel?: () => void;
}) {
  return (
    <Card>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onSubmit();
        }}
        className="space-y-4"
        noValidate
      >
        <Field label="What happened?" htmlFor="description" error={errors.description} hint="A short description of the incident, in your own words.">
          <textarea
            id="description"
            rows={3}
            className={inputCls}
            placeholder="Users reported checkout failures around 2 PM"
            value={values.description}
            onChange={(e) => onChange({ ...values, description: e.target.value })}
          />
        </Field>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="From" htmlFor="start" error={errors.start}>
            <input
              id="start"
              type="datetime-local"
              className={inputCls}
              value={values.start}
              onChange={(e) => onChange({ ...values, start: e.target.value })}
            />
          </Field>
          <Field label="To" htmlFor="end" error={errors.end}>
            <input
              id="end"
              type="datetime-local"
              className={inputCls}
              value={values.end}
              onChange={(e) => onChange({ ...values, end: e.target.value })}
            />
          </Field>
        </div>

        <fieldset disabled={pending} className="space-y-1">
          <legend className="text-sm font-medium">Engine</legend>
          <div className="inline-flex overflow-hidden rounded-md border border-slate-300 dark:border-slate-700">
            {MODES.map((m) => (
              <label
                key={m.id}
                className="cursor-pointer px-3 py-1.5 text-sm has-[:checked]:bg-teal-700 has-[:checked]:text-white has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-teal-600"
              >
                <input
                  type="radio"
                  name="mode"
                  className="sr-only"
                  checked={mode === m.id}
                  onChange={() => onModeChange(m.id)}
                />
                {m.label}
              </label>
            ))}
          </div>
          <p className="text-xs text-slate-500">{MODES.find((m) => m.id === mode)?.hint}</p>
        </fieldset>

        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" disabled={pending}>
            {pending && <Spinner />}
            {pending ? "Investigating" : "Investigate"}
          </Button>
          {pending && onCancel && (
            <Button type="button" variant="secondary" onClick={onCancel}>
              Stop
            </Button>
          )}
          <span className="text-xs text-slate-500">Presets:</span>
          {presets.map((p) => (
            <Button key={p.label} type="button" variant="secondary" disabled={p.disabled || pending} onClick={p.onClick}>
              {p.label}
            </Button>
          ))}
        </div>
      </form>
    </Card>
  );
}