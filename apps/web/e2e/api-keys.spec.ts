import { expect, test, type Page } from "@playwright/test";

import { own } from "./password";

/**
 * Giving a pipeline a key, and taking it away.
 *
 * The secret is returned once, so the page has to put it in front of somebody
 * at that moment. The rest is that the key handed over is the one the choices
 * described: it runs tests, and cannot change what they accept.
 */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };
const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

const inDays = (days: number) => new Date(Date.now() + days * 86_400_000).toISOString();

async function signIn(page: Page, { email, password } = ADMIN): Promise<void> {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(email);
  await page.getByRole("textbox", { name: "Password" }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
}

test("a pipeline's key is shown once, does only its job, and can be revoked", async ({
  page,
  request,
}) => {
  const name = `pipeline-${Math.random().toString(36).slice(2, 8)}`;
  await signIn(page);
  await page.getByRole("link", { name: "API keys" }).click();
  await expect(page.getByRole("heading", { name: "API keys" })).toBeVisible();

  await page.getByRole("button", { name: "Create key" }).click();
  await expect(page.getByText("Give the key a name.")).toBeVisible();

  await page.getByRole("textbox", { name: "Name" }).fill(name);
  await page.getByRole("button", { name: "Create key" }).click();
  const secret = await page.locator("p.select-all").innerText();
  expect(secret).toMatch(/^plim_(live|test)_/);

  await page.getByRole("button", { name: "I have stored it" }).click();
  await expect(page.getByText(secret)).toHaveCount(0);

  const row = page.locator("li").filter({ hasText: name });
  await expect(row).toContainText("Run tests");
  await expect(row).toContainText("Never used");
  await expect(row).toContainText("Expires");

  const headers = { authorization: `Bearer ${secret}` };
  const projects = await request.get(`${API}/api/v1/projects`, { headers });
  expect(projects.status()).toBe(200);
  const listing = await request.get(`${API}/api/v1/api-keys`, { headers });
  expect(listing.status()).toBe(403);
  const policy = await request.put(`${API}/api/v1/target-policy`, {
    headers,
    data: { allowlist: [] },
  });
  expect(policy.status()).toBe(403);

  await page.reload();
  await expect(row).toContainText("Last used");

  // Saying no to the question leaves the key alone.
  page.once("dialog", (dialog) => void dialog.dismiss());
  await row.getByRole("button", { name: `Revoke ${name}` }).click();
  await expect(row).toBeVisible();

  page.once("dialog", (dialog) => void dialog.accept());
  await row.getByRole("button", { name: `Revoke ${name}` }).click();
  await expect(row).toHaveCount(0);
  const after = await request.get(`${API}/api/v1/projects`, { headers });
  expect(after.status()).toBe(401);
});

test("a key and a secret for one project stay in it", async ({ page, request }) => {
  const signedIn = await request.post(`${API}/api/v1/auth/login`, { data: ADMIN });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  const headers = { authorization: `Bearer ${accessToken}` };
  const tag = Math.random().toString(36).slice(2, 8);
  const made = await request.post(`${API}/api/v1/projects`, {
    headers,
    data: { name: `Only ${tag}`, projectKey: `O${tag.toUpperCase()}` },
  });
  const project = (await made.json()) as { id: string };

  await signIn(page);
  await page.getByRole("link", { name: "API keys" }).click();
  await page.getByRole("textbox", { name: "Name" }).fill(`key-${tag}`);
  await page.getByRole("combobox", { name: "Reaches" }).selectOption("SOME");
  await page.getByRole("button", { name: "Create key" }).click();
  await expect(page.getByText("Choose a project.")).toBeVisible();
  await page.getByRole("checkbox", { name: `Only ${tag}` }).check();
  await page.getByRole("button", { name: "Create key" }).click();
  const secret = await page.locator("p.select-all").innerText();
  const row = page.locator("li").filter({ hasText: `key-${tag}` });
  await expect(row).toContainText(`Only Only ${tag}`);
  const listed = await request.get(`${API}/api/v1/projects`, {
    headers: { authorization: `Bearer ${secret}` },
  });
  const { items } = (await listed.json()) as { items: { id: string }[] };
  expect(items.map((item) => item.id)).toEqual([project.id]);
  // Left behind, either of the two would stop the migration from being taken back.
  page.once("dialog", (dialog) => void dialog.accept());
  await row.getByRole("button", { name: `Revoke key-${tag}` }).click();
  await expect(row).toHaveCount(0);

  await page.goto("/settings/access");
  await page.getByRole("textbox", { name: "Name", exact: true }).fill(`S_${tag}`);
  await page.getByRole("combobox", { name: "Who can use it" }).selectOption(project.id);
  await page.getByLabel("Value", { exact: true }).fill("hidden");
  await page.getByRole("button", { name: "Store secret" }).click();
  const secretRow = page.locator("li").filter({ hasText: `S_${tag}` });
  await expect(secretRow).toContainText(`Only Only ${tag}`);
  page.once("dialog", (dialog) => void dialog.accept());
  await secretRow.getByRole("button", { name: `Delete S_${tag}` }).click();
  await expect(secretRow).toHaveCount(0);
});

test("somebody who is not an administrator is told so", async ({ page, request }) => {
  const signedIn = await request.post(`${API}/api/v1/auth/login`, { data: ADMIN });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  const email = `engineer-${Math.random().toString(36).slice(2, 8)}@example.com`;
  const invited = await request.post(`${API}/api/v1/users`, {
    headers: { authorization: `Bearer ${accessToken}` },
    data: { email, name: "Engineer", orgRole: "PERFORMANCE_ENGINEER" },
  });
  const { temporaryPassword } = (await invited.json()) as { temporaryPassword: string };

  await signIn(page, { email, password: await own(request, email, temporaryPassword) });
  await expect(page.getByRole("link", { name: "API keys" })).toHaveCount(0);
  await page.goto("/settings/api-keys");
  await expect(page.getByText("Only an administrator can manage API keys.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Create key" })).toHaveCount(0);
});

test("a key about to expire is marked, and what to do is said", async ({ page }) => {
  // Nobody can wait eleven months, so the answer is what is changed.
  await page.route(/\/api\/v1\/api-keys$/, (route) =>
    route.fulfill({
      headers: {
        "access-control-allow-origin": new URL(page.url()).origin,
        "access-control-allow-credentials": "true",
      },
      json: {
        items: [
          { name: "Old pipeline", expiresAt: inDays(5.5), expiringSoon: true },
          { name: "New pipeline", expiresAt: inDays(300), expiringSoon: false },
        ].map((key) => ({
          ...key,
          id: key.name,
          prefix: "plim_live_abcdef",
          scopes: ["test.read"],
          projectIds: null,
          lastUsedAt: null,
          createdAt: inDays(-60),
          createdBy: null,
        })),
      },
    }),
  );
  await signIn(page);
  await page.getByRole("link", { name: "API keys" }).click();
  await expect(page.locator("li").filter({ hasText: "Old pipeline" })).toContainText(
    "Expires soon: in 5 days",
  );
  await expect(page.locator("li").filter({ hasText: "New pipeline" })).not.toContainText("soon");
  await expect(page.getByText("About to expire: Old pipeline.")).toBeVisible();
});
