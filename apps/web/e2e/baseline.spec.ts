import { expect, test, type Page } from "@playwright/test";

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };

async function signIn(page: Page): Promise<void> {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
}

test("a run is made the baseline, and stops being it", async ({ page }) => {
  await signIn(page);
  await page
    .getByRole("row")
    .filter({ hasText: "COMPLETED" })
    .first()
    .getByRole("link")
    .click();
  await expect(page.getByRole("heading", { name: "Comparison" })).toBeVisible();

  await page.getByRole("spinbutton", { name: /Allowed difference/ }).fill("15");
  await page.getByRole("checkbox", { name: "Fail a run that is worse" }).check();
  await page.getByRole("button", { name: "Use this run as the baseline" }).click();
  await expect(page.getByText(/This run is the baseline/)).toBeVisible();

  // Kept, and not only shown.
  await page.reload();
  await expect(page.getByText(/This run is the baseline/)).toBeVisible();
  await expect(page.getByRole("spinbutton", { name: /Allowed difference/ })).toHaveValue("15");
  await expect(page.getByRole("checkbox", { name: "Fail a run that is worse" })).toBeChecked();

  await page.getByRole("button", { name: "Stop comparing with this run" }).click();
  await expect(page.getByText(/This test has no baseline/)).toBeVisible();
});
