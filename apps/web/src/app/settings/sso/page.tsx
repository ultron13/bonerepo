"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Form, Input, Select } from "@/components/form";
import { Groups, useGroups } from "@/components/groups";
import { Card, Empty } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { people, some } from "@/lib/names";
import { ORG_ROLES } from "@/lib/roles";
import type { OrganizationSettings, TurningOff } from "@/lib/types";

interface Provider {
  id: string;
  issuer: string;
  clientId: string;
  groupsClaim: string;
  adminGroup: string | null;
  allowedDomains: string[];
  enabled: boolean;
  startUrl: string;
}

const GROUPS = "/api/v1/organization-groups";

/** Begins with what is set. A field that is left empty would otherwise take the
 * administrators' group away without anybody meaning it. */
function Settings({
  current,
  onElsewhere,
}: {
  current: Provider | null;
  onElsewhere: (elsewhere: boolean) => void;
}) {
  const queries = useQueryClient();
  const [issuer, setIssuer] = useState(current?.issuer ?? "");
  const [clientId, setClientId] = useState(current?.clientId ?? "");
  const [clientSecret, setClientSecret] = useState("");
  const [groupsClaim, setGroupsClaim] = useState(current?.groupsClaim ?? "groups");
  const [adminGroup, setAdminGroup] = useState(current?.adminGroup ?? "");
  const [domains, setDomains] = useState(current?.allowedDomains.join(", ") ?? "");

  return (
    <>
      <Form
        submit={current ? "Replace configuration" : "Turn on single sign-on"}
        onSubmit={async () => {
          onElsewhere(false);
          const elsewhere = current !== null && issuer.replace(/\/+$/, "") !== current.issuer;
          const now = await api.put<Provider>("/api/v1/identity-provider", {
            issuer,
            clientId,
            clientSecret,
            groupsClaim,
            adminGroup: adminGroup || null,
            allowedDomains: domains
              .split(",")
              .map((entry) => entry.trim())
              .filter(Boolean),
          });
          setClientSecret("");
          onElsewhere(elsewhere);
          queries.setQueryData(["identity-provider"], now);
          await Promise.all(
            [["groups"], ["own-groups"]].map((queryKey) => queries.invalidateQueries({ queryKey })),
          );
        }}
      >
        <Input
          label="Issuer"
          value={issuer}
          onChange={setIssuer}
          placeholder="https://login.example.com"
          hint="Just the issuer. Everything below it is read from the provider's own discovery document, and checked before this is saved."
        />
        <Input label="Client ID" value={clientId} onChange={setClientId} />
        {current !== null && clientId.trim() !== current.clientId ? (
          <p
            role="status"
            className="rounded-sm border border-warn/40 bg-warn/10 p-3 text-sm text-slate-200"
          >
            With another client ID, everybody is known by their email address once more, until they
            next sign in. If an address was given to somebody new, that person comes into the old
            account. Deactivate whoever has left under People before you save this.
          </p>
        ) : null}
        <Input
          label="Client secret"
          value={clientSecret}
          onChange={setClientSecret}
          type="password"
          hint={
            current
              ? "Stored encrypted, and never shown again. Enter it once more to change anything here."
              : "Stored encrypted, and never shown again."
          }
        />
        <Input
          label="Allowed email domains"
          value={domains}
          onChange={setDomains}
          placeholder="example.com, example.co.uk"
          hint="Required. An address outside these gets no account, however valid its token."
        />
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Groups claim" value={groupsClaim} onChange={setGroupsClaim} />
          <Input
            label="Administrator group"
            value={adminGroup}
            onChange={setAdminGroup}
            placeholder="plimsoll-admins"
            hint="Whoever is in it administers. When one is set, nobody else who signs in this way does."
          />
        </div>
      </Form>
    </>
  );
}

/** What turning it off does, before it is done. */
function TurnOff() {
  const queries = useQueryClient();
  const [asked, setAsked] = useState(false);
  const path = "/api/v1/identity-provider";
  const said = useQuery({
    queryKey: ["turning-off"],
    queryFn: () => api.get<TurningOff>(`${path}/turning-off`),
    enabled: asked,
    // It is read to decide by. What was true a minute ago is not enough.
    staleTime: 0,
    gcTime: 0,
  });
  const remove = useMutation({
    mutationFn: () => api.delete(path),
    onSuccess: () =>
      Promise.all(
        [["identity-provider"], ["own-groups"]].map((queryKey) =>
          queries.invalidateQueries({ queryKey }),
        ),
      ),
  });
  const button =
    "rounded-sm border border-line px-2 py-1 text-xs text-slate-300 hover:border-fail disabled:opacity-50";
  if (!asked)
    return (
      <button className={button} onClick={() => setAsked(true)}>
        Turn off
      </button>
    );
  return (
    <div className="space-y-3 rounded-sm border border-warn/40 bg-warn/10 p-3 text-sm text-slate-200">
      {said.isError ? (
        <p className="text-fail">{said.error.message}</p>
      ) : !said.data ? (
        <p>Looking at whom this concerns…</p>
      ) : (
        <>
          {said.data.administratorLeft ? null : (
            <p className="font-semibold text-fail">
              No administrator has a password. Nobody could administer this organisation, or turn
              single sign-on on again. Add an administrator under People first.
            </p>
          )}
          <p>
            {said.data.shutOut === 0
              ? "Everybody has a password, and can go on signing in."
              : `${people(said.data.shutOut)} can no longer sign in, because they have no password here: ${some(said.data.shutOutNames, said.data.shutOut)}.`}
          </p>
          {said.data.rolesEnd > 0 ? (
            <p>
              What a group gave ends 30 days after each person&apos;s last sign-in. That concerns{" "}
              {some(said.data.rolesEndNames, said.data.rolesEnd)}.
            </p>
          ) : null}
        </>
      )}
      {remove.isError ? <p className="text-fail">{remove.error.message}</p> : null}
      <div className="flex flex-wrap gap-3">
        <button
          className={button}
          disabled={!said.data || remove.isPending}
          onClick={() => remove.mutate()}
        >
          Turn it off now
        </button>
        <button className={button} onClick={() => setAsked(false)}>
          Leave it on
        </button>
      </div>
    </div>
  );
}

