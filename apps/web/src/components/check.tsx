"use client";

import { useQuery } from "@tanstack/react-query";

import { Card, Empty, Status } from "@/components/ui";
import { api } from "@/lib/api";
import type { CheckReport, CheckStep } from "@/lib/types";

function Said({ title, text }: { title: string; text: string }) {
  if (!text) return null;
  return (
    <div>
      <h4 className="text-xs uppercase tracking-wide text-muted">{title}</h4>
      <pre className="mt-1 max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-sm bg-ink p-2 font-mono text-xs text-slate-300">
        {text}
      </pre>
    </div>
  );
}

function Step({ step }: { step: CheckStep }) {
  const heard = [step.requestHeaders, step.requestBody, step.responseHeaders, step.responseBody];
  return (
    <li className="border-t border-line py-3 first:border-0 first:pt-0">
      {/* What failed is what was come for. */}
      <details open={!step.ok}>
        <summary className="flex cursor-pointer flex-wrap items-baseline gap-3">
          <Status value={step.ok ? "PASS" : "FAIL"} />
          <span className="font-mono text-sm text-slate-200">{step.name}</span>
          <span className="font-mono text-xs text-muted">
            {step.code} {step.message} · {step.elapsedMs} ms
          </span>
        </summary>
        <div className="mt-3 space-y-3">
          {step.problems.map((problem, index) => (
            <p key={index} className="text-sm text-fail">
              <strong>{problem.name}</strong>: {problem.message}
            </p>
          ))}
          <Said title="Request" text={step.url && `${step.method} ${step.url}`.trim()} />
          <Said title="Request headers" text={step.requestHeaders} />
          <Said title="Request body" text={step.requestBody} />
          <Said title="Response headers" text={step.responseHeaders} />
          <Said title="Response body" text={step.responseBody} />
          {step.cut ? (
            <p className="text-xs text-muted">Long parts are cut. Only the beginning is shown.</p>
          ) : null}
          {heard.some(Boolean) ? null : (
            <p className="text-xs text-muted">This step sends nothing of its own.</p>
          )}
        </div>
      </details>
    </li>
  );
}

/** One user's way through the plan: what was sent, what came back, and what was wrong. */
export function CheckFindings({ runId, running }: { runId: string; running: boolean }) {
  const report = useQuery({
    queryKey: ["check", runId],
    queryFn: () => api.get<CheckReport>(`/api/v1/runs/${runId}/check`),
    enabled: !running,
  });
  const found = report.data;
  return (
    <Card title="What happened">
      <p className="mb-4 text-sm text-muted">
        One user went through the plan once. This shows that the plan works, not how fast the
        service is. Stored values, passwords and tokens are left out.
      </p>
      {running ? <Empty>The user is on the way. This page fills in at the end.</Empty> : null}
      {report.isError ? <p className="text-sm text-fail">{report.error.message}</p> : null}
      {found ? (
        <>
          <p className="mb-3 text-sm text-slate-200">
            {found.total === 0
              ? "No request was made."
              : `${found.total} ${found.total === 1 ? "request" : "requests"}, ${found.failed} failed.`}
            {found.steps.length < found.total ? ` ${found.steps.length} are shown.` : ""}
          </p>
          {found.finished ? null : (
            <p className="mb-3 rounded-sm border border-warn/40 bg-warn/10 p-3 text-sm text-warn">
              The user did not get to the end of the plan in time.
            </p>
          )}
          <ul>
            {found.steps.map((step, index) => (
              <Step key={index} step={step} />
            ))}
          </ul>
          {found.log.length > 0 ? (
            <details className="mt-4" open={found.failed > 0 || found.total === 0}>
              <summary className="cursor-pointer text-sm text-slate-200">
                Warnings and errors from JMeter ({found.log.length})
              </summary>
              <pre className="mt-2 overflow-auto whitespace-pre-wrap break-words rounded-sm bg-ink p-2 font-mono text-xs text-slate-300">
                {found.log.join("\n")}
              </pre>
            </details>
          ) : null}
        </>
      ) : null}
    </Card>
  );
}
