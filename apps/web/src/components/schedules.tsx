"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Form, Input, Select } from "@/components/form";
import { Card, Empty } from "@/components/ui";
import { api } from "@/lib/api";
import type { Schedule } from "@/lib/types";

const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const HOW_OFTEN = [
  { value: "DAILY", label: "Every day" },
  { value: "WEEKDAYS", label: "Monday to Friday" },
  { value: "WEEKLY", label: "Every week" },
  { value: "ONCE", label: "Once" },
  { value: "CRON", label: "Cron expression" },
];

/** What the server is asked for, in words. A cron nobody here wrote stays as it is. */
export function inWords(schedule: Pick<Schedule, "cron" | "at" | "timezone">): string {
  if (schedule.cron === null) return "Once";
  const match = /^(\d{1,2}) (\d{1,2}) \* \* (\*|1-5|[0-6])$/.exec(schedule.cron);
  if (!match) return `${schedule.cron}, ${schedule.timezone}`;
  const [, minute = "", hour = "", days = ""] = match;
  const when = days === "*" ? "Every day" : days === "1-5" ? "Monday to Friday" : DAYS[Number(days)];
  return `${when} at ${hour.padStart(2, "0")}:${minute.padStart(2, "0")}, ${schedule.timezone}`;
}

function moment(value: string): string {
  return new Date(value).toLocaleString(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function Schedules({ testId, mayEdit }: { testId: string; mayEdit: boolean }) {
  const queries = useQueryClient();
  const path = `/api/v1/tests/${testId}/schedules`;
  const schedules = useQuery({
    queryKey: ["schedules", testId],
    queryFn: () => api.get<{ items: Schedule[] }>(path),
  });
  const refresh = () => queries.invalidateQueries({ queryKey: ["schedules", testId] });
  const change = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean | null }) =>
      enabled === null
        ? api.delete(`/api/v1/schedules/${id}`)
        : api.patch(`/api/v1/schedules/${id}`, { enabled }),
    onSettled: refresh,
  });

  const [often, setOften] = useState("DAILY");
  const [time, setTime] = useState("02:00");
  const [day, setDay] = useState("1");
  const [once, setOnce] = useState("");
  const [cron, setCron] = useState("0 2 * * *");
  const [timezone, setTimezone] = useState(
    () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
  );

  const create = async () => {
    if (often === "ONCE") {
      // The browser reads it in its own time zone, which is the one it was typed in.
      const at = new Date(once);
      if (Number.isNaN(at.getTime())) throw new Error("Choose a date and a time.");
      await api.post(path, { at: at.toISOString() });
    } else {
      const [hour, minute] = time.split(":").map(Number);
      const days = { DAILY: "*", WEEKDAYS: "1-5", WEEKLY: day }[often];
      await api.post(path, {
        cron: often === "CRON" ? cron.trim() : `${minute} ${hour} * * ${days}`,
        timezone: timezone.trim(),
      });
    }
    await refresh();
  };

  return (
    <Card title="Schedule">
      {schedules.isError ? (
        <Empty>Could not read the schedules.</Empty>
      ) : schedules.data && schedules.data.items.length > 0 ? (
        <ul className="mb-6 divide-y divide-line">
          {schedules.data.items.map((item) => (
            <li key={item.id} className="space-y-1 py-3 text-sm">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="text-slate-200">{inWords(item)}</span>
                {mayEdit ? (
                  <span className="flex gap-2">
                    {item.enabled && item.upcoming.length === 0 ? null : (
                      <button
                        className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent"
                        disabled={change.isPending}
                        onClick={() => change.mutate({ id: item.id, enabled: !item.enabled })}
                      >
                        {item.enabled ? "Pause" : "Resume"}
                      </button>
                    )}
                    <button
                      className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent"
                      disabled={change.isPending}
                      onClick={() => change.mutate({ id: item.id, enabled: null })}
                    >
                      Delete
                    </button>
                  </span>
                ) : null}
              </div>
              <p className="text-xs text-muted">
                {!item.enabled
                  ? "Off."
                  : item.upcoming.length > 0
                    ? `Next, in your time: ${item.upcoming.map(moment).join(" · ")}`
                    : "Done."}{" "}
                Runs as {item.runsAs}.{" "}
                {item.lastRunId ? (
                  <Link className="text-accent hover:underline" href={`/runs/${item.lastRunId}`}>
                    Last run
                  </Link>
                ) : null}
              </p>
              {item.lastError ? (
                <p className="text-xs text-fail">
                  Did not start{item.lastErrorAt ? ` (${moment(item.lastErrorAt)})` : ""}:{" "}
                  {item.lastError}
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <Empty>{schedules.data ? "It runs only when somebody starts it." : "Loading…"}</Empty>
      )}
      {change.isError ? (
        <p className="mb-4 text-sm text-fail">{(change.error as Error).message}</p>
      ) : null}
      {mayEdit ? (
        <Form submit="Add schedule" onSubmit={create}>
          <div className="grid gap-3 sm:grid-cols-2">
            <Select label="How often" value={often} onChange={setOften} options={HOW_OFTEN} />
            {often === "ONCE" ? (
              <Input
                label="When, in your time"
                value={once}
                onChange={setOnce}
                type="datetime-local"
              />
            ) : often === "CRON" ? (
              <Input
                label="Minute, hour, day, month, weekday"
                value={cron}
                onChange={setCron}
                hint="At least five minutes apart."
              />
            ) : (
              <Input label="Time" value={time} onChange={setTime} type="time" />
            )}
            {often === "WEEKLY" ? (
              <Select
                label="Day"
                value={day}
                onChange={setDay}
                options={DAYS.map((label, index) => ({ value: String(index), label }))}
              />
            ) : null}
            {often === "ONCE" ? null : (
              <Input
                label="Time zone"
                value={timezone}
                onChange={setTimezone}
                hint="Follows summer time there."
              />
            )}
          </div>
        </Form>
      ) : null}
    </Card>
  );
}
