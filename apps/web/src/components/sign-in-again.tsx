"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { refreshSession, signOnUrl, signOut } from "@/lib/api";
import { rememberPlace } from "@/lib/place";

/**
 * A session that began at the identity provider is over after some hours, and the provider
 * has to be asked again. `over` is whether a page is still there behind this: then what
 * somebody typed can be kept, by signing in beside it.
 */
export function SignInAgain({ slug, over }: { slug: string; over: boolean }) {
  const queries = useQueryClient();

  useEffect(() => {
    // Back from the tab where they signed in.
    const look = () => {
      if (document.visibilityState !== "visible") return;
      void refreshSession()
        .then(async (alive) => {
          if (alive) await queries.invalidateQueries();
        })
        .catch(() => undefined);
    };
    document.addEventListener("visibilitychange", look);
    window.addEventListener("focus", look);
    return () => {
      document.removeEventListener("visibilitychange", look);
      window.removeEventListener("focus", look);
    };
  }, [queries]);

  const what = (
    <>
      <p className="text-sm text-slate-200">
        Your sign-in has ended. Your identity provider has to confirm again who you are.
      </p>
      <div className="flex flex-wrap gap-3">
        <button
          className="rounded-sm bg-accent px-3 py-2 text-sm font-medium text-ink"
          onClick={() => {
            rememberPlace();
            window.location.href = signOnUrl(slug);
          }}
        >
          Sign in again
        </button>
        {over ? (
          <a
            className="rounded-sm border border-line px-3 py-2 text-sm text-slate-300 hover:border-accent"
            href={signOnUrl(slug)}
            target="_blank"
            rel="noopener"
          >
            Use a new tab
          </a>
        ) : null}
        <button
          className="px-1 py-2 text-xs text-muted hover:text-slate-300"
          onClick={() => void signOut()}
        >
          Sign in another way
        </button>
      </div>
      {over ? (
        <p className="text-xs text-muted">
          <em>Sign in again</em> brings you back to this page. What you typed here and did not save
          stays only if you use a new tab, and then come back to this one.
        </p>
      ) : null}
    </>
  );

  return over ? (
    <>
      {/* The page ends above it, so that nothing is hidden behind. */}
      <div className="h-56" />
      <section
        role="alert"
        className="fixed inset-x-0 bottom-0 z-50 border-t border-warn/60 bg-surface"
      >
        <div className="mx-auto max-w-6xl space-y-3 px-6 py-4">{what}</div>
      </section>
    </>
  ) : (
    <main className="mx-auto mt-24 max-w-sm space-y-4">
      <h1 className="text-xl font-semibold text-slate-100">Plimsoll</h1>
      {what}
    </main>
  );
}
