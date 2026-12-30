/**
 * Where somebody was when they had to sign in, to bring them back there. It is this tab's own
 * and an address of this site, and it goes nowhere: not to the API, and not to a provider.
 */
const KEY = "plimsoll.place";

export function rememberPlace(): void {
  const { pathname, search } = window.location;
  if (pathname === "/" || pathname.startsWith("/sign-in")) return;
  try {
    sessionStorage.setItem(KEY, pathname + search);
  } catch {
    // Without storage they begin at the start, as they always did.
  }
}

/** Once: the next time somebody signs in here, it may be somebody else. */
export function takePlace(): string | null {
  try {
    const place = sessionStorage.getItem(KEY);
    sessionStorage.removeItem(KEY);
    if (!place) return null;
    // Anything that would lead to another site is not one of ours.
    const url = new URL(place, window.location.origin);
    return url.origin === window.location.origin ? url.pathname + url.search : null;
  } catch {
    return null;
  }
}
