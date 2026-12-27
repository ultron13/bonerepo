"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useState } from "react";

import { PlanAdvice } from "@/components/advice";
import { Arrivals, draftStages, lasting, readStages, SHAPES } from "@/components/arrivals";
import { Form, Input, Select } from "@/components/form";
import { Schedules } from "@/components/schedules";
import { Card, Empty, Status } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { describe, METRICS, OPERATORS, startingAt, unitOf } from "@/lib/rules";
import type {
  GeneratorPool,
  Me,
  Page as Paged,
  PerformanceTest,
  Preflight,
  Run,
  ScriptRepo,
  SlaRule,
} from "@/lib/types";

/** Numbers stay text while they are typed, or a cleared box becomes a zero. */
type Limit = Omit<SlaRule, "threshold" | "unit" | "entity"> & {
  key: number;
  threshold: string;
  unit: string;
  entity: string;
};

let lastKey = 0;

function draft(rule: SlaRule): Limit {
  return {
    ...rule,
    key: ++lastKey,
    threshold: String(rule.threshold),
    unit: unitOf(rule),
    entity: rule.entity ?? "",
  };
}

function LimitRow({
  limit,
  onChange,
  onRemove,
}: {
  limit: Limit;
  onChange: (limit: Limit) => void;
  onRemove: () => void;
}) {
  const change = (part: Partial<Limit>) => {
    const next = { ...limit, ...part };
    // A name nobody chose follows the numbers. Left behind, results would say
    // "p95 under 1000ms" about a limit of 500.
    if (!("name" in part) && limit.name === describe(limit)) next.name = describe(next);
    onChange(next);
  };
  const units = METRICS.find((item) => item.value === limit.metric)?.units ?? [];
  const offered = units.includes(limit.unit) ? units : [limit.unit, ...units];

  return (
    <li className="space-y-3 rounded border border-line p-3">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Select
          label="Measure"
          value={limit.metric}
          onChange={(metric) => {
            const measuredIn = METRICS.find((item) => item.value === metric)?.units ?? [];
            // From p95 to p99 the number still means something. To an error
            // rate it does not.
            if (measuredIn.join() === units.join()) return change({ metric });
            change({
              metric,
              unit: measuredIn[0] ?? "",
              threshold: startingAt(metric),
              // More throughput is better, and less of everything else.
              operator: metric === "throughput" ? "gt" : "lt",
            });
          }}
          options={METRICS}
        />
        <Select
          label="Must be"
          value={limit.operator}
          onChange={(operator) => change({ operator })}
          options={OPERATORS}
        />
        <Input
          label="Limit"
          type="number"
          value={limit.threshold}
          onChange={(threshold) => change({ threshold })}
        />
        <Select
          label="Unit"
          value={limit.unit}
          onChange={(unit) => change({ unit })}
          options={offered.map((unit) => ({ value: unit, label: unit }))}
        />
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Input
          label="Transaction"
          value={limit.entity}
          onChange={(entity) => change({ entity })}
          placeholder="The whole run"
          hint="Exactly as the plan names it, or empty for the whole run."
        />
        <Select
          label="When it is broken"
          value={limit.severity}
          onChange={(severity) => change({ severity: severity as Limit["severity"] })}
          options={[
            { value: "ERROR", label: "Fail the run" },
            { value: "WARNING", label: "Warn, and do not fail a build" },
          ]}
        />
      </div>
      <Input label="Name" value={limit.name} onChange={(name) => change({ name })} />
      <div className="flex items-center justify-between">
        <label className="flex items-center gap-2 text-sm text-slate-300">
          <input
            type="checkbox"
            checked={limit.enabled}
            onChange={(event) => change({ enabled: event.target.checked })}
          />
          Checked in every run
        </label>
        <button
          type="button"
          className="rounded border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent disabled:opacity-50"
          aria-label={`Remove ${limit.name}`}
          onClick={onRemove}
        >
          Remove
        </button>
      </div>
    </li>
  );
}

