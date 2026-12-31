"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Form, Input, Select } from "@/components/form";
import { Card, Empty, Status } from "@/components/ui";
import { api } from "@/lib/api";
import { byGroups } from "@/lib/names";
import { ORG_ROLES, orgRole } from "@/lib/roles";
import type { ApiKey, Me, OrganizationSettings, OrgRole, Page as Paged, User, UserInvited } from "@/lib/types";

const MONTH = 30 * 24 * 3600 * 1000;

/** Somebody came with this address, and is another person by what the provider says. Only an
 * administrator can know: an account made anew there looks the same as somebody new. */
function Another({
  user,
  busy,
  onDecide,
}: {
  user: User;
  busy: boolean;
  onDecide: (what: "same-person" | "somebody-new") => void;
}) {
  if (!user.otherAt) return null;
  const on = new Date(user.otherAt).toLocaleDateString(undefined, { dateStyle: "medium" });
  const button =
    "rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent disabled:opacity-50";
  return (
    <div className="w-full space-y-2 rounded-sm border border-warn/40 bg-warn/10 p-3 text-sm text-slate-200">
      <p>
        On {on} somebody tried to sign in with this address, and your identity provider says it is
        another account than before. Who is it?
      </p>
      <div className="flex flex-wrap gap-3">
        <button
          className={button}
          disabled={busy}
          onClick={() => {
            if (
              window.confirm(
                `Whoever has ${user.email} at your provider now gets this account, with everything ${user.name} may do. Is it ${user.name}?`,
              )
            )
              onDecide("same-person");
          }}
        >
          Still {user.name}
        </button>
        <button
          className={button}
          disabled={busy}
          onClick={() => {
            if (
              window.confirm(
                `Deactivate the account of ${user.name}? Whoever has ${user.email} now gets a new one when they next sign in.`,
              )
            )
              onDecide("somebody-new");
          }}
        >
          Somebody new
        </button>
      </div>
    </div>
  );
}

/** Where somebody's role comes from, when nobody chose it here or a group gives more. */
function From({ user }: { user: User }) {
  const [now] = useState(() => Date.now());
  const seen = user.groupsSeenAt ? new Date(user.groupsSeenAt) : null;
  const on = seen?.toLocaleDateString(undefined, { dateStyle: "medium" });
  const what =
    user.groups.length > 0
      ? `${byGroups(orgRole(user.orgRole), user.groups)}. Confirmed ${on}`
      : seen !== null && now - seen.getTime() > MONTH
        ? `${orgRole(user.orgRole)}. What their groups gave has ended: last sign-in ${on}`
        : user.givenRole === null
          ? `${orgRole(user.orgRole)}, like everybody who signs in`
          : null;
  return what ? <p className="break-words text-xs text-muted">{what}</p> : null;
}

/** Deactivating ends somebody's sign-in and not the keys they made: a build pipeline may
 * depend on one. Whoever deactivates them decides, so it is said here. */
