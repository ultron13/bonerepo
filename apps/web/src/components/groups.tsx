"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Form, Input, Select } from "@/components/form";
import { Empty } from "@/components/ui";
import { api } from "@/lib/api";
import { people } from "@/lib/names";
import type { GroupRole, OwnGroups, Page } from "@/lib/types";

export interface Role {
  value: string;
  short: string;
  label: string;
}

const MONTH = 30 * 24 * 3600 * 1000;

export function useOwnGroups() {
  return useQuery({
    queryKey: ["own-groups"],
    queryFn: () => api.get<OwnGroups>("/api/v1/auth/me/groups"),
  });
}

export function useGroups(path: string) {
  return useQuery({
    queryKey: ["groups", path],
    queryFn: () => api.get<Page<GroupRole>>(path),
  });
}

/** How many are in it, and what to think when nobody is. */
function InIt({ group }: { group: GroupRole }) {
  // Asked once: a page that stays open for a month can be out of date.
  const [now] = useState(() => Date.now());
  if (group.people > 0)
    return <p className="text-xs text-muted">{people(group.people)} signed in from it</p>;
  if (now - new Date(group.createdAt).getTime() < MONTH)
    return (
      <p className="text-xs text-muted">
        Nobody signed in from it yet. It counts from each person&apos;s next sign-in.
      </p>
    );
  return (
    <p className="text-xs text-warn">
      Nobody signed in from it for 30 days. It may have another name at your provider now.
    </p>
  );
}

/** The groups in one's own last sign-in, which is how the provider writes them. */
function Own({ onPick }: { onPick: (group: string) => void }) {
  const own = useOwnGroups();
  if (!own.data) return null;
  if (own.data.leftOut)
    return (
      <p className="text-xs text-warn">
        Your provider left your groups out, because there are too many. Tell it which to send.
      </p>
    );
  if (own.data.groups === null)
    return (
      <p className="text-xs text-muted">
        Sign in through your provider, and for an hour your own groups are here to copy from.
      </p>
    );
  if (own.data.groups.length === 0)
    return (
      <p className="text-xs text-warn">
        Your last sign-in named no groups. Check that your provider sends them.
      </p>
    );
  return (
    <div>
      <p className="text-xs text-muted">From your own last sign-in, shown only to you:</p>
      <ul className="mt-1 flex max-h-40 flex-wrap gap-2 overflow-y-auto">
        {own.data.groups.map((group) => (
          <li key={group} className="max-w-full">
            <button
              type="button"
              className="max-w-full rounded-sm border border-line px-2 py-1 text-left font-mono text-xs break-all text-slate-300 hover:border-accent"
              onClick={() => onPick(group)}
            >
              {group}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Which groups have a role here, in a project or in the organisation. */
export function Groups({
  path,
  roles,
  where,
  onChanged,
}: {
  path: string;
  roles: Role[];
  where: string;
  onChanged: () => Promise<unknown>;
}) {
  const queries = useQueryClient();
  const [group, setGroup] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState("VIEWER");
  const groups = useGroups(path);
  const refresh = () =>
    Promise.all([queries.invalidateQueries({ queryKey: ["groups", path] }), onChanged()]);
  const change = useMutation({
    mutationFn: ({ id, to }: { id: string; to: string | null }) =>
      to === null ? api.delete(`${path}/${id}`) : api.patch(`${path}/${id}`, { role: to }),
    onSettled: refresh,
  });

  return (
    <>
      {change.isError ? (
        <p role="alert" className="mb-4 text-sm text-fail">
          {change.error.message}
        </p>
      ) : null}
      {groups.isError ? (
        <p className="py-6 text-center text-sm text-fail">{groups.error.message}</p>
      ) : !groups.data ? (
        <Empty>Loading…</Empty>
      ) : groups.data.items.length === 0 ? (
        <Empty>No group has a role {where}.</Empty>
      ) : (
        <ul className="mb-6 divide-y divide-line">
          {groups.data.items.map((item) => {
            const called = item.name ?? item.group;
            return (
              <li key={item.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div className="min-w-0">
                  <p className="break-words text-sm text-slate-200">{called}</p>
                  {item.name ? (
                    <p className="break-all font-mono text-xs text-muted">{item.group}</p>
                  ) : null}
                  <InIt group={item} />
                </div>
                <div className="flex shrink-0 items-center gap-3">
                  <select
                    aria-label={`Role of the group ${called}`}
                    className="rounded-sm border border-line bg-ink px-2 py-1 text-xs text-slate-300"
                    value={item.role}
                    disabled={change.isPending}
                    onChange={(event) => change.mutate({ id: item.id, to: event.target.value })}
                  >
                    {roles.map((it) => (
                      <option key={it.value} value={it.value}>
                        {it.short}
                      </option>
                    ))}
                  </select>
                  <button
                    className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent disabled:opacity-50"
                    aria-label={`Remove the group ${called}`}
                    disabled={change.isPending}
                    onClick={async () => {
                      // The list can be a moment old, and this is what somebody decides by.
                      const { data, isError } = await groups.refetch();
                      if (isError) return;
                      const count = data?.items.find((it) => it.id === item.id)?.people ?? 0;
                      const whom = count > 0 ? ` ${people(count)} may lose it.` : "";
                      if (window.confirm(`Take the role ${where} from ${called}?${whom}`))
                        change.mutate({ id: item.id, to: null });
                    }}
                  >
                    Remove
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <Form
        submit="Add group"
        onSubmit={async () => {
          await api.post(path, { group, role, name: name.trim() || null });
          setGroup("");
          setName("");
          await refresh();
        }}
      >
        <Input
          label="Group"
          value={group}
          onChange={setGroup}
          hint="Exactly as your provider sends it. Microsoft Entra ID sends an id, and not the name."
        />
        <Own onPick={setGroup} />
        <Input
          label="Name to show"
          value={name}
          onChange={setName}
          hint="Optional, for a group that is an id."
        />
        <Select
          label={`Role of the group ${where}`}
          value={role}
          onChange={setRole}
          options={roles}
        />
      </Form>
    </>
  );
}
