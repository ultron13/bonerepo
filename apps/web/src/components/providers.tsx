"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, useSyncExternalStore, type ReactNode } from "react";

import { SignInAgain } from "@/components/sign-in-again";
import { endedAt, onSession, readToken, refreshSession } from "@/lib/api";
import { rememberPlace } from "@/lib/place";

/**
 * Finds out who is here before anything asks the API for anything.
 *
 * The access token lives in memory, so a reload starts without one. The cookie
 * is still there, and this trades it in -- once, before the first query, so
 * that a page of queries does not each discover it separately.
 */
function Session({ children }: { children: ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  // The page an identity provider returns to does its own trade.
  const signingIn = path.startsWith("/sign-in");
  const [known, setKnown] = useState(false);
  // Whether a page was shown, which is then left as it is when the session ends.
  const [shown, setShown] = useState(false);
  const ended = useSyncExternalStore(onSession, endedAt, () => null);

  useEffect(() => {
    if (signingIn || known) return;
    let left = false;
    (readToken() ? Promise.resolve(true) : refreshSession())
      .catch(() => false)
      .then((alive) => {
        if (left) return;
        if (!alive && !endedAt() && path !== "/") {
          rememberPlace();
          router.replace("/");
        }
        setShown(alive || !endedAt());
        setKnown(true);
      });
    return () => {
      left = true;
    };
  }, [known, path, router, signingIn]);

  if (signingIn) return children;
  if (!known) return null;
  return (
    <>
      {shown || !ended ? children : null}
      {ended ? <SignInAgain slug={ended} over={shown} /> : null}
    </>
  );
}

export function Providers({ children }: { children: ReactNode }) {
  // Created once per browser session rather than per render, so a refetch does
  // not restart every in-flight query.
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 2_000 },
        },
      }),
  );
  return (
    <QueryClientProvider client={client}>
      <Session>{children}</Session>
    </QueryClientProvider>
  );
}
