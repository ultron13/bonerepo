"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useState } from "react";

import { Form, Input, Select } from "@/components/form";
import { Members } from "@/components/members";
import { Card, Empty, Status } from "@/components/ui";
import { api } from "@/lib/api";
import { useProject } from "@/lib/projects";
import type {
  Credential,
  GeneratorPool,
  Me,
  Page as Paged,
  PerformanceTest,
  ProjectLimits,
  Run,
  ScriptRepo,
  VerifyReport,
} from "@/lib/types";

function newKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return `web-${Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("")}`;
}

/** Whether a commit is told how its runs went, and why it was not. */
function Reporting({
  repo,
  tokens,
  projectId,
  mayWrite,
}: {
  mayWrite: boolean;
  repo: ScriptRepo;
  tokens: Credential[];
  projectId: string;
}) {
  const queries = useQueryClient();
  const change = useMutation({
    mutationFn: (id: string) =>
      api.patch<ScriptRepo>(`/api/v1/script-repos/${repo.id}`, { verdictCredentialId: id || null }),
    onSuccess: () => queries.invalidateQueries({ queryKey: ["repos", projectId] }),
  });
  const on = repo.verdictCredentialId !== null;
  return (
    <details className="mt-1 text-xs text-muted" open={repo.verdictError !== null}>
      <summary className="cursor-pointer">
        Results in GitHub: {on ? (repo.verdictError ? "not arriving" : "on") : "off"}
      </summary>
      <div className="mt-2 max-w-md space-y-2">
        {mayWrite ? (
          <Select
            label={`Token for ${repo.name}`}
            value={repo.verdictCredentialId ?? ""}
            onChange={(id) => change.mutate(id)}
            options={[
              { value: "", label: "Do not report" },
              ...tokens.map((item) => ({ value: item.id, label: item.name })),
            ]}
          />
        ) : null}
        <p>
          Shows the result of each run on the commit it tested, and so in its pull request. The
          token needs the right to write commit statuses, and no other. Whoever can read the
          repository sees the test&apos;s name and whether it passed.
        </p>
        {change.isError ? <p className="text-fail">{change.error.message}</p> : null}
        {repo.verdictError ? (
          <p role="alert" className="text-fail">
            The last result did not arrive. {repo.verdictError}
          </p>
        ) : null}
        {repo.verdictSentAt ? (
          <p>Last arrived {new Date(repo.verdictSentAt).toLocaleString()}.</p>
        ) : null}
      </div>
    </details>
  );
}

