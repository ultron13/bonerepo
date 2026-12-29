import { expect, test } from "@playwright/test";

/**
 * What the styles in globals.css put back.
 *
 * A new major version of Tailwind can take a browser's own style away without a class
 * changing, and no other test here would notice. Each of these was lost once.
 */

const VIEWER = { email: "viewer@demo.plimsoll.dev", password: "plimsoll-demo-password" };

test("what cannot be changed looks so, and numbers keep apart", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(VIEWER.email);
  await page.getByRole("textbox", { name: "Password" }).fill(VIEWER.password);
  const signIn = page.getByRole("button", { name: "Sign in" });
  await expect(signIn).toHaveCSS("cursor", "pointer");
  await signIn.click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();

  await expect(page.getByRole("cell").first()).toHaveCSS("padding-left", "1px");

  await page.getByRole("row").nth(1).locator('a[href^="/tests/"]').click();
  const choice = page.getByRole("combobox").first();
  await expect(choice).toBeDisabled();
  await expect(choice).toHaveCSS("opacity", "0.7");
});