function KeysLeft({ user, keys }: { user: User; keys: ApiKey[] }) {
  const queries = useQueryClient();
  const revoke = useMutation({
    mutationFn: (id: string) => api.delete(`/api/v1/api-keys/${id}`),
    onSettled: () => queries.invalidateQueries({ queryKey: ["api-keys"] }),
  });
  if (user.status === "ACTIVE" || keys.length === 0) return null;
  return (
    <div className="w-full space-y-2 rounded-sm border border-warn/40 bg-warn/10 p-3 text-sm text-slate-200">
      <p>
        API keys that {user.name} made still work, and they may have a copy. Revoke each one that
        no pipeline needs, and replace the others.
      </p>
      <ul className="space-y-2">
        {keys.map((key) => (
          <li key={key.id} className="flex flex-wrap items-center justify-between gap-3">
            <span className="min-w-0 break-words">
              {key.name}
              {key.scopes.includes("admin.system") ? (
                <span className="text-warn"> · administers the organisation</span>
              ) : null}
            </span>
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
      {revoke.isError ? (
        <p role="alert" className="text-fail">
          {revoke.error.message}
        </p>
      ) : null}
    </div>
  );
}

function Given({
  user,
  isNew,
  onDismiss,
}: {
  user: UserInvited;
  isNew: boolean;
  onDismiss: () => void;
}) {
  return (
    <div className="mb-6 rounded-sm border border-accent/40 bg-accent/10 p-3">
      <p className="text-sm text-slate-200">
        {isNew
          ? `${user.name} has been added.`
          : `The old password of ${user.name} no longer works, and they are signed out.`}{" "}
        This password is shown once: pass it on
        now. They choose their own when they sign in with it.
      </p>
      <p className="mt-2 select-all font-mono text-sm text-accent">
        {user.temporaryPassword}
      </p>
      <button
        className="mt-2 text-xs text-muted hover:text-slate-300"
        onClick={onDismiss}
      >
        Dismiss
      </button>
    </div>
  );
}

/** For the ones to come. Each that is here is opened or closed on its own page. */
function NewProjects() {
  const queries = useQueryClient();
  const settings = useQuery({
    queryKey: ["organization-settings"],
    queryFn: () => api.get<OrganizationSettings>("/api/v1/organization-settings"),
  });
  const save = useMutation({
    mutationFn: (newProjects: string) =>
      api.put<OrganizationSettings>("/api/v1/organization-settings", { newProjects }),
    onSuccess: (now) => queries.setQueryData(["organization-settings"], now),
  });
  if (!settings.data) return null;
  return (
    <Card title="New projects">
      <Select
        label="Who can see a project when it is made"
        value={settings.data.newProjects}
        onChange={(value) => save.mutate(value)}
        options={[
          { value: "ORGANIZATION", label: "Everybody in the organisation, except guests" },
          { value: "MEMBERS", label: "Only whoever makes it, until they add others" },
        ]}
      />
      {save.isError ? <p className="mt-3 text-sm text-fail">{save.error.message}</p> : null}
    </Card>
  );
}

export default function UsersPage() {
  const queries = useQueryClient();
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [orgRole, setOrgRole] = useState<string>("VIEWER");
  // Here and nowhere else: a mutation would keep the password in the query client's cache.
  const [given, setGiven] = useState<{ user: UserInvited; isNew: boolean } | null>(null);
  const me = useQuery({ queryKey: ["me"], queryFn: () => api.get<Me>("/api/v1/auth/me") });

  const users = useQuery({
    queryKey: ["users"],
    queryFn: () => api.get<Paged<User>>("/api/v1/users"),
  });

  const keys = useQuery({
    queryKey: ["api-keys"],
    queryFn: () => api.get<Paged<ApiKey>>("/api/v1/api-keys"),
  });

  // The keys as well: each says whether whoever made it is still active.
  const refresh = () =>
    Promise.all([
      queries.invalidateQueries({ queryKey: ["users"] }),
      queries.invalidateQueries({ queryKey: ["api-keys"] }),
    ]);

  const invite = useMutation({
    gcTime: 0,
    mutationFn: () =>
      api.post<UserInvited>("/api/v1/users", { email, name, orgRole }),
    onSuccess: (user) => {
      setGiven({ user, isNew: true });
      setEmail("");
      setName("");
      refresh();
    },
  });

  // Deactivation and role changes are refused when they would leave the
  // organisation without an administrator, so the API's message is what gets
  // shown rather than a rule guessed at again here.
  const change = useMutation({
    mutationFn: ({ id, role }: { id: string; role: OrgRole | null }) =>
      api.patch<User>(`/api/v1/users/${id}`, { orgRole: role }),
    onSuccess: refresh,
  });

  const setActive = useMutation({
    mutationFn: ({ id, active }: { id: string; active: boolean }) =>
      api.post<User>(
        `/api/v1/users/${id}/${active ? "reactivate" : "deactivate"}`,
      ),
    onSuccess: refresh,
  });

  const replace = useMutation({
    gcTime: 0,
    mutationFn: (id: string) => api.post<UserInvited>(`/api/v1/users/${id}/new-password`),
    onSuccess: (user) => {
      setGiven({ user, isNew: false });
      // It is at the top, and the list can be long.
      window.scrollTo({ top: 0 });
    },
  });

  const decide = useMutation({
    mutationFn: ({ id, what }: { id: string; what: string }) =>
      api.post<User>(`/api/v1/users/${id}/${what}`),
    onSettled: refresh,
  });

  const problem = [
    invite.error,
    replace.error,
    change.error,
    setActive.error,
    decide.error,
  ].find(
    Boolean,
  ) as Error | undefined;

  return (
    <main className="space-y-6">
      <div>
        <Link className="text-sm text-accent hover:underline" href="/">
          ← Runs
        </Link>
        <h1 className="mt-1 text-xl font-semibold text-slate-100">People</h1>
      </div>

      <Card title="Organisation members">
        {given ? <Given {...given} onDismiss={() => setGiven(null)} /> : null}
        {problem ? (
          <p className="mb-6 rounded-sm border border-fail/40 bg-fail/10 p-3 text-sm text-fail">
            {problem.message}
          </p>
        ) : null}

        {users.data && users.data.items.length > 0 ? (
          <ul className="mb-6 divide-y divide-line">
            {users.data.items.map((user) => (
              <li
                key={user.id}
                className="flex flex-wrap items-center justify-between gap-3 py-3"
              >
                <div className="min-w-0">
                  <p className="truncate text-sm text-slate-200">{user.name}</p>
                  <p className="truncate font-mono text-xs text-muted">
                    {user.email}
                  </p>
                  <From user={user} />
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-3">
                  <Status value={user.status} />
                  <select
                    aria-label={`Role of ${user.name}`}
                    className="rounded-sm border border-line bg-ink px-2 py-1 text-xs text-slate-300"
                    value={user.givenRole ?? ""}
                    disabled={change.isPending}
                    onChange={(event) =>
                      change.mutate({
                        id: user.id,
                        role: (event.target.value || null) as OrgRole | null,
                      })
                    }
                  >
                    {/* The way back from a role that was chosen here. */}
                    <option value="">Not chosen</option>
                    {ORG_ROLES.map((role) => (
                      <option key={role.value} value={role.value}>
                        {role.short}
                      </option>
                    ))}
                  </select>
                  {/* Their own is changed by whoever knows it, on a page of its own. */}
                  {user.status === "ACTIVE" &&
                  user.signsInWith === "PASSWORD" &&
                  user.id !== me.data?.id ? (
                    <button
                      className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent disabled:opacity-50"
                      aria-label={`New password for ${user.name}`}
                      disabled={replace.isPending}
                      onClick={() => {
                        if (
                          window.confirm(
                            `Make a new password for ${user.name}? The one they have stops working, and they are signed out everywhere.`,
                          )
                        )
                          replace.mutate(user.id);
                      }}
                    >
                      New password
                    </button>
                  ) : null}
                  <button
                    className="rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-accent disabled:opacity-50"
                    disabled={setActive.isPending}
                    onClick={() =>
                      setActive.mutate({
                        id: user.id,
                        active: user.status !== "ACTIVE",
                      })
                    }
                  >
                    {user.status === "ACTIVE" ? "Deactivate" : "Reactivate"}
                  </button>
                </div>
                <KeysLeft
                  user={user}
                  keys={(keys.data?.items ?? []).filter(
                    ({ createdBy, expiresAt }) =>
                      createdBy?.id === user.id &&
                      (expiresAt === null || new Date(expiresAt) > new Date()),
                  )}
                />
                <Another
                  user={user}
                  busy={decide.isPending}
                  onDecide={(what) => decide.mutate({ id: user.id, what })}
                />
              </li>
            ))}
          </ul>
        ) : (
          <Empty>
            {users.isError ? "Only an administrator can see this." : "Loading…"}
          </Empty>
        )}

        <Form
          submit="Add person"
          onSubmit={() => invite.mutateAsync().then(() => undefined)}
        >
          <Input
            label="Email"
            value={email}
            onChange={setEmail}
            placeholder="name@example.com"
          />
          <Input
            label="Name"
            value={name}
            onChange={setName}
            placeholder="Sam Patel"
          />
          <Select
            label="Role"
            value={orgRole}
            onChange={setOrgRole}
            options={ORG_ROLES.map((role) => ({
              value: role.value,
              label: role.label,
            }))}
          />
        </Form>
      </Card>
      <NewProjects />
    </main>
  );
}
