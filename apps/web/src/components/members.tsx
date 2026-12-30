"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Form, Input, Select } from "@/components/form";
import { Groups, useGroups, useOwnGroups } from "@/components/groups";
import { Card, Empty } from "@/components/ui";
import { api } from "@/lib/api";
import { byGroups, people, some } from "@/lib/names";
import type { AccessChange, GroupRole, Member, Page, Project, ProjectRole } from "@/lib/types";

const ROLES: { value: ProjectRole; short: string; label: string }[] = [
  {
    value: "VIEWER",
    short: "Viewer",
    label: "Viewer — reads tests and results",
  },
  {
    value: "TESTER",
    short: "Tester",
    label: "Tester — also starts and stops runs",
  },
  {
    value: "PERFORMANCE_ENGINEER",
    short: "Engineer",
    label: "Engineer — also changes tests, limits and repositories",
  },
  {
    value: "PROJECT_ADMIN",
    short: "Project administrator",
    label: "Project administrator — also decides who is in it",
  },
];

const short = (role: string) => ROLES.find((item) => item.value === role)?.short ?? role;

const GOES_ON: Record<AccessChange["goesOn"][number]["kind"], string> = {
  API_KEY: "API keys for every project",
  WEBHOOK: "Webhooks",
  NOTIFICATION: "Messages",
  DESTINATION: "Results sent elsewhere",
  GITHUB: "Results in GitHub, for whoever reads the repository",
};

