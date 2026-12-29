"use client";

import { Input, Select } from "@/components/form";
import type { ArrivalStage } from "@/lib/types";

/** Numbers stay text while they are typed, or a cleared box becomes a zero. */
export interface StageDraft {
  key: number;
  seconds: string;
  perSecond: string;
  ramped: boolean;
}

let lastKey = 0;

export function draftStages(stages: ArrivalStage[]): StageDraft[] {
  return stages.map((stage) => ({
    key: ++lastKey,
    seconds: String(stage.seconds),
    perSecond: String(stage.perSecond),
    ramped: stage.ramped,
  }));
}

export function readStages(drafts: StageDraft[]): ArrivalStage[] {
  if (drafts.some((stage) => !stage.seconds.trim() || !stage.perSecond.trim()))
    throw new Error("Give every stage a time and a rate.");
  return drafts.map((stage) => ({
    seconds: Number(stage.seconds),
    perSecond: Number(stage.perSecond),
    ramped: stage.ramped,
  }));
}

const at = (seconds: number, perSecond: number, ramped = false): ArrivalStage => ({
  seconds,
  perSecond,
  ramped,
});

/** Somewhere to begin. The numbers are the reader's to change. */
export const SHAPES: Record<string, ArrivalStage[]> = {
  "Steady rate": [at(60, 50, true), at(300, 50)],
  Steps: [at(120, 10), at(120, 20), at(120, 30), at(120, 40)],
  Spike: [at(120, 20), at(30, 200), at(180, 20)],
};

export function lasting(drafts: StageDraft[]): number {
  return drafts.reduce((sum, stage) => sum + (Number(stage.seconds) || 0), 0);
}

/** Drawn from what is typed, so that a slip is seen before it is sent. */
function Shape({ drafts }: { drafts: StageDraft[] }) {
  const total = lasting(drafts);
  const highest = Math.max(...drafts.map((stage) => Number(stage.perSecond) || 0));
  if (total <= 0 || highest <= 0) return null;
  const y = (rate: number) => 58 - (rate / highest) * 54;
  let time = 0;
  let before = 0;
  const points = ["0,58"];
  for (const stage of drafts) {
    const rate = Number(stage.perSecond) || 0;
    points.push(`${(time / total) * 400},${y(stage.ramped ? before : rate)}`);
    time += Number(stage.seconds) || 0;
    points.push(`${(time / total) * 400},${y(rate)}`);
    before = rate;
  }
  points.push("400,58");
  return (
    <svg
      viewBox="0 0 400 60"
      preserveAspectRatio="none"
      className="h-20 w-full text-accent"
      role="img"
      aria-label={`New users over ${total} seconds, at most ${highest} a second`}
    >
      <polygon points={points.join(" ")} fill="currentColor" fillOpacity={0.15} />
      <polyline
        points={points.join(" ")}
        fill="none"
        stroke="currentColor"
        strokeWidth={2}
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}

export function Arrivals({
  stages,
  onChange,
}: {
  stages: StageDraft[];
  onChange: (stages: StageDraft[]) => void;
}) {
  const change = (key: number, part: Partial<StageDraft>) =>
    onChange(stages.map((stage) => (stage.key === key ? { ...stage, ...part } : stage)));
  const button =
    "rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent disabled:opacity-50";

  return (
    <fieldset className="space-y-3 rounded-sm border border-line p-3">
      <legend className="px-1 text-sm text-slate-200">New users a second</legend>
      <p className="text-sm text-muted">
        They keep arriving when the service is slow, so a stall shows in the results. Each goes
        through the plan once. The plan needs an Open Model Thread Group whose schedule is{" "}
        <code className="font-mono text-slate-300">{"${__P(schedule)}"}</code>.
      </p>
      <div className="flex flex-wrap items-center gap-2 text-sm text-muted">
        Begin with:
        {Object.entries(SHAPES).map(([name, shape]) => (
          <button
            key={name}
            type="button"
            className={button}
            onClick={() => onChange(draftStages(shape))}
          >
            {name}
          </button>
        ))}
      </div>
      <Shape drafts={stages} />
      <ol className="space-y-3">
        {stages.map((stage, index) => (
          <li key={stage.key} className="grid grid-cols-2 items-end gap-3 sm:grid-cols-4">
            <Input
              label={`Stage ${index + 1}: users a second`}
              type="number"
              value={stage.perSecond}
              onChange={(perSecond) => change(stage.key, { perSecond })}
            />
            <Input
              label="For (s)"
              type="number"
              value={stage.seconds}
              onChange={(seconds) => change(stage.key, { seconds })}
            />
            <Select
              label="Gets there"
              value={stage.ramped ? "ramped" : "at once"}
              onChange={(value) => change(stage.key, { ramped: value === "ramped" })}
              options={[
                { value: "at once", label: "At once" },
                { value: "ramped", label: "Little by little" },
              ]}
            />
            <button
              type="button"
              className={`${button} justify-self-start`}
              aria-label={`Remove stage ${index + 1}`}
              disabled={stages.length === 1}
              onClick={() => onChange(stages.filter((item) => item.key !== stage.key))}
            >
              Remove
            </button>
          </li>
        ))}
      </ol>
      <div className="flex items-center justify-between text-sm text-muted">
        <button
          type="button"
          className={button}
          onClick={() => {
            const last = stages[stages.length - 1];
            onChange([
              ...stages,
              ...draftStages([at(Number(last?.seconds) || 60, Number(last?.perSecond) || 10)]),
            ]);
          }}
        >
          Add a stage
        </button>
        <span>{lasting(stages)} seconds in all</span>
      </div>
    </fieldset>
  );
}
