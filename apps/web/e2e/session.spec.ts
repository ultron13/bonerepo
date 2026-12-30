import { expect, test, type Page } from "@playwright/test";

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };

async function signIn(page: Page): Promise<void> {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
}

test("a session survives a reload and leaves no token behind to steal", async ({ page }) => {
  await signIn(page);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();

  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }));
  expect(stored).not.toContain("eyJ");
});

test("an expired access token is replaced without anyone noticing", async ({ page }) => {
  await signIn(page);
  // Refuse one request the way an aged-out token would be refused. It used to
  // end the session, every fifteen minutes, whatever the person was doing.
  let refused = 0;
  await page.route("**/api/v1/projects?*", async (route) => {
    if (refused++ === 0) {
      await route.fulfill({
        status: 401,
        headers: {
          "access-control-allow-origin": new URL(page.url()).origin,
          "access-control-allow-credentials": "true",
        },
        json: { error: { code: "UNAUTHENTICATED", message: "expired", requestId: "x" } },
      });
    } else await route.continue();
  });
  await page.getByRole("link", { name: "Projects →" }).click();
  // Any project will do: it is the list arriving at all that shows the session
  // was carried on, and not ended.
  await expect(page.getByRole("listitem").first()).toBeVisible();
  expect(refused).toBeGreaterThan(1);
});

test("signing out ends the session", async ({ page }) => {
  await signIn(page);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  await page.goto("/projects");
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();

  // And whoever signs in then is brought to where they wanted to go.
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Projects" })).toBeVisible();
});

test("a target is permitted and withdrawn from the browser", async ({ page }) => {
  const host = `staging-${Math.random().toString(36).slice(2, 8)}.example.com`;
  await signIn(page);
  await page.getByRole("link", { name: "Targets and secrets" }).click();
  await page.getByRole("textbox", { name: /Host, domain/ }).fill(host);
  await page.getByRole("button", { name: "Permit target" }).click();
  await expect(page.getByText(host, { exact: true })).toBeVisible();

  // The refusal is the server's, and its reason is what is shown.
  await page.getByRole("textbox", { name: /Host, domain/ }).fill("169.254.169.254");
  await page.getByRole("button", { name: "Permit target" }).click();
  await expect(page.getByText(/never permitted/)).toBeVisible();

  await page.getByRole("button", { name: `Remove ${host}` }).click();
  await expect(page.getByText(host, { exact: true })).toBeHidden();
});
