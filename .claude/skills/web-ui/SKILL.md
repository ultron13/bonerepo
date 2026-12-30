---
name: web-ui
description: "Build or change the Plimsoll web interface in apps/web: pages, components, data fetching, sign-in, live runs, accessibility, or browser tests."
---

# The web interface

Next.js App Router, strict TypeScript, TanStack Query. Read the guide in `node_modules/next/dist/docs/` if an API looks unfamiliar; this version differs from older ones.

- Server state lives in TanStack Query. No Redux, and no copies in `useState`.
- All requests go through `src/lib/api.ts`, which holds the token in memory, refreshes it once across tabs, and sends an expired session to sign-in.
- Types come from the generated contracts. Do not retype a response by hand if it is already there.
- Hiding a button is not access control. Handle the 403.
- What a person may do depends on the project: `useProject(id).may("test.write")` from `src/lib/projects.ts`, never `me.orgRole`, which is for what belongs to the whole organisation.
- Show every state: loading, empty, error, and *partial*. A failed or degraded run must say why, on the page.
- A list may have more pages. Follow `nextCursor`.
- Dates arrive in UTC and are localised when rendered.
- A session can end while somebody types. `src/components/sign-in-again.tsx` says so over the page and leaves it as it is, so do not navigate away on a 401 yourself. `src/lib/place.ts` remembers where to come back to.
- A form that replaces something begins with what is there. Left empty, a field would take away what nobody meant to.
- What cannot be taken back, or shuts somebody out, says whom it touches before it is done, by name, and asks the server for it at that moment: *Turn off* in `src/app/settings/sso/page.tsx`, closing a project in `src/components/members.tsx`.
- An `Input` with a hint has the hint in its accessible name, so a browser test finds it by `/^Group Exactly/` and not by the exact label.
- Controls have labels, focus is visible, and status is never colour alone.
- Charts are drawn in `src/components/charts.tsx`, by hand: four small ones that share a moment, each with one scale. No second scale on a chart. Colours were checked for people who do not tell them all apart; add none without checking. Every figure is also in the table below them, and arrow keys do what the pointer does.
- Colours are named in `@theme` in `src/app/globals.css`; there is no `tailwind.config`. What its base layer says is there because Tailwind 4 drops it, and `e2e/look.spec.ts` holds it.
- A table goes in `Wide`, its numbers have `NUMBER`, and the name of a row of many has `ROW_NAME` (`src/components/ui.tsx`). Look at it 390 pixels wide, moved to its end, and with a name that has no spaces. A number that is half covered must not read as a smaller one.
- Show numbers in the unit people wrote them in, and say how a percentile was computed.

Check with `npm run typecheck`, `npm run lint`, `npm run build`, then `make e2e`. A new journey gets a Playwright test in `e2e/`. Then look at the page itself: a passing test does not notice a confusing one.
