import { expect, test, type Page } from "@playwright/test";

import { finishedRun } from "./runs";

/**
 * The v0.1 journey, as a person performs it.
 *
 * These assert what a user can see and do. The numbers themselves -- that a
 * percentile is merged rather than averaged, that errors group -- are proven
 * against the API by the integration suite, because a browser is a poor place
 * to check arithmetic.
 */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };

const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

async function signIn(page: Page): Promise<void> {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
}

test("a wrong password does not sign anyone in", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill("not-the-password");
  await page.getByRole("button", { name: "Sign in" }).click();

  // The refusal is shown rather than swallowed, and the form stays put.
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Runs" })).toHaveCount(0);
});

test("signing in shows the runs", async ({ page }) => {
  await signIn(page);
  await expect(page.getByRole("table")).toBeVisible();
  // Which test, and of which project. Every project has a run #1.
  const row = finishedRun(page);
  await expect(row.locator('a[href^="/tests/"]')).toHaveText(/\S/);
  await expect(row.locator('a[href^="/projects/"]')).toHaveText(/\S/);
});

test("a run opens and reports what it measured", async ({ page }) => {
  await signIn(page);

  const completed = finishedRun(page);
  await expect(completed).toBeVisible();
  await completed.getByRole("link", { name: /^#/ }).click();

  await expect(page.getByRole("heading", { name: /^Run #/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Results" })).toBeVisible();

  // The claim the whole project turns on, stated where a user reads it.
  await expect(
    page.getByText(/merged across every generator, never averaged/i),
  ).toBeVisible();

  // A completed run names the commit it was pinned to, so what ran is
  // recoverable from what is shown.
  await expect(page.getByText(/Pinned to commit/)).toBeVisible();
});

test("a run's transactions carry percentiles", async ({ page, request }) => {
  // One that went on until all its users were there. The newest may have been stopped
  // before, and then the whole of it is all there is to show.
  const signedIn = await request.post(`${API}/api/v1/auth/login`, { data: ADMIN });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  const headers = { authorization: `Bearer ${accessToken}` };
  const recent = await request.get(`${API}/api/v1/runs?limit=50`, { headers });
  const { items } = (await recent.json()) as { items: { id: string; status: string }[] };
  let whole: string | undefined;
  for (const { id, status } of items) {
    if (status !== "COMPLETED") continue;
    const metrics = await request.get(`${API}/api/v1/runs/${id}/metrics`, { headers });
    if (((await metrics.json()) as { steady: unknown }).steady) {
      whole = id;
      break;
    }
  }
  expect(whole, "a completed run in which all users were there").toBeTruthy();

  await signIn(page);
  await page.goto(`/runs/${whole}`);
  // What its limits were held against, and everything.
  for (const name of ["With all users running", "The whole run"]) {
    const results = page.getByRole("table", { name });
    await expect(results.getByRole("columnheader", { name: "p95" })).toBeVisible();
    // At least one transaction, with a duration rather than a placeholder.
    await expect(results.getByRole("row").filter({ hasText: /\d+ms/ }).first()).toBeVisible();
  }
});

test("an unauthenticated visitor is asked to sign in", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Runs" })).toHaveCount(0);
});

test("a finished run can be saved as a report", async ({ page }) => {
  await signIn(page);
  await finishedRun(page)
    .getByRole("link", { name: /^#/ })
    .click();
  const saved = page.waitForEvent("download");
  await page.getByRole("button", { name: "Report, PDF" }).click();
  expect((await saved).suggestedFilename()).toMatch(/^plimsoll-run-\d+\.pdf$/);
});
