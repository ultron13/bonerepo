"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Form, Input, Select } from "@/components/form";
import { Card, Empty, NUMBER, ROW_NAME, Wide } from "@/components/ui";
import { api } from "@/lib/api";
import { useProject } from "@/lib/projects";
import type {
  Baseline,
  Change,
  ComparedMetric,
  ComparedTransaction,
  Page,
  Run,
  RunComparison,
} from "@/lib/types";

const SHOWN = [
  { metric: "p50", label: "p50" },
  { metric: "p95", label: "p95" },
  { metric: "p99", label: "p99" },
  { metric: "error_rate", label: "Errors" },
  { metric: "throughput", label: "TPS" },
];

/** In words, because an arrow does not say whether up is good. */
const WORDS: Record<Change, string> = {
  WORSE: "worse",
  BETTER: "better",
  SAME: "same",
  TOO_FEW: "too few",
  NOT_JUDGED: "",
};

const STYLE: Partial<Record<Change, string>> = {
  WORSE: "text-fail",
  BETTER: "text-pass",
};

function written(item: ComparedMetric, value: number): string {
  if (item.metric === "error_rate") return `${(value * 100).toFixed(2)}%`;
  if (item.metric === "throughput") return value.toFixed(1);
  return `${value}ms`;
}

function percent(change: number | null): string {
  if (change === null) return "";
  const rounded = Math.round(change * 100);
  return `${rounded > 0 ? "+" : ""}${rounded}%`;
}

function Cell({ item }: { item?: ComparedMetric }) {
  if (!item) return <td className={`py-1.5 ${NUMBER}`}>—</td>;
  return (
    <td className={`py-1.5 align-top ${NUMBER}`}>
      <div>{written(item, item.current)}</div>
      <div className="text-xs text-muted">was {written(item, item.baseline)}</div>
      <div className={`text-xs ${STYLE[item.verdict] ?? "text-muted"}`}>
        {item.metric === "error_rate" ? "" : percent(item.change)} {WORDS[item.verdict]}
      </div>
    </td>
  );
}

function Row({ item, total }: { item: ComparedTransaction; total?: boolean }) {
  return (
    <tr
      className={
        total ? "border-t-2 border-line font-semibold text-slate-100" : "border-t border-line"
      }
    >
      <td className={`py-1.5 align-top ${ROW_NAME}`}>{item.transaction}</td>
      {SHOWN.map(({ metric }) => (
        <Cell key={metric} item={item.metrics.find((found) => found.metric === metric)} />
      ))}
    </tr>
  );
}

function headline(said: RunComparison): { text: string; style: string } {
  const other = `run #${said.baselineRunNumber}`;
  switch (said.verdict) {
    case "WORSE":
      return { text: `Worse than ${other}`, style: "text-fail" };
    case "BETTER":
      return { text: `Better than ${other}`, style: "text-pass" };
    case "TOO_FEW":
      return { text: `Too few requests to compare with ${other}`, style: "text-warn" };
    default:
      return { text: `No worse than ${other}`, style: "text-slate-100" };
  }
}