function hours(count: number): string {
  if (count % 24 !== 0 || count < 48) return count === 1 ? "1 hour" : `${count} hours`;
  return `${count / 24} days`;
}

function SignIns() {
  const queries = useQueryClient();
  const settings = useQuery({
    queryKey: ["organization-settings"],
    queryFn: () => api.get<OrganizationSettings>("/api/v1/organization-settings"),
  });
  const save = useMutation({
    mutationFn: (change: { signInRole?: string; signInHours?: number }) =>
      api.put<OrganizationSettings>("/api/v1/organization-settings", {
        newProjects: settings.data?.newProjects,
        ...change,
      }),
    onSuccess: (now) => {
      queries.setQueryData(["organization-settings"], now);
      return queries.invalidateQueries({ queryKey: ["users"] });
    },
  });
  if (settings.isError) return <p className="text-sm text-fail">{settings.error.message}</p>;
  if (!settings.data) return null;
  return (
    <div className="mb-6 space-y-4 border-b border-line pb-6">
      <Select
        label="Without a role from a group or a person, somebody who signs in is a"
        value={settings.data.signInRole}
        onChange={(value) => save.mutate({ signInRole: value })}
        options={[
          { value: "VIEWER", label: "Viewer — reads every open project" },
          { value: "GUEST", label: "Guest — sees only the projects they are let into" },
        ]}
      />
      <div>
        <Select
          label="Ask the provider again who somebody is after"
          value={String(settings.data.signInHours)}
          onChange={(value) => save.mutate({ signInHours: Number(value) })}
          options={[...new Set([1, 4, 8, 12, 24, 168, 336, settings.data.signInHours])]
            .sort((one, other) => one - other)
            .map((count) => ({ value: String(count), label: hours(count) }))}
        />
        <p className="mt-1 text-xs text-muted">
          Whoever left a group keeps its role for this long at most. It counts for whoever is signed
          in now as well. Somebody with a password who never came through the provider is not
          asked.
        </p>
      </div>
      {save.isError ? <p className="text-sm text-fail">{save.error.message}</p> : null}
    </div>
  );
}

export default function SsoPage() {
  const queries = useQueryClient();
  const groups = useGroups(GROUPS);
  const [elsewhere, setElsewhere] = useState(false);
  const provider = useQuery({
    queryKey: ["identity-provider"],
    // A 404 is the answer "none is configured", not a failure. Letting it
    // throw would leave the last successful value in place -- so turning
    // single sign-on off would still show it as on until the page reloaded.
    queryFn: () =>
      api
        .get<Provider>("/api/v1/identity-provider")
        .catch((cause) =>
          cause instanceof ApiError && cause.status === 404 ? null : Promise.reject(cause),
        ),
    retry: false,
  });
  const current = provider.data;

  return (
    <main className="space-y-6">
      <div>
        <Link className="text-sm text-accent hover:underline" href="/">
          ← Runs
        </Link>
        <h1 className="mt-1 text-xl font-semibold text-slate-100">Single sign-on</h1>
      </div>

      <Card title="Identity provider">
        {provider.isError ? (
          <p className="mb-6 text-sm text-fail">{provider.error.message}</p>
        ) : current === undefined ? (
          <Empty>Loading…</Empty>
        ) : (
          <>
            {current ? (
              <div className="mb-6 space-y-2 rounded-sm border border-line p-3 text-sm">
                <p className="break-all text-slate-200">{current.issuer}</p>
                <p className="break-all font-mono text-xs text-muted">client {current.clientId}</p>
                <p className="break-words text-xs text-muted">
                  Accounts are created for {current.allowedDomains.join(", ")}
                </p>
                <div>
                  <p className="text-xs text-muted">Share this link with your organisation:</p>
                  <p className="select-all break-all font-mono text-xs text-accent">
                    {current.startUrl}
                  </p>
                </div>
                <TurnOff />
              </div>
            ) : (
              <Empty>No provider is configured. Passwords only.</Empty>
            )}
            {/* Made anew when it is turned on or off, or when the group is changed below: it
             * would put the old one back. Not while somebody types. */}
            <Settings
              key={`${current?.id} ${current?.adminGroup}`}
              current={current}
              onElsewhere={setElsewhere}
            />
            {elsewhere ? (
              <p
                role="status"
                className="mt-4 rounded-sm border border-warn/40 bg-warn/10 p-3 text-sm text-slate-200"
              >
                This is another provider. A group of the same name there has the role that it has
                below and in each project, from the next sign-in of whoever is in it. Look through
                them.
              </p>
            ) : null}
          </>
        )}
      </Card>

      {current || groups.data?.items.length ? (
        <Card title="Roles in the organisation">
          <SignIns />
          <h3 className="mb-1 text-sm font-semibold text-slate-300">Groups</h3>
          <p className="mb-3 text-xs text-muted">
            Whoever is in a group has its role in every open project. For one project, give it a
            role on that project&apos;s page.
          </p>
          <Groups
            path={GROUPS}
            roles={ORG_ROLES}
            where="in the organisation"
            onChanged={() =>
              Promise.all(
                [["users"], ["identity-provider"]].map((queryKey) =>
                  queries.invalidateQueries({ queryKey }),
                ),
              )
            }
          />
        </Card>
      ) : null}
    </main>
  );
}
