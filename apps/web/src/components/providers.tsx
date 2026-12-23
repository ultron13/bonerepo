"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { readToken, refreshSession } from "@/lib/api";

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

  useEffect(() => {
    if (signingIn || known) return;
    let left = false;
    (readToken() ? Promise.resolve(true) : refreshSession())
      .catch(() => false)
      .then((alive) => {
        if (left) return;
        if (!alive && path !== "/") router.replace("/");
        setKnown(true);
      });
    return () => {
      left = true;
    };
  }, [known, path, router, signingIn]);

  return known || signingIn ? children : null;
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
