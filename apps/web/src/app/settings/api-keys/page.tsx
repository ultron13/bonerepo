"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Form, Input, Select } from "@/components/form";
import { Card, Empty } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { useProjects } from "@/lib/projects";
import type { ApiKey, ApiKeyCreated, Page as Paged } from "@/lib/types";

/**
 * Two, not a checkbox for each scope. A key that can edit a threshold can make
 * a failing release pass, so what a pipeline needs is the obvious choice here,
 * and anything wider has to be asked for over the API.
 */
const ACCESS = [
  {
    value: "RUN",
    label: "Run tests — start a run and read its result",
    short: "Run tests",
    scopes: ["project.read", "test.read", "test.execute"],
  },
  {
    value: "READ",
    label: "Read only — read projects, scripts and results",
    short: "Read only",
    scopes: ["project.read", "script.read", "test.read"],
  },
];

const EXPIRY = [
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
  { value: "365", label: "1 year" },
  { value: "", label: "Never" },
];

function accessOf(scopes: string[]): string {
  // The rest does not matter then: it can make itself a key for anything.
  if (scopes.includes("admin.system")) return "Administers the organisation";
  const held = [...scopes].sort().join();
  const known = ACCESS.find((option) => [...option.scopes].sort().join() === held);
  // Made over the API with something else: say exactly what.
  return known?.short ?? scopes.join(", ");
}

/** Never by colour alone: the words say which of the three it is. */
function Expiry({ apiKey: { expiresAt, expiringSoon } }: { apiKey: ApiKey }) {
  if (expiresAt === null) return "Does not expire";
  const left = new Date(expiresAt).getTime() - new Date().getTime();
  if (left <= 0) return <span className="text-fail">Expired {day(expiresAt)}</span>;
  if (!expiringSoon) return `Expires ${day(expiresAt)}`;
  const days = Math.floor(left / 86_400_000);
  const when = days === 0 ? "in less than a day" : days === 1 ? "in 1 day" : `in ${days} days`;
  return (
    <span className="font-medium text-warn">
      Expires soon: {when}, on {day(expiresAt)}
    </span>
  );
}

/** A key outlasts whoever made it, and they may still have a copy. */
function Maker({ apiKey: { createdBy } }: { apiKey: ApiKey }) {
  if (createdBy === null) return null;
  if (createdBy.active) return <> · Made by {createdBy.name}</>;
  return (
    <>
      {" "}
      ·{" "}
      <span className="font-medium text-warn">
        Made by {createdBy.name}, who is deactivated. They may still have it
      </span>
    </>
  );
}

const day = (value: string) => new Date(value).toLocaleDateString();

function Secret({ created, onDone }: { created: ApiKeyCreated; onDone: () => void }) {
  const [copied, setCopied] = useState<boolean | null>(null);
  return (
    <div role="status" className="rounded-sm border border-accent/40 bg-accent/10 p-3">
      <p className="text-sm text-slate-200">
        {created.name} is ready. This key is shown once, so store it now, in your pipeline&apos;s
        secrets as <span className="font-mono">PLIMSOLL_API_KEY</span>.
      </p>
      <p className="my-3 select-all break-all font-mono text-sm text-accent">{created.secret}</p>
      <div className="flex flex-wrap items-center gap-3">
        <button
          className="rounded-sm bg-accent px-3 py-2 text-sm font-medium text-ink"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(created.secret);
              setCopied(true);
            } catch {
              // No clipboard outside https, or the browser said no.
              setCopied(false);
            }
          }}
        >
          Copy key
        </button>
        <button
          className="rounded-sm border border-line px-3 py-2 text-sm text-slate-300 hover:border-accent"
          onClick={onDone}
        >
          I have stored it
        </button>
        {copied === null ? null : (
          <span className="text-sm text-slate-300">
            {copied ? "Copied" : "Could not copy. Select the key and copy it yourself."}
          </span>
        )}
      </div>
    </div>
  );
}