function Editor({
  test,
  repos,
  pools,
}: {
  test: PerformanceTest;
  repos: ScriptRepo[];
  pools: GeneratorPool[];
}) {
  const queries = useQueryClient();
  // Kept with the edit and not read from the query again: a refetch must not
  // make a stale edit look current, which is what the version is there to catch.
  const [version, setVersion] = useState(test.version);
  const [saved, setSaved] = useState(false);
  const [name, setName] = useState(test.name);
  const [duration, setDuration] = useState(String(test.configuration.durationSeconds));
  const [ramp, setRamp] = useState(String(test.configuration.rampUpSeconds));
  const [byRate, setByRate] = useState(Boolean(test.configuration.arrivals));
  const [stages, setStages] = useState(() =>
    draftStages(test.configuration.arrivals ?? SHAPES["Steady rate"] ?? []),
  );
  const [stopPercent, setStopPercent] = useState(
    test.configuration.stopOnErrorsPercent?.toString() ?? "",
  );
  const [stopSeconds, setStopSeconds] = useState(String(test.configuration.stopOnErrorsSeconds));
  const [allowRef, setAllowRef] = useState(test.configuration.allowRunRef);
  const [poolId, setPoolId] = useState(test.configuration.generatorPoolId);
  const [plans, setPlans] = useState(
    test.plans.map((plan) => ({
      ...plan,
      virtualUsers: String(plan.virtualUsers),
      pinnedRef: plan.pinnedRef ?? "",
    })),
  );
  const [limits, setLimits] = useState(() => test.slaRules.map(draft));

  const users = plans.reduce((sum, plan) => sum + Number(plan.virtualUsers), 0);
  const checked = limits.filter((limit) => limit.enabled).length;

  const setPlan = (index: number, part: Partial<(typeof plans)[number]>) =>
    setPlans(plans.map((plan, at) => (at === index ? { ...plan, ...part } : plan)));

  // One that is no longer listed is still what the test uses, and is not
  // silently swapped for whichever happens to be first.
  const withCurrent = (options: { value: string; label: string }[], current: string) =>
    options.some((option) => option.value === current)
      ? options
      : [{ value: current, label: "The current one" }, ...options];

  return (
    // Any change makes "Saved" untrue.
    <div onChange={() => setSaved(false)}>
      <Form
        submit="Save"
        onSubmit={async () => {
          setSaved(false);
          const names = limits.map((limit) => limit.name.trim());
          if (names.includes("")) throw new Error("Give every limit a name.");
          if (limits.some((limit) => limit.threshold.trim() === ""))
            throw new Error("Give every limit a number.");
          const twice = names.find((item, index) => names.indexOf(item) !== index);
          if (twice) throw new Error(`Two limits are called "${twice}". Results go by name.`);

          const answer = await api.patch<PerformanceTest>(`/api/v1/tests/${test.id}`, {
            version,
            name: name.trim(),
            configuration: {
              ...test.configuration,
              virtualUsers: users,
              durationSeconds: byRate ? lasting(stages) : Number(duration),
              rampUpSeconds: byRate ? 0 : Number(ramp),
              arrivals: byRate ? readStages(stages) : null,
              generatorPoolId: poolId,
              stopOnErrorsPercent: stopPercent.trim() ? Number(stopPercent) : null,
              stopOnErrorsSeconds: Number(stopSeconds),
              allowRunRef: allowRef,
            },
            plans: plans.map((plan) => ({
              ...plan,
              virtualUsers: Number(plan.virtualUsers),
              pinnedRef: plan.pinnedRef.trim() || null,
            })),
            slaRules: limits.map((limit) => ({
              name: limit.name.trim(),
              metric: limit.metric,
              entity: limit.entity.trim() || null,
              operator: limit.operator,
              threshold: Number(limit.threshold),
              unit: limit.unit,
              severity: limit.severity,
              enabled: limit.enabled,
            })),
          });
          queries.setQueryData(["test", test.id], answer);
          void queries.invalidateQueries({ queryKey: ["tests", test.projectId] });
          setVersion(answer.version);
          setSaved(true);
        }}
      >
        <Card title="Load">
          <div className="space-y-4">
            <Input label="Test name" value={name} onChange={setName} />
            {plans.map((plan, index) => (
              <div key={index} className="grid gap-3 sm:grid-cols-3">
                <Select
                  label={plans.length > 1 ? `Plan ${index + 1}` : "Plan"}
                  value={plan.scriptRepoId}
                  onChange={(scriptRepoId) => setPlan(index, { scriptRepoId })}
                  options={withCurrent(
                    repos.map((repo) => ({
                      value: repo.id,
                      label: `${repo.name} · ${repo.planPath}`,
                    })),
                    plan.scriptRepoId,
                  )}
                />
                <Input
                  label="Branch, tag or commit"
                  value={plan.pinnedRef}
                  onChange={(pinnedRef) => setPlan(index, { pinnedRef })}
                  placeholder={
                    repos.find((repo) => repo.id === plan.scriptRepoId)?.defaultRef ?? "main"
                  }
                  hint="Empty for the repository's default."
                />
                <Input
                  label={byRate ? "Most users at once" : "Virtual users"}
                  type="number"
                  value={plan.virtualUsers}
                  onChange={(virtualUsers) => setPlan(index, { virtualUsers })}
                  hint={
                    byRate
                      ? "The run stops above this. Allow for a stall: 50 a second for ten seconds is 500."
                      : plans.length > 1
                        ? `${users} in all`
                        : undefined
                  }
                />
              </div>
            ))}
            <Select
              label="Kind of load"
              value={byRate ? "rate" : "users"}
              onChange={(kind) => setByRate(kind === "rate")}
              options={[
                { value: "users", label: "A number of users, who each wait for an answer" },
                { value: "rate", label: "New users at a rate: steady, in steps, or a spike" },
              ]}
            />
            {byRate ? (
              <Arrivals
                stages={stages}
                onChange={(next) => {
                  setStages(next);
                  setSaved(false);
                }}
              />
            ) : (
              <div className="grid grid-cols-2 gap-3">
                <Input
                  label="Duration (s)"
                  type="number"
                  value={duration}
                  onChange={setDuration}
                />
                <Input label="Ramp-up (s)" type="number" value={ramp} onChange={setRamp} />
              </div>
            )}
            <Select
              label="Generator pool"
              value={poolId}
              onChange={setPoolId}
              options={withCurrent(
                pools.map((pool) => ({
                  value: pool.id,
                  label: `${pool.name} · up to ${pool.capacity} users`,
                })),
                poolId,
              )}
            />
          </div>
        </Card>

        <Card title="Stop early">
          <p className="mb-4 text-sm text-muted">
            Ends the load, and fails the run, when the service being tested keeps failing.
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <Input
              label="Stop when more than this many requests fail (%)"
              type="number"
              value={stopPercent}
              onChange={setStopPercent}
              placeholder="Never"
              hint="Empty to never stop early, such as when looking for where a service breaks."
            />
            <Input
              label="For this long, in a row (s)"
              type="number"
              value={stopSeconds}
              onChange={setStopSeconds}
            />
          </div>
          {stopPercent.trim() ? null : (
            <p className="mt-3 rounded border border-warn/40 bg-warn/10 p-3 text-sm text-warn">
              The load will carry on for its full duration even if the service goes down.
            </p>
          )}
        </Card>

        <Card title="Pipelines">
          <label className="flex items-start gap-3 text-sm text-slate-200">
            <input
              type="checkbox"
              className="mt-1"
              checked={allowRef}
              onChange={(event) => setAllowRef(event.target.checked)}
            />
            <span>
              Let a pipeline choose the commit
              <span className="mt-1 block text-muted">
                Needed to test the change a build is about, and not only what is already on the
                branch above.
              </span>
            </span>
          </label>
          {allowRef ? (
            <p className="mt-3 rounded border border-warn/40 bg-warn/10 p-3 text-sm text-warn">
              A plan can read the stored variables it names. Anybody holding a key that runs tests
              can now run any commit in the plan&apos;s repository, so do not build pull requests
              from strangers.
            </p>
          ) : null}
        </Card>

        <Card title="Limits">
          {checked === 0 ? (
            <p className="mb-4 rounded border border-warn/40 bg-warn/10 p-3 text-sm text-warn">
              No limit is checked, so every run that completes will pass, however slow it was.
            </p>
          ) : null}
          <ul className="space-y-3">
            {limits.map((limit) => (
              <LimitRow
                key={limit.key}
                limit={limit}
                onChange={(next) =>
                  setLimits(limits.map((item) => (item.key === next.key ? next : item)))
                }
                onRemove={() => {
                  setSaved(false);
                  setLimits(limits.filter((item) => item.key !== limit.key));
                }}
              />
            ))}
          </ul>
          <button
            type="button"
            className="mt-3 rounded border border-line px-3 py-2 text-sm text-slate-300 hover:border-accent disabled:opacity-50"
            onClick={() => {
              setSaved(false);
              const fresh = {
                metric: "p95",
                entity: null,
                operator: "lt",
                threshold: 1000,
                unit: "ms",
                severity: "ERROR" as const,
                enabled: true,
              };
              setLimits([...limits, draft({ ...fresh, name: describe(fresh) })]);
            }}
          >
            Add a limit
          </button>
        </Card>
      </Form>
      <p role="status" className="mt-3 text-sm text-pass">
        {saved ? "Saved. The next run uses it; runs that already started do not." : ""}
      </p>
    </div>
  );
}

