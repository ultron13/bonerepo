import { expect, test } from "@playwright/test";

import { finishedRun } from "./runs";

/**
 * Reading a run on a phone.
 *
 * A table wider than the screen moves in its own box. The page used to move with it, and
 * the figures ran off the card that they belong to.
 */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };

test.use({ viewport: { width: 390, height: 844 } });

test("the results of a run fit a phone", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await finishedRun(page).getByRole("link", { name: /^#/ }).click();

  const table = page.getByRole("table", { name: "The whole run" });
  await expect(table).toBeVisible();
  const wide = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(wide).toBeLessThanOrEqual(390);

  // The last figure can be reached, and it is still said whose it is. Not quite all of it:
  // the width of a column is no whole number of pixels, and how far a box moves is.
  const last = table.getByRole("row").last();
  await last.getByRole("cell").last().scrollIntoViewIfNeeded();
  await expect(last.getByRole("cell").last()).toBeInViewport({ ratio: 0.95 });
  await expect(last.getByRole("cell").first()).toBeInViewport({ ratio: 0.95 });
});
