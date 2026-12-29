"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Form, Input } from "@/components/form";
import { Card, Empty } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import type { Destination, Page as Paged } from "@/lib/types";

const PATH = "/api/v1/result-destinations";
const BUTTON =
  "shrink-0 rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent disabled:opacity-50";

function useDestinations() {
  return useQuery({
    queryKey: ["destinations"],
    queryFn: () => api.get<Paged<Destination>>(PATH),
    // It changes by itself while a test runs.
    refetchInterval: 10_000,
  });
}

function NewDestination() {
  const queries = useQueryClient();
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");

  return (
    <Card title="Send results to InfluxDB">
      <Form
        submit="Check and add"
        onSubmit={async () => {
          if (!name.trim()) throw new Error("Give it a name.");
          await api.post<Destination>(PATH, {
            name: name.trim(),
            url: url.trim(),
            token: token || null,
          });
          setName("");
          setUrl("");
          setToken("");
          void queries.invalidateQueries({ queryKey: ["destinations"] });
        }}
      >
        <Input label="Name" value={name} onChange={setName} placeholder="Team Grafana" />
        <Input
          label="Write address"
          value={url}
          onChange={setUrl}
          placeholder="https://influx.example.com/api/v2/write?org=team&bucket=jmeter"
          hint="The same address JMeter's own listener takes. For InfluxDB 1: https://…/write?db=jmeter"
        />
        <Input
          label="Token"
          type="password"
          value={token}
          onChange={setToken}
          hint="One that may write there. For InfluxDB 1 with a password: user:password. Stored encrypted, and not shown again."
        />
      </Form>
    </Card>
  );
}

function State({ destination }: { destination: Destination }) {
  const sent = destination.lastSentAt
    ? `Last sent ${new Date(destination.lastSentAt).toLocaleString()}`
    : "Nothing sent yet";
  if (!destination.lastError) return <span>{sent}</span>;
  return (
    <span className="text-fail">
      Not working: {destination.lastError} {sent}. It is tried again by itself, for a day after a
      run ends.
    </span>
  );
}

function Destinations() {
  const queries = useQueryClient();
  const list = useDestinations();
  const refresh = () => queries.invalidateQueries({ queryKey: ["destinations"] });
  const check = useMutation({
    mutationFn: (id: string) => api.post<Destination>(`${PATH}/${id}/test`, {}),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.delete(`${PATH}/${id}`),
    onSuccess: refresh,
  });

  if (list.isError) {
    return <p className="py-6 text-center text-sm text-fail">{list.error.message}</p>;
  }
  if (!list.data) return <Empty>Loading…</Empty>;
  if (list.data.items.length === 0)
    return <Empty>Results are kept here, and sent nowhere else.</Empty>;
  const failed = check.error ?? remove.error;

  return (
    <>
      {failed ? (
        <p role="alert" className="mb-4 text-sm text-fail">
          {failed.message}
        </p>
      ) : null}
      <ul className="divide-y divide-line">
        {list.data.items.map((destination) => (
          <li key={destination.id} className="flex items-center justify-between gap-4 py-3">
            <div className="min-w-0">
              <p className="break-words text-sm text-slate-200">{destination.name}</p>
              <p className="mt-1 break-all font-mono text-xs text-muted">{destination.url}</p>
              <p className="mt-1 text-xs text-muted">
                <State destination={destination} />
              </p>
            </div>
            <div className="flex gap-2">
              <button
                className={BUTTON}
                aria-label={`Check ${destination.name}`}
                disabled={check.isPending}
                onClick={() => check.mutate(destination.id)}
              >
                Check now
              </button>
              <button
                className={BUTTON}
                aria-label={`Remove ${destination.name}`}
                disabled={remove.isPending}
                onClick={() => {
                  if (window.confirm(`Stop sending results to ${destination.name}?`))
                    remove.mutate(destination.id);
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

export default function DestinationsPage() {
  const { error } = useDestinations();
  const refused = error instanceof ApiError && error.status === 403;
  return (
    <main className="space-y-6">
      <div>
        <Link className="text-sm text-accent hover:underline" href="/">
          ← Runs
        </Link>
        <h1 className="mt-1 text-xl font-semibold text-slate-100">Send results</h1>
        <p className="mt-2 text-sm text-muted">
          While a test runs, its results go to these too, every few seconds. They cover all
          generators together, and use the names JMeter does, for Grafana. Runs from before one was
          added are not sent.
        </p>
      </div>
      {refused ? (
        <Card>
          <Empty>Only an administrator can choose where results are sent.</Empty>
        </Card>
      ) : (
        <>
          <NewDestination />
          <Card title="Destinations">
            <Destinations />
          </Card>
        </>
      )}
    </main>
  );
}
