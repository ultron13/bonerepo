"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { NewPassword } from "@/components/new-password";
import { Card, Empty, Status } from "@/components/ui";
import { api, ApiError, readToken, signIn, signOnUrl, signOut } from "@/lib/api";
import { takePlace } from "@/lib/place";
import { useProjects } from "@/lib/projects";
import { TERMINAL, type Me, type Page, type Run } from "@/lib/types";

function SignIn({ onDone }: { onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [slug, setSlug] = useState("");
  const [sso, setSso] = useState(false);
  const [given, setGiven] = useState(false);
  // The organisation whose provider lets this person in, and not a password.
  const [there, setThere] = useState<string | null>(null);
  // Those that this address and password open, when they are more than one.
  const [among, setAmong] = useState<{ slug: string; name: string }[]>([]);
  const [organisation, setOrganisation] = useState<string>();

  const enter = async (chosen?: string) => {
    setOrganisation(chosen);
    setBusy(true);
    setError(null);
    setThere(null);
    try {
      await signIn(email, password, undefined, chosen);
      onDone();
    } catch (cause) {
      setAmong([]);
      const details = cause instanceof ApiError ? cause.details : undefined;
      if (cause instanceof ApiError && cause.code === "PASSWORD_CHANGE_REQUIRED")
        return setGiven(true);
      if (Array.isArray(details?.organizations)) return setAmong(details.organizations);
      setThere(typeof details?.signInWith === "string" ? details.signInWith : null);
      setError(cause instanceof Error ? cause.message : "Sign-in failed.");
    } finally {
      setBusy(false);
    }
  };

  if (among.length > 0 && !given) {
    return (
      <div className="mx-auto mt-24 max-w-sm space-y-4">
        <h1 className="text-xl font-semibold text-slate-100">Which organisation?</h1>
        <p className="text-sm text-muted">You have an account with this password in each of them.</p>
        <ul className="space-y-2">
          {among.map(({ slug: one, name }) => (
            <li key={one}>
              <button
                className="w-full break-words rounded-sm border border-line px-3 py-2 text-left text-sm text-slate-200 hover:border-accent disabled:opacity-50"
                disabled={busy}
                onClick={() => enter(one)}
              >
                {name} <span className="font-mono text-xs text-muted">{one}</span>
              </button>
            </li>
          ))}
        </ul>
        <button
          type="button"
          className="block w-full text-xs text-muted hover:text-slate-300"
          onClick={() => setAmong([])}
        >
          Back
        </button>
      </div>
    );
  }

  if (given) {
    return (
      <div className="mx-auto mt-24 max-w-sm space-y-4">
        <h1 className="text-xl font-semibold text-slate-100">Choose your password</h1>
        <p className="text-sm text-muted">
          The one you were given is good for this once: whoever passed it on has seen it.
        </p>
        <NewPassword
          submit="Save and sign in"
          onChosen={async (chosen) => {
            await signIn(email, password, chosen, organisation);
            onDone();
          }}
        />
        <button
          type="button"
          className="block w-full text-xs text-muted hover:text-slate-300"
          onClick={() => setGiven(false)}
        >
          Back
        </button>
      </div>
    );
  }

  if (sso) {
    return (
      <form
        className="mx-auto mt-24 max-w-sm space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          // A full navigation, not fetch: the provider answers with a redirect
          // to its own sign-in page, which is a place the browser has to go
          // rather than a response to read.
          window.location.href = signOnUrl(slug);
        }}
      >
        <h1 className="text-xl font-semibold text-slate-100">Plimsoll</h1>
        <label className="block text-sm text-muted">
          Organisation
          <input
            className="mt-1 w-full rounded-sm border border-line bg-ink px-3 py-2 font-mono text-sm text-slate-200"
            value={slug}
            onChange={(event) => setSlug(event.target.value)}
            placeholder="acme"
            autoComplete="organization"
          />
        </label>
        <button className="w-full rounded-sm bg-accent px-3 py-2 text-sm font-medium text-ink">
          Continue to your provider
        </button>
        <button
          type="button"
          className="block w-full text-xs text-muted hover:text-slate-300"
          onClick={() => setSso(false)}
        >
          Use a password instead
        </button>
      </form>
    );
  }

  return (
    <form
      className="mx-auto mt-24 max-w-sm space-y-4"
      onSubmit={async (event) => {
        event.preventDefault();
        await enter();
      }}
    >
      <h1 className="text-xl font-semibold text-slate-100">Plimsoll</h1>
      <label className="block text-sm text-muted">
        Email
        <input
          className="mt-1 w-full rounded-sm border border-line bg-ink px-3 py-2 font-mono text-sm text-slate-200"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          autoComplete="username"
        />
      </label>
      <label className="block text-sm text-muted">
        Password
        <input
          className="mt-1 w-full rounded-sm border border-line bg-ink px-3 py-2 font-mono text-sm text-slate-200"
          type="password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          autoComplete="current-password"
        />
      </label>
      {error ? <p className="text-sm text-fail">{error}</p> : null}
      {there ? (
        <a className="block text-sm text-accent hover:underline" href={signOnUrl(there)}>
          Continue to your provider
        </a>
      ) : null}
      <button
        className="w-full rounded-sm bg-accent px-3 py-2 text-sm font-medium text-ink disabled:opacity-50"
        disabled={busy}
      >
        {busy ? "Signing in…" : "Sign in"}
      </button>
      <button
        type="button"
        className="block w-full text-xs text-muted hover:text-slate-300"
        onClick={() => setSso(true)}
      >
        Single sign-on
      </button>
      <p className="text-center text-xs text-muted">
        Forgot your password? Ask an administrator for a new one.
      </p>
    </form>
  );
}

