"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { use, useState } from "react";

import { PlanAdvice } from "@/components/advice";
import { Comparison } from "@/components/comparison";
import { CheckFindings } from "@/components/check";
import { Card, Empty, Field, NUMBER, ROW_NAME, Status, Wide } from "@/components/ui";
import { api } from "@/lib/api";
import { useProject } from "@/lib/projects";
import {
  TERMINAL,
  type Artifact,
  type Run,
  type RunErrors,
  type RunMetrics,
  type RunStatusResponse,
  type SlaRuleOutcome,
} from "@/lib/types";
import { Charts } from "@/components/charts";
import { useLiveRun, type LiveWindow } from "@/lib/useLiveRun";

function Live({ windows }: { windows: LiveWindow[] }) {
  if (windows.length === 0) {
    return <Empty>Waiting for the first window…</Empty>;
  }
  // Newest first: a live view answers "what is happening now".
  const recent = [...windows]
    .sort((a, b) => b.windowStart.localeCompare(a.windowStart))
    .slice(0, 12);
  return (
    <Wide>
      <table className="w-full font-mono text-sm">
        <thead>
          <tr className="text-left text-xs uppercase tracking-wide text-muted">
            <th className="pb-2">Window</th>
            <th className="pb-2 pl-3 sm:pl-4">Transaction</th>
            <th className={`pb-2 ${NUMBER}`}>n</th>
            <th className={`pb-2 ${NUMBER}`}>errors</th>
            <th className={`pb-2 ${NUMBER}`}>p50</th>
            <th className={`pb-2 ${NUMBER}`}>p95</th>
          </tr>
        </thead>
        <tbody>
          {recent.map((window) => (
            <tr key={`${window.transaction}-${window.windowStart}`} className="border-t border-line">
              <td className="py-1.5 text-muted">{window.windowStart.slice(11, 19)}</td>
              <td className="min-w-28 py-1.5 pl-3 wrap-anywhere sm:pl-4">{window.transaction}</td>
              <td className={`py-1.5 ${NUMBER}`}>{window.count}</td>
              <td className={`py-1.5 ${NUMBER}`}>{window.errorCount}</td>
              <td className={`py-1.5 ${NUMBER}`}>{window.p50}ms</td>
              <td className={`py-1.5 ${NUMBER}`}>{window.p95}ms</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Wide>
  );
}

const OPERATORS: Record<string, string> = { lt: "<", lte: "≤", gt: ">", gte: "≥" };

/** What was measured, in the unit its threshold was written in. */
function inUnit(rule: SlaRuleOutcome): string {
  if (rule.actual === null) return "—";
  const unit = rule.unit?.trim() ?? "";
  if (unit === "%" || unit === "percent") return `${(rule.actual * 100).toFixed(2)}%`;
  if (unit === "s") return `${(rule.actual / 1000).toFixed(2)}s`;
  if (unit === "rpm") return `${(rule.actual * 60).toFixed(0)}rpm`;
  return `${Number(rule.actual.toFixed(4))}${unit}`;
}

function readable(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
}

function Report({ run }: { run: Run }) {
  const save = useMutation({
    mutationFn: (format: "pdf" | "html" | "csv") =>
      api.save(
        `/api/v1/runs/${run.id}/report?format=${format}`,
        `plimsoll-run-${run.runNumber}.${format}`,
      ),
  });
  return (
    <div>
      <div className="flex gap-2">
        {(["pdf", "html", "csv"] as const).map((format) => (
          <button
            key={format}
            className="rounded-sm border border-line px-3 py-1.5 text-sm text-slate-200 hover:border-accent disabled:opacity-50"
            disabled={save.isPending}
            onClick={() => save.mutate(format)}
          >
            {save.isPending && save.variables === format
              ? "Writing…"
              : `Report, ${format.toUpperCase()}`}
          </button>
        ))}
      </div>
      {save.isError ? (
        <p role="alert" className="mt-2 text-right text-xs text-fail">
          {save.error.message}
        </p>
      ) : null}
    </div>
  );
}

function Figures({
  part,
  label,
}: {
  part: Pick<RunMetrics, "transactions" | "overall">;
  label: string;
}) {
  return (
    <Wide>
      <table aria-label={label} className="w-full font-mono text-sm">
        <thead>
          <tr className="text-left text-xs uppercase tracking-wide text-muted">
            <th className={`pb-2 ${ROW_NAME}`}>Transaction</th>
            <th className={`pb-2 ${NUMBER}`}>Samples</th>
            <th className={`pb-2 ${NUMBER}`}>Errors</th>
            <th className={`pb-2 ${NUMBER}`}>p50</th>
            <th className={`pb-2 ${NUMBER}`}>p95</th>
            <th className={`pb-2 ${NUMBER}`}>p99</th>
            <th className={`pb-2 ${NUMBER}`}>TPS</th>
          </tr>
        </thead>
        <tbody>
          {[
            ...part.transactions,
            ...(part.overall ? [part.overall] : []),
          ].map((item, index) => (
            <tr
              key={`${index}-${item.transaction}`}
              className={
                item === part.overall
                  ? "border-t-2 border-line font-semibold text-slate-100"
                  : "border-t border-line"
              }
            >
              <td className={`py-1.5 ${ROW_NAME}`}>
                {item.transaction}
                {item.controller ? (
                  <span
                    className="ml-2 inline-block text-xs text-muted"
                    title="Times a group of requests together. Not counted in the total."
                  >
                    group
                  </span>
                ) : null}
              </td>
              <td className={`py-1.5 ${NUMBER}`}>{item.count}</td>
              <td className={`py-1.5 ${NUMBER}`}>
                {item.errorCount} ({(item.errorRate * 100).toFixed(2)}%)
              </td>
              <td className={`py-1.5 ${NUMBER}`}>{item.p50}ms</td>
              <td className={`py-1.5 ${NUMBER}`}>{item.p95}ms</td>
              <td className={`py-1.5 ${NUMBER}`}>{item.p99}ms</td>
              <td className={`py-1.5 ${NUMBER}`}>{item.throughput.toFixed(1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Wide>
  );
}

function Artifacts({ runId, status }: { runId: string; status?: string }) {
  const [error, setError] = useState<string | null>(null);
  const artifacts = useQuery({
    queryKey: ["artifacts", runId, status],
    queryFn: () => api.get<{ items: Artifact[] }>(`/api/v1/runs/${runId}/artifacts`),
  });

  return (
    <Card title="Raw files">
      {artifacts.data && artifacts.data.items.length > 0 ? (
        <ul className="divide-y divide-line">
          {artifacts.data.items.map((item) => (
            <li key={item.key} className="flex items-baseline justify-between gap-4 py-2">
              <span className="font-mono text-sm text-slate-200">
                {item.name}
                <span className="ml-3 text-xs text-muted">
                  generator {item.generator} · {readable(item.size)}
                </span>
              </span>
              <button
                className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent"
                aria-label={`Download ${item.name} from generator ${item.generator}`}
                onClick={() =>
                  api
                    .download(
                      `/api/v1/runs/${runId}/artifacts/${item.name}?generator=${item.generator}`,
                      `run-${runId.slice(0, 8)}-${item.generator}-${item.name}`,
                    )
                    .then(() => setError(null))
                    .catch(() => setError(`${item.name} could not be downloaded.`))
                }
              >
                Download
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <Empty>Uploaded when the run ends.</Empty>
      )}
      {error ? <p className="mt-3 text-sm text-fail">{error}</p> : null}
    </Card>
  );
}

export default function RunPage({ params }: { params: Promise<{ runId: string }> }) {
  const { runId } = use(params);
  const queries = useQueryClient();

  const status = useQuery({
    queryKey: ["run-status", runId],
    queryFn: () => api.get<RunStatusResponse>(`/api/v1/runs/${runId}/status`),
    refetchInterval: (query) =>
      query.state.data && TERMINAL.has(query.state.data.status) ? false : 3_000,
  });
  const running = Boolean(status.data && !TERMINAL.has(status.data.status));

  const run = useQuery({
    queryKey: ["run", runId, status.data?.status],
    queryFn: () => api.get<Run>(`/api/v1/runs/${runId}`),
  });
  const project = useProject(run.data?.projectId);
  const metrics = useQuery({
    queryKey: ["metrics", runId, status.data?.status],
    queryFn: () => api.get<RunMetrics>(`/api/v1/runs/${runId}/metrics`),
  });
  const errors = useQuery({
    queryKey: ["errors", runId, status.data?.status],
    queryFn: () => api.get<RunErrors>(`/api/v1/runs/${runId}/errors`),
  });

  const stop = useMutation({
    mutationFn: () => api.post(`/api/v1/runs/${runId}/stop`),
    onSuccess: () => queries.invalidateQueries({ queryKey: ["run-status", runId] }),
  });

  const cancel = useMutation({
    mutationFn: () => api.post(`/api/v1/runs/${runId}/cancel`),
    onSuccess: () => queries.invalidateQueries({ queryKey: ["run-status", runId] }),
  });
  const stopping = status.data?.status === "STOPPING";

  const live = useLiveRun(runId, running);
  const sla = run.data?.summary?.sla;
  // What was said above is not said twice.
  const doubt = sla?.detail.replace(run.data?.summary?.reason ?? "", "").trim();
  const corrected = (status.data?.generators ?? []).filter((item) => item.clockCorrectionSeconds);

  return (
    <main className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <Link className="text-sm text-accent hover:underline" href="/">
            ← Runs
          </Link>
          <h1 className="mt-1 text-xl font-semibold text-slate-100">
            {run.data?.check ? "Check" : "Run"} {run.data ? `#${run.data.runNumber}` : ""}
          </h1>
        </div>
        {running && !project.may("test.execute") ? null : running ? (
          <button
            className="rounded-sm border border-line px-3 py-1.5 text-sm text-slate-200 hover:border-accent disabled:opacity-50"
            // A wind-down that hangs still has to have a way out of it.
            onClick={() => (stopping ? cancel.mutate() : stop.mutate())}
            disabled={stop.isPending || cancel.isPending}
          >
            {stop.isPending ? "Stopping…" : stopping ? "Cancel run" : "Stop run"}
          </button>
        ) : run.data && !run.data.check && ["COMPLETED", "FAILED"].includes(run.data.status) ? (
          <Report run={run.data} />
        ) : null}
      </div>

      <Card>
        <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Field label="Status">
            <Status value={status.data?.status ?? live.status ?? "…"} />
          </Field>
          <Field label={run.data?.check ? "Result" : "SLA"}>
            {run.data?.slaResult ? <Status value={run.data.slaResult} /> : "—"}
          </Field>
          <Field label="Generators">{status.data?.generators.length ?? "—"}</Field>
          <Field label="Degraded">{status.data?.degraded ? "yes" : "no"}</Field>
        </div>
        {run.data?.configurationSnapshot?.plans?.[0]?.commitSha ? (
          <p className="mt-4 text-xs text-muted">
            Pinned to commit{" "}
            <span className="font-mono">
              {run.data.configurationSnapshot.plans[0].commitSha.slice(0, 12)}
            </span>
            {run.data.configurationSnapshot.bundleSha256 ? (
              <>
                , bundle{" "}
                <span className="font-mono">
                  {run.data.configurationSnapshot.bundleSha256.slice(0, 12)}
                </span>
              </>
            ) : null}
          </p>
        ) : null}
        {run.data?.summary?.reason ? (
          <p className="mt-4 text-sm text-fail" role="alert">
            {run.data.summary.reason}
          </p>
        ) : null}
        {doubt ? <p className="mt-4 text-sm text-warn">{doubt}</p> : null}
        {corrected.length > 0 ? (
          <p className="mt-4 text-xs text-muted">
            The clock of generator {corrected.map((item) => item.ordinal).join(", ")} was wrong. Its
            times were corrected here, and not in its raw files.
          </p>
        ) : null}
      </Card>

      {run.data?.check ? <CheckFindings runId={runId} running={running} /> : null}

      {/* As the plan was at the commit that ran, so it explains these numbers. */}
      <PlanAdvice
        title="What could spoil these numbers"
        items={run.data?.configurationSnapshot?.plans?.flatMap((plan) => plan.advice ?? []) ?? []}
      />

      {run.data && !run.data.check ? (
        <Charts
          runId={runId}
          status={status.data?.status}
          running={running}
          steadyFrom={metrics.data?.steady?.beganAt}
          rules={run.data.configurationSnapshot?.slaRules ?? []}
        />
      ) : null}

      {running && !run.data?.check ? (
        <Card title="Latest windows">
          <Live windows={live.windows} />
        </Card>
      ) : null}

      {/* Of one request there is no percentile worth reading. */}
      {run.data?.check ? null : (
      <Card title="Results">
        {metrics.data && metrics.data.transactions.length > 0 ? (
          <div className="space-y-6">
            {metrics.data.steady ? (
              <section>
                <h3 className="mb-1 text-sm font-semibold text-slate-200">
                  With all users running
                </h3>
                <p className="mb-3 text-xs text-muted">
                  From {new Date(metrics.data.steady.beganAt).toLocaleTimeString()}, leaving out the
                  first {metrics.data.steady.leftOutSeconds.toFixed(0)} seconds, in which they were
                  being added.{" "}
                  {metrics.data.steady.judged === false
                    ? "Too few requests to judge by: limits use the whole run."
                    : "Limits and comparisons use these."}
                </p>
                <Figures part={metrics.data.steady} label="With all users running" />
              </section>
            ) : null}
            <section>
              {metrics.data.steady ? (
                <h3 className="mb-3 text-sm font-semibold text-slate-200">The whole run</h3>
              ) : null}
              <Figures part={metrics.data} label="The whole run" />
            </section>
          </div>
        ) : (
          <Empty>No measurements yet.</Empty>
        )}
        <p className="mt-3 text-xs text-muted">
          Percentiles are computed once from HDR sketches merged across every generator, never
          averaged.
        </p>
      </Card>
      )}

      {sla && sla.rules.length > 0 && !run.data?.check ? (
        <Card title="SLA">
          <Wide>
            <table className="w-full font-mono text-sm">
              <thead>
                <tr className="text-left text-xs uppercase tracking-wide text-muted">
                  <th className="pb-2">Rule</th>
                  <th className="pb-2 pl-3 sm:pl-4">Verdict</th>
                  <th className={`pb-2 ${NUMBER}`}>Actual</th>
                  <th className={`pb-2 ${NUMBER}`}>Threshold</th>
                </tr>
              </thead>
              <tbody>
                {sla.rules.map((rule) => (
                  <tr key={rule.name} className="border-t border-line">
                    <td className="min-w-20 py-1.5 wrap-anywhere">
                      {rule.name}
                      {rule.detail ? <div className="text-xs text-muted">{rule.detail}</div> : null}
                      {rule.wholeRun ? (
                        <div className="text-xs text-muted">
                          Over the whole run: too little of it came once all users were there.
                        </div>
                      ) : null}
                    </td>
                    <td className="py-1.5 pl-3 sm:pl-4">
                      <Status value={rule.verdict} />
                    </td>
                    <td className={`py-1.5 ${NUMBER}`}>{inUnit(rule)}</td>
                    <td className={`py-1.5 ${NUMBER}`}>
                      {OPERATORS[rule.operator] ?? rule.operator} {rule.threshold}
                      {rule.unit}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Wide>
        </Card>
      ) : null}

      {run.data?.status === "COMPLETED" && !run.data.check ? <Comparison run={run.data} /> : null}

      {run.data?.check ? null : (
      <Card title={`Errors${errors.data ? ` · ${errors.data.total}` : ""}`}>
        {errors.data && errors.data.items.length > 0 ? (
          <ul className="space-y-3">
            {errors.data.items.map((group) => (
              <li
                key={group.fingerprint}
                className="border-t border-line pt-3 first:border-0 first:pt-0"
              >
                <div className="flex items-baseline justify-between gap-4">
                  <span className="font-mono text-sm text-slate-200">
                    {group.transaction} · {group.errorCode || "—"}
                  </span>
                  <span className="font-mono text-sm text-fail">×{group.count}</span>
                </div>
                <p className="mt-1 font-mono text-xs text-muted">{group.sample}</p>
              </li>
            ))}
          </ul>
        ) : (
          <Empty>No failures recorded.</Empty>
        )}
      </Card>
      )}

      <Artifacts runId={runId} status={status.data?.status} />
    </main>
  );
}
