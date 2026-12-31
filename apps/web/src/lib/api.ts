/**
 * The one place a request is shaped and a token is attached.
 *
 * The browser reaches the API directly rather than through a Next.js proxy:
 * one origin to reason about, one place the token lives, and no server-side
 * copy of a credential that belongs to the person holding the tab.
 */

import { rememberPlace, takePlace } from "@/lib/place";

// Empty means the host this page came from, which is right wherever one ingress
// serves both. `make dev` serves them on two ports and bakes the other one in.
const BASE = process.env.NEXT_PUBLIC_API_URL ?? "";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details?: Record<string, unknown>,
  ) {
    super(message);
  }

  /**
   * The failing checks, or the fields that were refused, when there are any.
   *
   * Preflight reports every failure at once rather than the first, and that
   * list is the whole reason the endpoint is shaped the way it is. Showing
   * only the summary would send someone round the loop once per problem.
   */
  checks(): string[] {
    const fields = this.details?.fields;
    if (Array.isArray(fields)) {
      return fields.map((item) => {
        const { field, problem } = item as { field?: string; problem?: string };
        return `${field}: ${problem?.replace(/^Value error, /, "")}`;
      });
    }
    const checks = this.details?.checks;
    if (!Array.isArray(checks)) return [];
    return checks
      .filter((check) => (check as { status?: string }).status === "FAIL")
      .map((check) => {
        const { code, detail } = check as { code?: string; detail?: string };
        return detail ? `${code}: ${detail}` : String(code);
      });
  }
}

/**
 * Held in memory and nowhere else. Anything in localStorage can be read by any
 * script that ever runs on this page, and outlives the tab. The httpOnly
 * refresh cookie is what survives a reload; this is traded for it again.
 */
let accessToken: string | null = null;

export function readToken(): string | null {
  return accessToken;
}

export function apiBase(): string {
  return BASE || (typeof window === "undefined" ? "" : window.location.origin);
}

/**
 * The organisation whose provider has to say again who this is, once a session that began
 * there is over. Not a reason to leave the page: what somebody typed is still on it.
 */
let ended: string | null = null;
const listeners = new Set<() => void>();

export function endedAt(): string | null {
  return ended;
}

