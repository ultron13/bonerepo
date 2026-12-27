import type { Locator, Page } from "@playwright/test";

/** The newest load test that has finished. A run in flight has no results yet, and a
 * check is no load test: its page shows other things. */
export function finishedRun(page: Page): Locator {
  return page
    .getByRole("row")
    .filter({ hasText: "COMPLETED", hasNotText: /#\d+\s*check/ })
    .first();
}