function NewKey() {
  const queries = useQueryClient();
  const [name, setName] = useState("");
  const [access, setAccess] = useState("RUN");
  const [days, setDays] = useState("365");
  const [everywhere, setEverywhere] = useState(true);
  const [chosen, setChosen] = useState<string[]>([]);
  const projects = useProjects();
  // Here and nowhere else: a mutation would keep the secret in the query
  // client's cache after this page is gone.
  const [created, setCreated] = useState<ApiKeyCreated | null>(null);

  return (
    <Card title="New key">
      {created ? (
        // In place of the form, so that a second key cannot push the first off
        // the screen before anybody has stored it.
        <Secret created={created} onDone={() => setCreated(null)} />
      ) : (
        <Form
          submit="Create key"
          onSubmit={async () => {
            if (!name.trim()) throw new Error("Give the key a name.");
            if (!everywhere && chosen.length === 0) throw new Error("Choose a project.");
            setCreated(
              await api.post<ApiKeyCreated>("/api/v1/api-keys", {
                name: name.trim(),
                scopes: ACCESS.find((option) => option.value === access)?.scopes,
                expiresInDays: days ? Number(days) : null,
                projectIds: everywhere ? null : chosen,
              }),
            );
            setName("");
            setChosen([]);
            void queries.invalidateQueries({ queryKey: ["api-keys"] });
          }}
        >
          <Input
            label="Name"
            value={name}
            onChange={setName}
            placeholder="Checkout pipeline"
            hint="Say what will use it, so you know later what revoking it stops."
          />
          <Select label="Access" value={access} onChange={setAccess} options={ACCESS} />
          <Select
            label="Reaches"
            value={everywhere ? "ALL" : "SOME"}
            onChange={(value) => setEverywhere(value === "ALL")}
            options={[
              { value: "ALL", label: "Every project, and those to come" },
              { value: "SOME", label: "Only some projects" },
            ]}
          />
          {everywhere ? null : (
            <fieldset className="max-h-60 overflow-y-auto rounded-sm border border-line p-3">
              <legend className="px-1 text-sm text-muted">Projects</legend>
              {projects.error ? (
                <p className="text-sm text-fail">{projects.error.message}</p>
              ) : projects.options.length === 0 ? (
                <p className="text-sm text-muted">
                  {projects.loading ? "Loading…" : "There is no project yet."}
                </p>
              ) : null}
              {projects.options.map(({ value, label }) => (
                <label key={value} className="flex items-start gap-2 py-1 text-sm text-slate-300">
                  <input
                    type="checkbox"
                    className="mt-1"
                    checked={chosen.includes(value)}
                    onChange={(event) =>
                      setChosen(
                        event.target.checked
                          ? [...chosen, value]
                          : chosen.filter((other) => other !== value),
                      )
                    }
                  />
                  {label}
                </label>
              ))}
            </fieldset>
          )}
          <Select label="Expires after" value={days} onChange={setDays} options={EXPIRY} />
        </Form>
      )}
    </Card>
  );
}

function useKeys() {
  return useQuery({
    queryKey: ["api-keys"],
    queryFn: () => api.get<Paged<ApiKey>>("/api/v1/api-keys"),
  });
}

function Keys() {
  const queries = useQueryClient();
  const keys = useKeys();
  const projects = useProjects();
  const revoke = useMutation({
    mutationFn: (id: string) => api.delete(`/api/v1/api-keys/${id}`),
    onSuccess: () => queries.invalidateQueries({ queryKey: ["api-keys"] }),
  });

  if (keys.isError) {
    return <p className="py-6 text-center text-sm text-fail">{keys.error.message}</p>;
  }
  if (!keys.data) return <Empty>Loading…</Empty>;
  if (keys.data.items.length === 0) return <Empty>No keys yet.</Empty>;
  // By name, because the oldest keys are at the end of the list.
  const expiring = keys.data.items.filter((key) => key.expiringSoon);

  return (
    <>
      {revoke.isError ? (
        <p role="alert" className="mb-4 text-sm text-fail">
          {revoke.error.message}
        </p>
      ) : null}
      {expiring.length > 0 ? (
        <p className="mb-4 rounded-sm border border-warn/40 bg-warn/10 p-3 text-sm text-warn">
          About to expire: {expiring.map((key) => key.name).join(", ")}. Whatever uses it will stop
          working. Create a new key, store it in place of the old one, then revoke the old one.
        </p>
      ) : null}
      <ul className="divide-y divide-line">
        {keys.data.items.map((key) => (
          <li key={key.id} className="flex items-center justify-between gap-4 py-3">
            <div className="min-w-0">
              <p className="break-words text-sm text-slate-200">
                {key.name}
                <span className="ml-3 font-mono text-xs text-muted">{key.prefix}…</span>
              </p>
              <p className="mt-1 text-xs text-muted">
                {accessOf(key.scopes)} ·{" "}
                {key.projectIds
                  ? `Only ${key.projectIds.map(projects.nameOf).join(", ")}`
                  : "Every project"}{" "}
                · Created {day(key.createdAt)} ·{" "}
                {key.lastUsedAt ? `Last used ${day(key.lastUsedAt)}` : "Never used"} ·{" "}
                <Expiry apiKey={key} />
                <Maker apiKey={key} />
              </p>
            </div>
            <button
              className="shrink-0 rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent disabled:opacity-50"
              aria-label={`Revoke ${key.name}`}
              disabled={revoke.isPending}
              onClick={() => {
                if (
                  window.confirm(
                    `Revoke ${key.name}? Anything using it stops working at once, and it cannot be brought back.`,
                  )
                )
                  revoke.mutate(key.id);
              }}
            >
              Revoke
            </button>
          </li>
        ))}
      </ul>
    </>
  );
}

export default function ApiKeysPage() {
  const { error } = useKeys();
  const refused = error instanceof ApiError && error.status === 403;
  return (
    <main className="space-y-6">
      <div>
        <Link className="text-sm text-accent hover:underline" href="/">
          ← Runs
        </Link>
        <h1 className="mt-1 text-xl font-semibold text-slate-100">API keys</h1>
        <p className="mt-2 text-sm text-muted">
          For build pipelines and scripts, so that none of them needs a person&apos;s password.
        </p>
      </div>
      {refused ? (
        // No form that could only be refused.
        <Card>
          <Empty>Only an administrator can manage API keys.</Empty>
        </Card>
      ) : (
        <>
          <NewKey />
          <Card title="Keys">
            <Keys />
          </Card>
        </>
      )}
    </main>
  );
}
