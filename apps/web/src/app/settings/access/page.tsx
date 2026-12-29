"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Form, Input, Lines, Select } from "@/components/form";
import { Card, Empty } from "@/components/ui";
import { api } from "@/lib/api";
import { useProjects } from "@/lib/projects";
import type { Credential, Page as Paged, TargetPolicy } from "@/lib/types";

const KINDS = [
  { value: "VARIABLE", label: "Plan variable" },
  { value: "GIT_TOKEN", label: "Git access token" },
  { value: "GIT_SSH_KEY", label: "Git SSH key" },
];

function Targets() {
  const queries = useQueryClient();
  const [entry, setEntry] = useState("");
  const policy = useQuery({
    queryKey: ["target-policy"],
    queryFn: () => api.get<TargetPolicy>("/api/v1/target-policy"),
  });
  const allowlist = policy.data?.allowlist ?? [];

  const replace = useMutation({
    mutationFn: (next: string[]) => api.put("/api/v1/target-policy", { allowlist: next }),
    onSuccess: () => queries.invalidateQueries({ queryKey: ["target-policy"] }),
  });

  return (
    <Card title="Permitted targets">
      <p className="mb-4 text-sm text-muted">
        A test may send traffic only to these. An empty list permits nothing. Add only systems you
        are authorised to load test.
      </p>
      {allowlist.length > 0 ? (
        <ul className="mb-6 divide-y divide-line">
          {allowlist.map((item) => (
            <li key={item} className="flex items-baseline justify-between gap-4 py-2">
              <span className="font-mono text-sm text-slate-200">{item}</span>
              <button
                className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent"
                aria-label={`Remove ${item}`}
                disabled={replace.isPending}
                onClick={() => replace.mutate(allowlist.filter((other) => other !== item))}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <Empty>Nothing is permitted, so no test can run.</Empty>
      )}
      {policy.data ? (
        <Form
          submit="Permit target"
          onSubmit={async () => {
            await replace.mutateAsync([...allowlist, entry.trim()]);
            setEntry("");
          }}
        >
          <Input
            label="Host, domain, or network"
            value={entry}
            onChange={setEntry}
            placeholder="staging.example.com"
            hint=".example.com covers its subdomains; 10.20.0.0/16 covers a network."
          />
        </Form>
      ) : null}
    </Card>
  );
}

/** Ceilings that no project, and no test, can go over. */
function Limits() {
  const queries = useQueryClient();
  const policy = useQuery({
    queryKey: ["target-policy"],
    queryFn: () => api.get<TargetPolicy>("/api/v1/target-policy"),
  });
  if (!policy.data) return null;
  return (
    <LimitsForm
      // A new version is somebody's change, and is what the form then starts from.
      key={policy.data.version}
      policy={policy.data}
      onSaved={() => queries.invalidateQueries({ queryKey: ["target-policy"] })}
    />
  );
}

function LimitsForm({ policy, onSaved }: { policy: TargetPolicy; onSaved: () => void }) {
  const [users, setUsers] = useState(policy.maxVirtualUsers?.toString() ?? "");
  const [seconds, setSeconds] = useState(policy.maxDurationSeconds?.toString() ?? "");
  const [need, setNeed] = useState(policy.projectsNeedTargets);
  return (
    <Card title="Limits for the organisation">
      <Form
        submit="Save limits"
        onSubmit={async () => {
          await api.put("/api/v1/target-policy", {
            allowlist: policy.allowlist,
            maxVirtualUsers: users ? Number(users) : null,
            maxDurationSeconds: seconds ? Number(seconds) : null,
            projectsNeedTargets: need,
          });
          onSaved();
        }}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <Input
            label="Most virtual users at once"
            value={users}
            onChange={setUsers}
            type="number"
            hint="Over every run together. Empty for no limit."
          />
          <Input
            label="Longest test (s)"
            value={seconds}
            onChange={setSeconds}
            type="number"
            hint="Empty for no limit."
          />
        </div>
        <label className="flex items-start gap-2 text-sm text-muted">
          <input
            type="checkbox"
            className="mt-1"
            checked={need}
            onChange={(event) => setNeed(event.target.checked)}
          />
          <span>
            A project can reach nothing until it is given targets. Otherwise a new project can reach
            everything permitted above.
          </span>
        </label>
      </Form>
    </Card>
  );
}

/** Elements a plan may use although Plimsoll does not know what they do. */
function Elements() {
  const queries = useQueryClient();
  const [name, setName] = useState("");
  const policy = useQuery({
    queryKey: ["target-policy"],
    queryFn: () => api.get<TargetPolicy>("/api/v1/target-policy"),
  });
  const permitted = policy.data?.allowedElements ?? [];
  const replace = useMutation({
    mutationFn: (next: string[]) =>
      api.put("/api/v1/target-policy", {
        allowlist: policy.data?.allowlist ?? [],
        allowedElements: next,
      }),
    onSuccess: () => queries.invalidateQueries({ queryKey: ["target-policy"] }),
  });

  return (
    <Card title="Permitted plan elements">
      <p className="mb-4 text-sm text-muted">
        JMeter&apos;s own elements need no permission. A plugin, a program to start, or another plan
        to load does, by the name that a refused test shows. Whatever it is, it reaches only the
        permitted targets above.
      </p>
      {permitted.length > 0 ? (
        <ul className="mb-6 divide-y divide-line">
          {permitted.map((item) => (
            <li key={item} className="flex items-baseline justify-between gap-4 py-2">
              <span className="break-all font-mono text-sm text-slate-200">{item}</span>
              <button
                className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent"
                aria-label={`Remove ${item}`}
                disabled={replace.isPending}
                onClick={() => replace.mutate(permitted.filter((other) => other !== item))}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {policy.data ? (
        <Form
          submit="Permit element"
          onSubmit={async () => {
            await replace.mutateAsync([...permitted, name.trim()]);
            setName("");
          }}
        >
          <Input
            label="Element"
            value={name}
            onChange={setName}
            placeholder="kg.apc.jmeter.timers.VariableThroughputTimer"
          />
        </Form>
      ) : null}
    </Card>
  );
}

function Secrets() {
  const queries = useQueryClient();
  const [name, setName] = useState("");
  const [kind, setKind] = useState("VARIABLE");
  const [secret, setSecret] = useState("");
  const [projectId, setProjectId] = useState("");
  const [hostKeys, setHostKeys] = useState("");
  const projects = useProjects();
  const credentials = useQuery({
    queryKey: ["credentials"],
    queryFn: () => api.get<Paged<Credential>>("/api/v1/credentials?limit=200"),
  });
  const refresh = () => queries.invalidateQueries({ queryKey: ["credentials"] });

  const create = useMutation({
    mutationFn: () =>
      api.post("/api/v1/credentials", {
        name,
        kind,
        secret,
        projectId: projectId || null,
        hostKeys: kind === "GIT_SSH_KEY" && hostKeys.trim() ? hostKeys.trim().split("\n") : null,
      }),
    onSuccess: refresh,
  });
  const forget = useMutation({
    mutationFn: (id: string) => api.delete(`/api/v1/credentials/${id}/host-keys`),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.delete(`/api/v1/credentials/${id}`),
    onSuccess: refresh,
  });

  return (
    <Card title="Secrets">
      <p className="mb-4 text-sm text-muted">
        Stored encrypted and never shown again. A plan reads a variable as{" "}
        <span className="font-mono">{"${NAME}"}</span>. One for a project can be used from there and
        nowhere else, and comes before a shared one of the same name.
      </p>
      {credentials.data && credentials.data.items.length > 0 ? (
        <ul className="mb-6 divide-y divide-line">
          {credentials.data.items.map((item) => (
            <li key={item.id} className="flex items-baseline justify-between gap-4 py-2">
              <span className="font-mono text-sm text-slate-200">
                {item.name}
                <span className="ml-3 text-xs text-muted">
                  {KINDS.find((option) => option.value === item.kind)?.label} ·{" "}
                  {item.projectId ? `Only ${projects.nameOf(item.projectId)}` : "Every project"}
                </span>
                {item.kind === "GIT_SSH_KEY" ? (
                  <span className="mt-1 block break-all text-xs text-muted">
                    {item.hostKeys ? (
                      <>
                        Git host known by {item.hostKeys.join(", ")}
                        <button
                          className="ml-3 text-accent hover:underline disabled:opacity-50"
                          aria-label={`Forget the host keys of ${item.name}`}
                          disabled={forget.isPending}
                          onClick={() => {
                            if (
                              window.confirm(
                                "Do this only when the Git host says that it has new keys. What it shows next is trusted from then on.",
                              )
                            )
                              forget.mutate(item.id);
                          }}
                        >
                          Forget
                        </button>
                      </>
                    ) : (
                      "Git host not known yet. What it shows the first time is remembered."
                    )}
                  </span>
                ) : null}
              </span>
              <button
                className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent"
                aria-label={`Delete ${item.name}`}
                disabled={remove.isPending}
                onClick={() => {
                  if (window.confirm(`Delete ${item.name}? It cannot be recovered.`))
                    remove.mutate(item.id);
                }}
              >
                Delete
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <Empty>No secrets stored.</Empty>
      )}
      {[remove, forget].map((asked, at) =>
        asked.isError ? (
          <p key={at} className="mb-4 text-sm text-fail">
            {(asked.error as Error).message}
          </p>
        ) : null,
      )}
      <Form
        submit="Store secret"
        onSubmit={async () => {
          await create.mutateAsync();
          setName("");
          setSecret("");
          setHostKeys("");
        }}
      >
        <Input label="Name" value={name} onChange={setName} placeholder="API_TOKEN" />
        <Select label="Kind" value={kind} onChange={setKind} options={KINDS} />
        <Select
          label="Who can use it"
          value={projectId}
          onChange={setProjectId}
          options={[{ value: "", label: "Every project" }, ...projects.options]}
        />
        {projects.error ? <p className="text-sm text-fail">{projects.error.message}</p> : null}
        {kind === "GIT_SSH_KEY" ? (
          <>
            <Lines
              label="Private key"
              value={secret}
              onChange={setSecret}
              hint="All of the file, with its first and last line. It must have no passphrase."
            />
            <Lines
              label="Host keys (optional)"
              value={hostKeys}
              onChange={setHostKeys}
              placeholder="git.example.com ssh-ed25519 AAAA..."
              hint="As the Git host publishes them, or from ssh-keyscan. Left empty, what it shows the first time is remembered."
            />
          </>
        ) : (
          <Input label="Value" value={secret} onChange={setSecret} type="password" />
        )}
      </Form>
    </Card>
  );
}

export default function AccessPage() {
  return (
    <main className="space-y-6">
      <div>
        <Link className="text-sm text-accent hover:underline" href="/">
          ← Runs
        </Link>
        <h1 className="mt-1 text-xl font-semibold text-slate-100">Targets and secrets</h1>
      </div>
      <Targets />
      <Limits />
      <Elements />
      <Secrets />
    </main>
  );
}