function Compared({ said }: { said: RunComparison }) {
  const { text, style } = headline(said);
  return (
    <div className="space-y-4">
      <p className={`text-lg font-semibold ${style}`}>{text}</p>
      {said.reasons.length > 0 ? (
        <ul className="list-disc space-y-1 pl-5 text-sm text-slate-200">
          {said.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      ) : null}
      {said.warnings.map((warning) => (
        <p key={warning} className="text-sm text-warn">
          {warning}
        </p>
      ))}
      <Wide>
        <table className="w-full font-mono text-sm">
          <thead>
            <tr className="text-left text-xs uppercase tracking-wide text-muted">
              <th className={`pb-2 ${ROW_NAME}`}>Transaction</th>
              {SHOWN.map(({ metric, label }) => (
                <th key={metric} className={`pb-2 ${NUMBER}`}>
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {said.transactions.map((item) => (
              <Row key={item.transaction} item={item} />
            ))}
            {said.overall ? <Row item={said.overall} total /> : null}
          </tbody>
        </table>
      </Wide>
      {said.added.length > 0 ? (
        <p className="text-xs text-muted">Not in the other run: {said.added.join(", ")}.</p>
      ) : null}
      <p className="text-xs text-muted">
        Worse means more than {said.tolerancePercent}% and throughout the run, not in one bad
        minute. The run as a whole is worse when all requests together are, or one transaction by
        twice that.
        {said.steady ? " Both are measured with all their users running." : ""}
      </p>
    </div>
  );
}

function Choose({ run, baseline }: { run: Run; baseline: Baseline | null }) {
  const queries = useQueryClient();
  const path = `/api/v1/tests/${run.performanceTestId}/baseline`;
  const [tolerance, setTolerance] = useState(String(baseline?.tolerancePercent ?? 10));
  const [gate, setGate] = useState(baseline?.gate ?? false);
  const isThis = baseline?.runId === run.id;
  const refresh = () =>
    queries.invalidateQueries({ queryKey: ["baseline", run.performanceTestId] });

  return (
    <div className="mt-6 space-y-3 border-t border-line pt-4">
      <p className="text-sm text-slate-300">
        {isThis
          ? "This run is the baseline. Every later run of this test is compared with it."
          : baseline
            ? `The baseline of this test is run #${baseline.runNumber}.`
            : "This test has no baseline. Choose a run you are happy with, and every later one is compared with it."}
      </p>
      <Form
        submit={isThis ? "Save" : "Use this run as the baseline"}
        onSubmit={async () => {
          await api.put(path, {
            runId: run.id,
            tolerancePercent: Number(tolerance),
            gate,
          });
          await refresh();
        }}
      >
        <div className="max-w-xs">
          <Input
            label="Allowed difference, %"
            type="number"
            value={tolerance}
            onChange={setTolerance}
            hint="Two runs of the same thing often differ by several per cent."
          />
        </div>
        <label className="flex items-center gap-2 text-sm text-slate-300">
          <input
            type="checkbox"
            checked={gate}
            onChange={(event) => setGate(event.target.checked)}
          />
          Fail a run that is worse
        </label>
      </Form>
      {isThis ? (
        <button
          type="button"
          className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent"
          onClick={() => api.delete(path).then(refresh)}
        >
          Stop comparing with this run
        </button>
      ) : null}
    </div>
  );
}

/** For a run that has completed: how it compares, and whether others should with it. */
export function Comparison({ run }: { run: Run }) {
  const [other, setOther] = useState("");
  const project = useProject(run.projectId);
  const baseline = useQuery({
    queryKey: ["baseline", run.performanceTestId],
    queryFn: () => api.get<Baseline | null>(`/api/v1/tests/${run.performanceTestId}/baseline`),
  });
  const runs = useQuery({
    queryKey: ["runs-to-compare", run.projectId],
    queryFn: () => api.get<Page<Run>>(`/api/v1/projects/${run.projectId}/runs?limit=100`),
  });
  const said = useQuery({
    queryKey: ["comparison", run.id, other],
    queryFn: () =>
      api.get<RunComparison | null>(
        `/api/v1/runs/${run.id}/comparison${other ? `?with=${other}` : ""}`,
      ),
  });
  const candidates = (runs.data?.items ?? []).filter(
    (item) =>
      item.id !== run.id &&
      item.performanceTestId === run.performanceTestId &&
      item.status === "COMPLETED",
  );

  return (
    <Card title="Comparison">
      {candidates.length > 0 ? (
        <div className="mb-4 max-w-sm">
          <Select
            label="Compare with"
            value={other}
            onChange={setOther}
            options={[
              { value: "", label: "The baseline when it ran" },
              ...candidates.map((item) => ({
                value: item.id,
                label: `Run #${item.runNumber}, ${new Date(item.createdAt).toLocaleString()}`,
              })),
            ]}
          />
        </div>
      ) : null}
      {said.data ? (
        <Compared said={said.data} />
      ) : said.isError ? (
        <p className="text-sm text-fail" role="alert">
          {said.error.message}
        </p>
      ) : (
        <Empty>
          {said.isPending ? "Comparing…" : "There was no baseline when this run started."}
        </Empty>
      )}
      {baseline.isSuccess && !run.degraded && project.may("test.write") ? (
        <Choose key={baseline.data?.createdAt ?? "none"} run={run} baseline={baseline.data} />
      ) : null}
    </Card>
  );
}