/** For the moment when something is being hit that should not be. */
function StopEverything({ running }: { running: number }) {
  const queries = useQueryClient();
  const stop = useMutation({
    mutationFn: () => api.post<{ cancelled: string[]; left: number }>("/api/v1/runs/cancel-all"),
    onSettled: () => queries.invalidateQueries({ queryKey: ["runs"] }),
  });
  if (running === 0 && !stop.data && !stop.isError) return null;
  return (
    <div className="mb-4 flex flex-wrap items-center gap-3">
      <button
        className="rounded-sm border border-fail/60 px-3 py-1.5 text-sm text-fail hover:bg-fail/10 disabled:opacity-50"
        disabled={stop.isPending}
        onClick={() => {
          if (window.confirm("Stop every run that you may stop now? None will have a result."))
            stop.mutate();
        }}
      >
        {stop.isPending ? "Stopping…" : "Stop every run"}
      </button>
      <p role="status" className="text-sm text-muted">
        {stop.isError
          ? (stop.error as Error).message
          : stop.data
            ? `Stopped: ${stop.data.cancelled.length}.` +
              (stop.data.left > 0
                ? ` ${stop.data.left} still going, which an administrator can stop.`
                : "")
            : ""}
      </p>
    </div>
  );
}

function Runs({ mayStop }: { mayStop: boolean }) {
  const runs = useQuery({
    queryKey: ["runs"],
    // One request for the organisation's newest runs. This used to be a page
    // of projects followed by a request per project, which got slower with
    // every project and stopped being correct well before that: past one page
    // of projects, the newest run could belong to one nobody had fetched.
    queryFn: () => api.get<Page<Run>>("/api/v1/runs?limit=30"),
    // A list of runs goes stale the moment one of them moves.
    refetchInterval: 5_000,
  });

  if (runs.isError) return <Empty>Could not reach the API.</Empty>;
  if (!runs.data) return <Empty>Loading…</Empty>;
  if (runs.data.items.length === 0) return <Empty>No runs yet.</Empty>;

  const running = runs.data.items.filter((run) => !TERMINAL.has(run.status)).length;

  return (
    <>
      {mayStop ? <StopEverything running={running} /> : null}
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs uppercase tracking-wide text-muted">
            <th className="pb-2">Run</th>
            <th className="pb-2">Test</th>
            <th className="pb-2">Status</th>
            <th className="pb-2">SLA</th>
            <th className="hidden pb-2 sm:table-cell">Started</th>
          </tr>
        </thead>
        <tbody className="font-mono">
          {runs.data.items.map((run) => (
            <tr key={run.id} className="border-t border-line">
              <td className="py-2 pr-3">
                <Link
                  className="text-accent hover:underline"
                  href={`/runs/${run.id}`}
                >
                  #{run.runNumber}
                  {run.check ? <span className="ml-2 text-xs text-muted">check</span> : null}
                </Link>
                {run.degraded ? (
                  <span className="ml-2 text-xs text-warn">degraded</span>
                ) : null}
              </td>
              <td className="py-2 pr-4 font-sans">
                <Link
                  className="break-words text-slate-200 hover:underline"
                  href={`/tests/${run.performanceTestId}`}
                >
                  {run.testName}
                </Link>
                <Link
                  className="block break-words text-xs text-muted hover:underline"
                  href={`/projects/${run.projectId}`}
                >
                  {run.projectName}
                </Link>
                {/* A phone has no room for a column of its own. */}
                {run.startedAt ? (
                  <span className="block text-xs text-muted sm:hidden">
                    {new Date(run.startedAt).toLocaleString()}
                  </span>
                ) : null}
              </td>
              <td className="py-2 pr-2">
                <Status value={run.status} />
              </td>
              <td className="py-2">
                {run.slaResult ? <Status value={run.slaResult} /> : "—"}
              </td>
              <td className="hidden py-2 text-muted sm:table-cell">
                {run.startedAt
                  ? new Date(run.startedAt).toLocaleString()
                  : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

export default function Home() {
  const router = useRouter();
  const [signedIn, setSignedIn] = useState<boolean | null>(null);

  useEffect(() => setSignedIn(Boolean(readToken())), []);

  const me = useQuery({
    queryKey: ["me"],
    enabled: signedIn === true,
    queryFn: () => api.get<Me>("/api/v1/auth/me"),
  });

  const projects = useProjects(signedIn === true);

  if (signedIn === null) return null;
  if (!signedIn)
    return (
      <SignIn
        onDone={() => {
          // Where they were when they had to sign in.
          const place = takePlace();
          if (place) return router.replace(place);
          setSignedIn(true);
          router.refresh();
        }}
      />
    );

  return (
    <main className="space-y-6">
      <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-2">
        <h1 className="text-xl font-semibold text-slate-100">Runs</h1>
        <nav className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
          {/* Hidden from a viewer because a link that answers 403 is not
              navigation. The refusal itself is the server's, not this. */}
          {me.data?.orgRole === "ORG_ADMIN" ? (
            <>
              <Link
                className="text-accent hover:underline"
                href="/settings/users"
              >
                People
              </Link>
              <Link className="text-accent hover:underline" href="/settings/access">
                Targets and secrets
              </Link>
              <Link className="text-accent hover:underline" href="/settings/api-keys">
                API keys
              </Link>
              <Link className="text-accent hover:underline" href="/settings/notifications">
                Notifications
              </Link>
              <Link className="text-accent hover:underline" href="/settings/destinations">
                Send results
              </Link>
              <Link
                className="text-accent hover:underline"
                href="/settings/sso"
              >
                Single sign-on
              </Link>
            </>
          ) : null}
          <Link className="text-accent hover:underline" href="/projects">
            Projects →
          </Link>
          {me.data?.signsInWith === "PASSWORD" ? (
            <Link className="text-muted hover:text-slate-200" href="/settings/password">
              Your password
            </Link>
          ) : null}
          <button className="text-muted hover:text-slate-200" onClick={() => void signOut()}>
            Sign out
          </button>
        </nav>
      </div>
      <Card>
        <Runs mayStop={projects.may("test.execute")} />
      </Card>
    </main>
  );
}