function Repositories({ projectId, mayWrite }: { projectId: string; mayWrite: boolean }) {
  const queries = useQueryClient();
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [planPath, setPlanPath] = useState("");
  const [ref, setRef] = useState("main");
  const [credentialId, setCredentialId] = useState("");
  const [report, setReport] = useState<VerifyReport | null>(null);

  const repos = useQuery({
    queryKey: ["repos", projectId],
    queryFn: () => api.get<Paged<ScriptRepo>>(`/api/v1/projects/${projectId}/script-repos`),
  });

  const credentials = useQuery({
    queryKey: ["credentials", projectId],
    // Another project's would be refused.
    queryFn: () =>
      api.get<Paged<Credential>>(`/api/v1/credentials?limit=200&projectId=${projectId}`),
  });
  const forGit = (credentials.data?.items ?? []).filter((item) => item.kind !== "VARIABLE");

  const create = useMutation({
    mutationFn: () =>
      api.post<ScriptRepo>(`/api/v1/projects/${projectId}/script-repos`, {
        name,
        repoUrl: url,
        planPath,
        defaultRef: ref,
        ...(credentialId ? { credentialId } : {}),
      }),
    onSuccess: () => {
      setName("");
      setUrl("");
      setPlanPath("");
      queries.invalidateQueries({ queryKey: ["repos", projectId] });
    },
  });

  const verify = useMutation({
    mutationFn: (repoId: string) =>
      api.post<VerifyReport>(`/api/v1/script-repos/${repoId}/verify`),
    onSuccess: (result) => setReport(result),
  });

  return (
    <Card title="Script repositories">
      {repos.data && repos.data.items.length > 0 ? (
        <ul className="mb-6 divide-y divide-line">
          {repos.data.items.map((repo) => (
            <li key={repo.id} className="flex items-baseline justify-between gap-4 py-2">
              <div>
                <span className="font-mono text-sm text-slate-200">{repo.name}</span>
                <span className="ml-3 font-mono text-xs text-muted">{repo.planPath}</span>
                <Reporting
                  repo={repo}
                  projectId={projectId}
                  mayWrite={mayWrite}
                  tokens={forGit.filter((item) => item.kind === "GIT_TOKEN")}
                />
              </div>
              {mayWrite ? (
                <button
                  className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent"
                  onClick={() => verify.mutate(repo.id)}
                  disabled={verify.isPending}
                >
                  {verify.isPending ? "Verifying…" : "Verify"}
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <Empty>No repositories yet.</Empty>
      )}

      {report ? (
        <div className="mb-6 rounded-sm border border-line p-3">
          <div className="flex items-center gap-2">
            <Status value={report.ok ? "PASS" : "FAIL"} />
            <span className="text-sm text-slate-300">
              {report.ok ? "The repository verifies clean." : "The repository has findings."}
            </span>
          </div>
          {/* Every finding, not the first: fixing them one round-trip at a
              time is what verify exists to avoid. */}
          {report.findings.length > 0 ? (
            <ul className="mt-2 space-y-1 font-mono text-xs text-muted">
              {report.findings.map((finding) => (
                <li key={`${finding.code}-${finding.message}`}>
                  {finding.severity} {finding.code}: {finding.message}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      {mayWrite ? (
      <Form submit="Connect repository" onSubmit={() => create.mutateAsync().then(() => undefined)}>
        <Input label="Name" value={name} onChange={setName} placeholder="Checkout plans" />
        <Input
          label="Repository URL"
          value={url}
          onChange={setUrl}
          placeholder="https://github.com/acme/perf-plans.git"
        />
        <Input
          label="Plan path"
          value={planPath}
          onChange={setPlanPath}
          placeholder="perf/checkout.jmx"
          hint="Path to the .jmx inside the repository. Data files beside it come with it."
        />
        <Input label="Default ref" value={ref} onChange={setRef} />
        {forGit.length > 0 ? (
          <Select
            label="Credential"
            value={credentialId}
            onChange={setCredentialId}
            options={[
              { value: "", label: "None, the repository is public" },
              ...forGit.map((item) => ({ value: item.id, label: item.name })),
            ]}
          />
        ) : null}
      </Form>
      ) : null}
    </Card>
  );
}

function Tests({
  projectId,
  mayWrite,
  mayRun,
}: {
  projectId: string;
  mayWrite: boolean;
  mayRun: boolean;
}) {
  const queries = useQueryClient();
  const router = useRouter();
  const [name, setName] = useState("");
  const [users, setUsers] = useState("10");
  const [duration, setDuration] = useState("60");
  const [ramp, setRamp] = useState("10");
  const [repoId, setRepoId] = useState("");
  const [poolId, setPoolId] = useState("");
  const [p95, setP95] = useState("1000");
  const [errorRate, setErrorRate] = useState("1");

  const tests = useQuery({
    queryKey: ["tests", projectId],
    queryFn: () => api.get<Paged<PerformanceTest>>(`/api/v1/projects/${projectId}/tests`),
  });
  const repos = useQuery({
    queryKey: ["repos", projectId],
    queryFn: () => api.get<Paged<ScriptRepo>>(`/api/v1/projects/${projectId}/script-repos`),
  });
  const pools = useQuery({
    queryKey: ["pools"],
    queryFn: () => api.get<Paged<GeneratorPool>>("/api/v1/generator-pools?limit=100"),
  });

  const create = useMutation({
    mutationFn: () =>
      api.post<PerformanceTest>(`/api/v1/projects/${projectId}/tests`, {
        name,
        configuration: {
          virtualUsers: Number(users),
          durationSeconds: Number(duration),
          rampUpSeconds: Number(ramp),
          generatorPoolId: poolId || pools.data?.items[0]?.id,
        },
        plans: [
          {
            scriptRepoId: repoId || repos.data?.items[0]?.id,
            // The plans' virtual users must add up to the workload's, which
            // preflight checks. One plan means it carries all of them.
            virtualUsers: Number(users),
            executionOrder: 1,
          },
        ],
        // Judged over every request in the run. Left empty, there is no rule,
        // and the run can only say what happened and not whether it was good.
        slaRules: [
          ...(p95
            ? [
                {
                  name: `p95 under ${p95}ms`,
                  metric: "p95",
                  operator: "lt",
                  threshold: Number(p95),
                  unit: "ms",
                  severity: "ERROR",
                },
              ]
            : []),
          ...(errorRate
            ? [
                {
                  name: `Error rate under ${errorRate}%`,
                  metric: "error_rate",
                  operator: "lt",
                  threshold: Number(errorRate),
                  unit: "%",
                  severity: "ERROR",
                },
              ]
            : []),
        ],
      }),
    onSuccess: () => {
      setName("");
      queries.invalidateQueries({ queryKey: ["tests", projectId] });
    },
  });

  const start = useMutation({
    // The key makes a request that is sent twice -- a double click, a retry on
    // a bad connection -- start one load test and not two.
    mutationFn: (testId: string) =>
      api.post<Run>(`/api/v1/tests/${testId}/runs`, undefined, {
        "idempotency-key": newKey(),
      }),
    onSuccess: (run) => router.push(`/runs/${run.id}`),
  });

  const ready = (repos.data?.items.length ?? 0) > 0 && (pools.data?.items.length ?? 0) > 0;

  return (
    <Card title="Performance tests">
      {tests.data && tests.data.items.length > 0 ? (
        <ul className="mb-6 divide-y divide-line">
          {tests.data.items.map((test) => (
            <li key={test.id} className="flex items-baseline justify-between gap-4 py-2">
              <Link
                className="font-mono text-sm text-slate-200 hover:text-accent hover:underline"
                href={`/tests/${test.id}`}
              >
                {test.name}
              </Link>
              {mayRun ? (
                <button
                  className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent disabled:opacity-50"
                  onClick={() => start.mutate(test.id)}
                  disabled={start.isPending}
                >
                  {start.isPending ? "Starting…" : "Run"}
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <Empty>No tests yet.</Empty>
      )}

      {start.isError ? (
        <div className="mb-6 rounded-sm border border-fail/40 bg-fail/10 p-3 text-sm text-fail">
          <p>{(start.error as Error).message}</p>
          {/* Preflight refuses the whole run and names every failing check, so
              all of them are shown rather than the first. */}
          <ul className="mt-2 space-y-1 font-mono text-xs">
            {(start.error as { checks?: () => string[] }).checks?.().map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {!mayWrite ? null : ready ? (
        <Form submit="Create test" onSubmit={() => create.mutateAsync().then(() => undefined)}>
          <Input label="Name" value={name} onChange={setName} placeholder="Checkout at 500 users" />
          <div className="grid grid-cols-3 gap-3">
            <Input label="Virtual users" value={users} onChange={setUsers} type="number" />
            <Input label="Duration (s)" value={duration} onChange={setDuration} type="number" />
            <Input label="Ramp-up (s)" value={ramp} onChange={setRamp} type="number" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Input
              label="Fail if p95 reaches (ms)"
              value={p95}
              onChange={setP95}
              type="number"
              hint="Empty for no limit. Open the test to add others."
            />
            <Input
              label="Fail if errors reach (%)"
              value={errorRate}
              onChange={setErrorRate}
              type="number"
              hint="Empty for no limit."
            />
          </div>
          <Select
            label="Plan"
            value={repoId || (repos.data?.items[0]?.id ?? "")}
            onChange={setRepoId}
            options={(repos.data?.items ?? []).map((repo) => ({
              value: repo.id,
              label: `${repo.name} · ${repo.planPath}`,
            }))}
          />
          <Select
            label="Generator pool"
            value={poolId || (pools.data?.items[0]?.id ?? "")}
            onChange={setPoolId}
            options={(pools.data?.items ?? []).map((pool) => ({
              value: pool.id,
              label: `${pool.name} · up to ${pool.capacity} users`,
            }))}
          />
        </Form>
      ) : (
        <Empty>Connect a repository first, and make sure a generator pool exists.</Empty>
      )}
    </Card>
  );
}

/** Shown to everybody, because a refused run is why somebody comes looking. */
function Limits({ projectId }: { projectId: string }) {
  const queries = useQueryClient();
  const limits = useQuery({
    queryKey: ["limits", projectId],
    queryFn: () => api.get<ProjectLimits>(`/api/v1/projects/${projectId}/limits`),
  });
  const me = useQuery({ queryKey: ["me"], queryFn: () => api.get<Me>("/api/v1/auth/me") });
  if (limits.isError)
    return (
      <Card title="Limits">
        <Empty>Could not read the limits.</Empty>
      </Card>
    );
  if (!limits.data || !me.data) return null;
  const now = limits.data;
  return (
    <Card title="Limits">
      <dl className="mb-6 space-y-2 text-sm">
        <div>
          <dt className="text-muted">This project may send traffic to</dt>
          <dd className="break-words font-mono text-slate-200">
            {now.effectiveTargets.length > 0
              ? now.effectiveTargets.join(", ")
              : "nothing, so no test can run"}
          </dd>
        </div>
        <div>
          <dt className="text-muted">Virtual users running now</dt>
          <dd className="font-mono text-slate-200">
            {now.virtualUsersInUse}
            {now.maxVirtualUsers === null ? "" : ` of ${now.maxVirtualUsers}`}
          </dd>
        </div>
        <div>
          <dt className="text-muted">Longest test</dt>
          <dd className="font-mono text-slate-200">
            {now.maxDurationSeconds === null ? "no limit" : `${now.maxDurationSeconds} seconds`}
          </dd>
        </div>
      </dl>
      {me.data.orgRole === "ORG_ADMIN" ? (
        <LimitsForm
          key={limits.dataUpdatedAt}
          limits={now}
          save={async (body) => {
            await api.put(`/api/v1/projects/${projectId}/limits`, body);
            await queries.invalidateQueries({ queryKey: ["limits", projectId] });
          }}
        />
      ) : (
        <p className="text-sm text-muted">An administrator can change these.</p>
      )}
    </Card>
  );
}

function LimitsForm({
  limits,
  save,
}: {
  limits: ProjectLimits;
  save: (
    body: Pick<ProjectLimits, "targets" | "maxVirtualUsers" | "maxDurationSeconds">,
  ) => Promise<void>;
}) {
  const [own, setOwn] = useState(limits.targets !== null);
  const [targets, setTargets] = useState((limits.targets ?? []).join("\n"));
  const [users, setUsers] = useState(limits.maxVirtualUsers?.toString() ?? "");
  const [seconds, setSeconds] = useState(limits.maxDurationSeconds?.toString() ?? "");
  return (
    <Form
      submit="Save limits"
      onSubmit={() =>
        save({
          targets: own ? targets.split(/[\s,]+/).filter(Boolean) : null,
          maxVirtualUsers: users ? Number(users) : null,
          maxDurationSeconds: seconds ? Number(seconds) : null,
        })
      }
    >
      <label className="flex items-start gap-2 text-sm text-muted">
        <input
          type="checkbox"
          className="mt-1"
          checked={own}
          onChange={(event) => setOwn(event.target.checked)}
        />
        <span>Give this project its own targets, out of those the organisation permits</span>
      </label>
      {own ? (
        <label className="block text-sm text-muted">
          Targets, one on each line
          <textarea
            className="mt-1 h-24 w-full rounded-sm border border-line bg-ink px-3 py-2 font-mono text-sm text-slate-200"
            value={targets}
            onChange={(event) => setTargets(event.target.value)}
          />
        </label>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <Input
          label="Most virtual users at once"
          value={users}
          onChange={setUsers}
          type="number"
          hint="Over all its runs together. Empty for no limit."
        />
        <Input
          label="Longest test (s)"
          value={seconds}
          onChange={setSeconds}
          type="number"
          hint="Empty for no limit."
        />
      </div>
    </Form>
  );
}

export default function ProjectPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  const project = useProject(projectId);

  return (
    <main className="space-y-6">
      <div>
        <Link className="text-sm text-accent hover:underline" href="/projects">
          ← Projects
        </Link>
        <h1 className="mt-1 text-xl font-semibold text-slate-100">
          {project.data?.name ?? "Project"}
          {project.data?.access === "MEMBERS" ? (
            <span className="ml-3 text-xs font-normal text-muted">Members only</span>
          ) : null}
        </h1>
      </div>
      {project.isError ? (
        <Card>
          <Empty>{project.error.message}</Empty>
        </Card>
      ) : !project.data ? (
        <Empty>Loading…</Empty>
      ) : (
        <>
          <Repositories projectId={projectId} mayWrite={project.may("script.write")} />
          <Tests
            projectId={projectId}
            mayWrite={project.may("test.write")}
            mayRun={project.may("test.execute")}
          />
          <Limits projectId={projectId} />
          {project.may("project.admin") ? <Members projectId={projectId} /> : null}
        </>
      )}
    </main>
  );
}