/** The same load, plan and limits, to change without touching the one that is there. */
function Copy({ test }: { test: PerformanceTest }) {
  const router = useRouter();
  const copy = useMutation({
    mutationFn: () =>
      api.post<PerformanceTest>(`/api/v1/tests/${test.id}/copy`, {
        name: `${test.name.slice(0, 240)} (copy)`,
      }),
    onSuccess: (made) => router.push(`/tests/${made.id}`),
  });
  return (
    <div className="flex items-center gap-3">
      {copy.isError ? (
        <p className="text-sm text-fail">{(copy.error as Error).message}</p>
      ) : null}
      <button
        className="rounded border border-line px-3 py-1.5 text-sm text-slate-200 hover:border-accent disabled:opacity-50"
        disabled={copy.isPending}
        onClick={() => copy.mutate()}
      >
        {copy.isPending ? "Copying…" : "Copy this test"}
      </button>
    </div>
  );
}

/** Everything that would refuse a run, and what would spoil its numbers. Nothing is sent. */
function ReadPlan({ testId }: { testId: string }) {
  const read = useMutation({
    mutationFn: () => api.post<Preflight>(`/api/v1/tests/${testId}/validate`, {}),
  });
  const wrong = read.data?.checks.filter((check) => check.status === "FAIL") ?? [];
  const advice = read.data?.advice ?? [];
  return (
    <section aria-label="Before you run" className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <button
          className="rounded border border-line px-3 py-1.5 text-sm text-slate-200 hover:border-accent disabled:opacity-50"
          disabled={read.isPending}
          onClick={() => read.mutate()}
        >
          {read.isPending ? "Reading the plan…" : "Look for problems"}
        </button>
        <span className="text-xs text-muted">
          Reads the saved plan and says what would stop a run or spoil its numbers. Sends nothing.
        </span>
      </div>
      <div aria-live="polite" className="space-y-3">
        {read.isError ? <p className="text-sm text-fail">{read.error.message}</p> : null}
        {read.data?.ok ? (
          <p className="flex items-center gap-2 text-sm text-slate-300">
            <Status value="PASS" />
            {advice.length > 0 ? "It can run." : "It can run, and there is nothing to advise."}
          </p>
        ) : null}
        {wrong.length > 0 ? (
          <Card title="What stops a run">
            <ul className="list-disc space-y-2 pl-5 text-sm text-fail">
              {wrong.map((check) => (
                <li key={check.code}>{check.detail}</li>
              ))}
            </ul>
          </Card>
        ) : null}
        <PlanAdvice title="What could spoil the numbers" items={advice} />
      </div>
    </section>
  );
}