function People({ projectId }: { projectId: string }) {
  const queries = useQueryClient();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<string>("VIEWER");
  const path = `/api/v1/projects/${projectId}/members`;
  const members = useQuery({
    queryKey: ["members", projectId],
    queryFn: () => api.get<Page<Member>>(path),
  });
  // Whoever removes or lowers themselves may lose the page they are on.
  const refresh = () =>
    Promise.all(
      [["members", projectId], ["access", projectId], ["project", projectId], ["projects"]].map(
        (queryKey) => queries.invalidateQueries({ queryKey }),
      ),
    );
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
      {members.isError ? (
        <p className="py-6 text-center text-sm text-fail">{members.error.message}</p>
      ) : !members.data ? (
        <Empty>Loading…</Empty>
      ) : members.data.items.length === 0 ? (
        <Empty>No members yet.</Empty>
      ) : (
        <ul className="mb-6 divide-y divide-line">
          {members.data.items.map((member) => (
            <li
              key={member.userId}
              className="flex flex-wrap items-center justify-between gap-3 py-3"
            >
              <div className="min-w-0">
                <p className="break-words text-sm text-slate-200">
                  {member.name}
                  {member.status === "ACTIVE" ? null : (
                    <span className="ml-2 text-xs text-warn">deactivated</span>
                  )}
                </p>
                <p className="break-all font-mono text-xs text-muted">{member.email}</p>
                {member.groups.length > 0 ? (
                  <p className="break-words text-xs text-muted">
                    {byGroups(short(member.role), member.groups)}
                  </p>
                ) : null}
              </div>
              {/* What a group gives is changed at the group, and not here. */}
              {member.givenRole === null ? null : (
                <div className="flex shrink-0 items-center gap-3">
                  <select
                    aria-label={`Role of ${member.name}`}
                    className="rounded-sm border border-line bg-ink px-2 py-1 text-xs text-slate-300"
                    value={member.givenRole}
                    disabled={change.isPending}
                    onChange={(event) =>
                      change.mutate({
                        id: member.userId,
                        to: event.target.value,
                      })
                    }
                  >
                    {ROLES.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.short}
                      </option>
                    ))}
                  </select>
                  <button
                    className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent disabled:opacity-50"
                    aria-label={`Remove ${member.name}`}
                    disabled={change.isPending}
                    onClick={() => {
                      if (window.confirm(`Remove ${member.name} from this project?`))
                        change.mutate({ id: member.userId, to: null });
                    }}
                  >
                    Remove
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      <Form
        submit="Add member"
        onSubmit={async () => {
          await api.post(path, { email: email.trim(), role });
          setEmail("");
          await refresh();
        }}
      >
        <Input
          label="Email"
          value={email}
          onChange={setEmail}
          placeholder="name@example.com"
          hint="Of somebody who is in the organisation already."
        />
        <Select label="Role in this project" value={role} onChange={setRole} options={ROLES} />
      </Form>
    </>
  );
}

/** What closing does, before it is done. */
function Closing({ said, groups }: { said: AccessChange; groups: GroupRole[] }) {
  const kinds = [...new Set(said.goesOn.map((item) => item.kind))];
  return (
    <div className="mb-4 space-y-3 rounded-sm border border-warn/40 bg-warn/10 p-3 text-sm text-slate-200">
      <p>
        {said.loses === 0
          ? "Nobody loses sight of this project: whoever sees it is a member or an administrator."
          : `${said.loses === 1 ? "1 person loses" : `${said.loses} people lose`} sight of this project` +
            (said.losesNames.length > 0 ? `: ${some(said.losesNames, said.loses)}.` : ".")}
      </p>
      {groups.length > 0 ? (
        <p className="break-words">
          Whoever is in one of these groups still sees it, and so does anybody who joins one:{" "}
          {groups.map((it) => `${it.name ?? it.group} (${people(it.people)})`).join(", ")}.
        </p>
      ) : null}
      {said.schedulesStop.length > 0 ? (
        <p>
          These schedules stop, because whoever they belong to can no longer run the test:{" "}
          {some(said.schedulesStop)}.
        </p>
      ) : null}
      {kinds.length > 0 ? (
        <div>
          <p>These still reach or receive its results:</p>
          <ul className="mt-1 list-disc space-y-1 pl-5">
            {kinds.map((kind) => {
              const those = said.goesOn.filter((item) => item.kind === kind);
              const names = those.flatMap((item) => (item.name ? [item.name] : []));
              return (
                <li key={kind} className="break-words">
                  {GOES_ON[kind]}: {names.length > 0 ? some(names) : those.length}
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
      {said.sharedSecrets.length > 0 ? (
        <p className="break-words">
          Its plans use secrets that every project can use: {said.sharedSecrets.join(", ")}. An
          administrator can store them again for this project alone.
        </p>
      ) : null}
    </div>
  );
}

function Access({ projectId }: { projectId: string }) {
  const queries = useQueryClient();
  const [asked, setAsked] = useState(false);
  const path = `/api/v1/projects/${projectId}/access`;
  const groups = useGroups(`/api/v1/projects/${projectId}/groups`);
  const access = useQuery({
    queryKey: ["access", projectId],
    queryFn: () => api.get<AccessChange>(path),
  });
  const change = useMutation({
    mutationFn: (to: Project["access"]) => api.put<AccessChange>(path, { access: to }),
    onSuccess: async (now) => {
      setAsked(false);
      queries.setQueryData(["access", projectId], now);
      await Promise.all(
        [["project", projectId], ["projects"]].map((queryKey) =>
          queries.invalidateQueries({ queryKey }),
        ),
      );
    },
  });
  if (access.isError) return <p className="mb-6 text-sm text-fail">{access.error.message}</p>;
  if (!access.data) return <Empty>Loading…</Empty>;
  const closed = access.data.access === "MEMBERS";
  const button =
    "rounded-sm border border-line px-3 py-2 text-sm text-slate-300 hover:border-accent disabled:opacity-50";
  return (
    <div className="mb-6 border-b border-line pb-6">
      <p role="status" className="mb-3 text-sm text-slate-200">
        {closed
          ? "Closed: only its members" +
            (groups.data?.items.length ? ", the groups below" : "") +
            " and the organisation's administrators see it."
          : "Open: everybody in the organisation sees it, except guests who are not members."}
      </p>
      {asked && !closed ? <Closing said={access.data} groups={groups.data?.items ?? []} /> : null}
      <div className="flex flex-wrap gap-3">
        {closed ? (
          <button
            className={button}
            disabled={change.isPending}
            onClick={() => {
              if (window.confirm("Open this project? Everybody in the organisation will see it."))
                change.mutate("ORGANIZATION");
            }}
          >
            Open to the organisation
          </button>
        ) : asked ? (
          <>
            <button
              className={button}
              disabled={change.isPending}
              onClick={() => change.mutate("MEMBERS")}
            >
              {change.isPending ? "Closing…" : "Close it now"}
            </button>
            <button className={button} onClick={() => setAsked(false)}>
              Leave it open
            </button>
          </>
        ) : (
          <button
            className={button}
            onClick={() => {
              void access.refetch();
              void groups.refetch();
              setAsked(true);
            }}
          >
            Close to everybody but members
          </button>
        )}
      </div>
      {change.isError ? (
        <p role="alert" className="mt-3 text-sm text-fail">
          {change.error.message}
        </p>
      ) : null}
    </div>
  );
}

/** Not there for an organisation without single sign-on, whose people are in no groups. */
function FromGroups({ projectId }: { projectId: string }) {
  const queries = useQueryClient();
  const path = `/api/v1/projects/${projectId}/groups`;
  const groups = useGroups(path);
  const own = useOwnGroups();
  if (!own.data?.singleSignOn && !groups.data?.items.length) return null;
  return (
    <div className="mt-6 border-t border-line pt-6">
      <h3 className="mb-1 text-sm font-semibold text-slate-300">Groups from single sign-on</h3>
      <p className="mb-3 text-xs text-muted">
        Whoever is in a group has its role here. Of several roles the highest counts.
      </p>
      <Groups
        path={path}
        roles={ROLES}
        where="in this project"
        onChanged={() =>
          Promise.all(
            [
              ["members", projectId],
              ["access", projectId],
              ["project", projectId],
            ].map((queryKey) => queries.invalidateQueries({ queryKey })),
          )
        }
      />
    </div>
  );
}

export function Members({ projectId }: { projectId: string }) {
  return (
    <Card title="Who can see it">
      <Access projectId={projectId} />
      <People projectId={projectId} />
      <FromGroups projectId={projectId} />
    </Card>
  );
}