/** Called when a session ends that way, and when somebody has signed in again. */
export function onSession(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function setEnded(slug: string | null): void {
  if (slug === ended) return;
  ended = slug;
  listeners.forEach((listener) => listener());
}

export function signOnUrl(slug: string): string {
  return `${apiBase()}/api/v1/auth/oidc/${encodeURIComponent(slug)}/start`;
}

let refreshing: Promise<boolean> | null = null;

/**
 * Trade the refresh cookie for an access token. False means there is no
 * session, and somebody has to sign in.
 *
 * One at a time, in this tab and across all of them: a refresh token is good
 * once, and presenting one twice is what a thief looks like.
 */
export function refreshSession(): Promise<boolean> {
  refreshing ??= exclusively(async () => {
    const response = await fetch(`${apiBase()}/api/v1/auth/refresh`, {
      method: "POST",
      credentials: "include",
    });
    if (!response.ok) {
      accessToken = null;
      const body = (await response.json().catch(() => null)) as {
        error?: { details?: { signInAgain?: string } };
      } | null;
      setEnded(body?.error?.details?.signInAgain ?? null);
      return false;
    }
    accessToken = ((await response.json()) as { accessToken: string }).accessToken;
    setEnded(null);
    return true;
  }).finally(() => {
    refreshing = null;
  });
  return refreshing;
}

async function exclusively<T>(work: () => Promise<T>): Promise<T> {
  // Absent outside a secure context, where the server's few seconds of grace
  // for a second tab are what is left.
  if (!navigator.locks) return work();
  return (await navigator.locks.request("plimsoll.refresh", work)) as T;
}

/**
 * `signingIn` marks the one request whose 401 is an answer rather than an
 * expiry. Everything else that gets a 401 has presented a token that is no
 * longer good, and the session ends; sign-in has presented a password that
 * was wrong, and the person needs to be told so rather than returned to a
 * blank form.
 */
async function request<T>(
  path: string,
  init: RequestInit = {},
  signingIn = false,
): Promise<T> {
  const send = (token: string | null) => fetch(`${apiBase()}${path}`, {
    ...init,
    // The refresh cookie is httpOnly and lives on the API's origin, so it
    // only travels if the request asks for it. Without this the rotation the
    // API implements is never reached, and a session simply ends when its
    // access token does.
    credentials: "include",
    headers: {
      "content-type": "application/json",
      ...(token ? { authorization: `Bearer ${token}` } : {}),
      ...(init.headers ?? {}),
    },
  });
  const again = () => new ApiError(401, "UNAUTHENTICATED", "Sign in again to go on.");
  // A page asks every few seconds. The answer changes when somebody signs in, not before.
  if (ended && !signingIn) throw again();
  let response = await send(accessToken);

  if (response.status === 401 && !signingIn) {
    // The access token is good for fifteen minutes and a session for much
    // longer, so the first answer to an expired one is to get another.
    if (await refreshSession()) response = await send(accessToken);
    if (response.status === 401) {
      accessToken = null;
      if (ended) throw again();
      if (typeof window !== "undefined") {
        rememberPlace();
        window.location.href = "/";
      }
      throw new ApiError(401, "UNAUTHENTICATED", "The session has expired.");
    }
  }

  if (!response.ok) {
    // The API answers a documented error envelope; surfacing its message is
    // what makes a refusal actionable rather than a status code.
    let code = "UNKNOWN";
    let message = response.statusText;
    let details: Record<string, unknown> | undefined;
    try {
      const body = (await response.json()) as {
        error?: {
          code?: string;
          message?: string;
          details?: Record<string, unknown>;
        };
      };
      const envelope = body.error ?? {};
      code = envelope.code ?? code;
      message = envelope.message ?? message;
      details = envelope.details;
    } catch {
      // A response with no envelope: the status is all there is to report.
    }
    throw new ApiError(response.status, code, message, details);
  }

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown, headers?: Record<string, string>) =>
    request<T>(path, {
      method: "POST",
      body: body ? JSON.stringify(body) : undefined,
      headers,
    }),
  patch: <T>(path: string, body: unknown) =>
    request<T>(path, { method: "PATCH", body: JSON.stringify(body) }),
  put: <T>(path: string, body: unknown) =>
    request<T>(path, { method: "PUT", body: JSON.stringify(body) }),
  delete: <T>(path: string) => request<T>(path, { method: "DELETE" }),

  /** For what the API makes itself, and answers with whole. */
  save: async (path: string, filename: string): Promise<void> => {
    const send = () =>
      fetch(`${apiBase()}${path}`, {
        credentials: "include",
        headers: accessToken ? { authorization: `Bearer ${accessToken}` } : {},
      });
    let response = await send();
    if (response.status === 401 && (await refreshSession())) response = await send();
    if (!response.ok) {
      const body = (await response.json().catch(() => ({}))) as { error?: { message?: string } };
      throw new ApiError(response.status, "UNKNOWN", body.error?.message ?? "That did not work.");
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  },

  /**
   * A link cannot carry the token and the token must not go in the address, so
   * the API is asked for the file's own short-lived one and that is followed.
   */
  download: async (path: string, filename: string): Promise<void> => {
    const { url } = await request<{ url: string }>(path, {
      headers: { accept: "application/json" },
    });
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
  },
};

/**
 * `newPassword` only for a password that somebody else made: without it the answer to that one
 * is PASSWORD_CHANGE_REQUIRED. `organization` when the same password is somebody's in two.
 */
export async function signIn(
  email: string,
  password: string,
  newPassword?: string,
  organization?: string,
): Promise<void> {
  const body = await request<{ accessToken: string }>(
    "/api/v1/auth/login",
    { method: "POST", body: JSON.stringify({ email, password, newPassword, organization }) },
    true,
  );
  accessToken = body.accessToken;
}

/** Ends every session but this one, which goes on with what the answer brings. */
export async function changePassword(currentPassword: string, newPassword: string): Promise<void> {
  const body = await api.post<{ accessToken: string }>("/api/v1/auth/password", {
    currentPassword,
    newPassword,
  });
  accessToken = body.accessToken;
}

/** Ends the session on the server too, so a copied cookie stops working. */
export async function signOut(): Promise<void> {
  try {
    await request("/api/v1/auth/logout", { method: "POST" }, true);
  } finally {
    accessToken = null;
    takePlace();
    window.location.href = "/";
  }
}
