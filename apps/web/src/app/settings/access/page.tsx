"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Form, Input, Select } from "@/components/form";
import { Card, Empty } from "@/components/ui";
import { api } from "@/lib/api";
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
                className="rounded border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent"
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
                className="rounded border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent"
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
  const credentials = useQuery({
    queryKey: ["credentials"],
    queryFn: () => api.get<Paged<Credential>>("/api/v1/credentials?limit=200"),
  });
  const refresh = () => queries.invalidateQueries({ queryKey: ["credentials"] });

  const create = useMutation({
    mutationFn: () => api.post("/api/v1/credentials", { name, kind, secret }),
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
        <span className="font-mono">{"${NAME}"}</span>.
      </p>
      {credentials.data && credentials.data.items.length > 0 ? (
        <ul className="mb-6 divide-y divide-line">
          {credentials.data.items.map((item) => (
            <li key={item.id} className="flex items-baseline justify-between gap-4 py-2">
              <span className="font-mono text-sm text-slate-200">
                {item.name}
                <span className="ml-3 text-xs text-muted">
                  {KINDS.find((option) => option.value === item.kind)?.label}
                </span>
              </span>
              <button
                className="rounded border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent"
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
      {remove.isError ? (
        <p className="mb-4 text-sm text-fail">{(remove.error as Error).message}</p>
      ) : null}
      <Form
        submit="Store secret"
        onSubmit={async () => {
          await create.mutateAsync();
          setName("");
          setSecret("");
        }}
      >
        <Input label="Name" value={name} onChange={setName} placeholder="API_TOKEN" />
        <Select label="Kind" value={kind} onChange={setKind} options={KINDS} />
        <Input label="Value" value={secret} onChange={setSecret} type="password" />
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
      <Elements />
      <Secrets />
    </main>
  );
}