/** One user, once. What is saved is what is checked. */
function CheckPlan({ test }: { test: PerformanceTest }) {
  const router = useRouter();
  const check = useMutation({
    mutationFn: () => api.post<Run>(`/api/v1/tests/${test.id}/runs`, { check: true }),
    onSuccess: (run) => router.push(`/runs/${run.id}`),
  });
  return (
    <div className="flex flex-wrap items-center justify-end gap-3">
      {check.isError ? (
        <p role="alert" className="text-sm text-fail">
          {[check.error.message, ...(check.error instanceof ApiError ? check.error.checks() : [])].join(" ")}
        </p>
      ) : null}
      <button
        className="rounded border border-line px-3 py-1.5 text-sm text-slate-200 hover:border-accent disabled:opacity-50"
        title="One user goes through the saved plan once, and you see what was sent and answered."
        disabled={check.isPending}
        onClick={() => check.mutate()}
      >
        {check.isPending ? "Starting…" : "Check the plan"}
      </button>
    </div>
  );
}

export default function TestPage({ params }: { params: Promise<{ testId: string }> }) {
  const { testId } = use(params);

  // Never from the cache: an edit that starts from an old copy is refused when
  // it is saved, which is a poor time to find out.
  const test = useQuery({
    queryKey: ["test", testId],
    queryFn: () => api.get<PerformanceTest>(`/api/v1/tests/${testId}`),
    gcTime: 0,
  });
  const projectId = test.data?.projectId;
  const repos = useQuery({
    queryKey: ["repos", projectId],
    queryFn: () => api.get<Paged<ScriptRepo>>(`/api/v1/projects/${projectId}/script-repos`),
    enabled: projectId !== undefined,
  });
  const pools = useQuery({
    queryKey: ["pools"],
    queryFn: () => api.get<Paged<GeneratorPool>>("/api/v1/generator-pools?limit=100"),
  });
  const me = useQuery({ queryKey: ["me"], queryFn: () => api.get<Me>("/api/v1/auth/me") });

  const error = test.error ?? repos.error ?? pools.error ?? me.error;
  const mayEdit = me.data?.orgRole === "ORG_ADMIN" || me.data?.orgRole === "PERFORMANCE_ENGINEER";

  return (
    <main className="space-y-6">
      <div>
        <Link
          className="text-sm text-accent hover:underline"
          href={projectId ? `/projects/${projectId}` : "/projects"}
        >
          ← Project
        </Link>
        <div className="mt-1 flex flex-wrap items-baseline justify-between gap-3">
          <h1 className="text-xl font-semibold text-slate-100">{test.data?.name ?? "Test"}</h1>
          <div className="flex flex-wrap items-center gap-3">
            {test.data ? <CheckPlan test={test.data} /> : null}
            {mayEdit && test.data ? <Copy test={test.data} /> : null}
          </div>
        </div>
      </div>
      {test.data && repos.data && pools.data && me.data ? (
        <>
          {mayEdit ? null : (
            <p className="text-sm text-muted">
              You can see this test but not change it. An administrator or a performance engineer
              can.
            </p>
          )}
          {mayEdit ? <ReadPlan testId={testId} /> : null}
          <fieldset disabled={!mayEdit} className="min-w-0">
            <legend className="sr-only">Load and limits</legend>
            <Editor test={test.data} repos={repos.data.items} pools={pools.data.items} />
          </fieldset>
          <Schedules testId={testId} mayEdit={mayEdit} />
        </>
      ) : error ? (
        <p className="py-6 text-center text-sm text-fail">{error.message}</p>
      ) : (
        <Empty>Loading…</Empty>
      )}
    </main>
  );
}
