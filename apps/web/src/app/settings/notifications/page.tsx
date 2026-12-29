"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Form, Input, Select } from "@/components/form";
import { Card, Empty } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import type { Channel, Page as Paged, Project } from "@/lib/types";

const PATH = "/api/v1/notification-channels";
const BUTTON =
  "shrink-0 rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent disabled:opacity-50";

const KINDS = [
  { value: "slack", label: "Slack" },
  { value: "teams", label: "Microsoft Teams" },
  { value: "email", label: "Email" },
];
const TARGETS: Record<
  string,
  { label: string; placeholder: string; hint: string }
> = {
  slack: {
    label: "Webhook address",
    placeholder: "https://hooks.slack.com/services/…",
    hint: "In Slack: create an app, turn on Incoming Webhooks, and add one to a channel. Stored encrypted, and not shown again.",
  },
  teams: {
    label: "Workflow address",
    placeholder: "https://….logic.azure.com/workflows/…",
    hint: "In Teams, on the channel: Workflows, then the one that posts when a webhook request is received. Stored encrypted, and not shown again.",
  },
  email: {
    label: "Addresses",
    placeholder: "team@example.com, lead@example.com",
    hint: "Separated by commas.",
  },
};
const TELL = [
  { value: "PROBLEMS", label: "Problems only" },
  { value: "EVERYTHING", label: "Every run" },
];

function useChannels() {
  return useQuery({
    queryKey: ["channels"],
    queryFn: () => api.get<Paged<Channel>>(PATH),
    refetchInterval: 10_000,
  });
}

function useProjects() {
  return useQuery({
    queryKey: ["projects", "all"],
    queryFn: () => api.get<Paged<Project>>("/api/v1/projects?limit=200"),
  });
}

function NewChannel() {
  const queries = useQueryClient();
  const projects = useProjects();
  const [name, setName] = useState("");
  const [kind, setKind] = useState("slack");
  const [target, setTarget] = useState("");
  const [projectId, setProjectId] = useState("");
  const [tell, setTell] = useState("PROBLEMS");
  const asked = TARGETS[kind] ?? TARGETS.slack!;

  return (
    <Card title="Tell somebody">
      <Form
        submit="Send a first message and add"
        onSubmit={async () => {
          if (!name.trim()) throw new Error("Give it a name.");
          await api.post<Channel>(PATH, {
            name: name.trim(),
            kind,
            target: target.trim(),
            projectId: projectId || null,
            tell,
          });
          setName("");
          setTarget("");
          void queries.invalidateQueries({ queryKey: ["channels"] });
        }}
      >
        <Input
          label="Name"
          value={name}
          onChange={setName}
          placeholder="Performance team"
        />
        <Select
          label="Where"
          value={kind}
          onChange={(value) => {
            setKind(value);
            setTarget("");
          }}
          options={KINDS}
        />
        <Input
          label={asked.label}
          type={kind === "email" ? "text" : "password"}
          value={target}
          onChange={setTarget}
          placeholder={asked.placeholder}
          hint={asked.hint}
        />
        <Select
          label="About"
          value={projectId}
          onChange={setProjectId}
          options={[
            { value: "", label: "Every project" },
            ...(projects.data?.items ?? []).map((project) => ({
              value: project.id,
              label: project.name,
            })),
          ]}
        />
        <Select
          label="Tell them of"
          value={tell}
          onChange={setTell}
          options={TELL}
        />
      </Form>
    </Card>
  );
}

function Channels() {
  const queries = useQueryClient();
  const list = useChannels();
  const projects = useProjects();
  const refresh = () => queries.invalidateQueries({ queryKey: ["channels"] });
  const check = useMutation({
    mutationFn: (id: string) => api.post<Channel>(`${PATH}/${id}/test`, {}),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.delete(`${PATH}/${id}`),
    onSuccess: refresh,
  });

  if (list.isError) {
    return (
      <p className="py-6 text-center text-sm text-fail">{list.error.message}</p>
    );
  }
  if (!list.data) return <Empty>Loading…</Empty>;
  if (list.data.items.length === 0) return <Empty>Nobody is told yet.</Empty>;
  const failed = check.error ?? remove.error;
  const about = (id: string | null) =>
    id
      ? (projects.data?.items.find((item) => item.id === id)?.name ??
        "one project")
      : "every project";

  return (
    <>
      {failed ? (
        <p role="alert" className="mb-4 text-sm text-fail">
          {failed.message}
        </p>
      ) : null}
      <ul className="divide-y divide-line">
        {list.data.items.map((channel) => (
          <li
            key={channel.id}
            className="flex items-center justify-between gap-4 py-3"
          >
            <div className="min-w-0">
              <p className="break-words text-sm text-slate-200">
                {channel.name}
              </p>
              <p className="mt-1 break-all text-xs text-muted">
                {channel.shown},{" "}
                {channel.tell === "PROBLEMS" ? "problems" : "every run"} in{" "}
                {about(channel.projectId)}
              </p>
              {channel.lastError ? (
                <p className="mt-1 text-xs text-fail">
                  The last message did not arrive. {channel.lastError}
                </p>
              ) : channel.lastSentAt ? (
                <p className="mt-1 text-xs text-muted">
                  Last sent {new Date(channel.lastSentAt).toLocaleString()}
                </p>
              ) : null}
            </div>
            <div className="flex gap-2">
              <button
                className={BUTTON}
                aria-label={`Send a message to ${channel.name}`}
                disabled={check.isPending}
                onClick={() => check.mutate(channel.id)}
              >
                Try it
              </button>
              <button
                className={BUTTON}
                aria-label={`Remove ${channel.name}`}
                disabled={remove.isPending}
                onClick={() => {
                  if (window.confirm(`Stop telling ${channel.name}?`))
                    remove.mutate(channel.id);
                }}
              >
                Remove
              </button>
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}

export default function NotificationsPage() {
  const { error } = useChannels();
  const refused = error instanceof ApiError && error.status === 403;
  return (
    <main className="space-y-6">
      <div>
        <Link className="text-sm text-accent hover:underline" href="/">
          ← Runs
        </Link>
        <h1 className="mt-1 text-xl font-semibold text-slate-100">
          Notifications
        </h1>
        <p className="mt-2 text-sm text-muted">
          When a run ends, these are told how: which limits broke, by how much,
          and where to look. A problem is a broken limit, a warning, or a run
          that could not run or proved nothing.
        </p>
      </div>
      {refused ? (
        <Card>
          <Empty>Only an administrator can choose who is told.</Empty>
        </Card>
      ) : (
        <>
          <NewChannel />
          <Card title="Who is told">
            <Channels />
          </Card>
        </>
      )}
    </main>
  );
}
