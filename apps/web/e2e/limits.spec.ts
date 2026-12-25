import { expect, test, type Page } from "@playwright/test";

/** What a project may do, set by an administrator and seen by whoever it stops. */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };
const VIEWER = { ...ADMIN, email: "viewer@demo.plimsoll.dev" };
const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

async function signIn(page: Page, who = ADMIN): Promise<void> {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(who.email);
  await page.getByRole("textbox", { name: "Password" }).fill(who.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
}

test("a project is limited, and those it limits can see how", async ({ page, request }) => {
  const signedIn = await request.post(`${API}/api/v1/auth/login`, { data: ADMIN });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  const headers = { authorization: `Bearer ${accessToken}` };
  const key = `P${Math.random().toString(36).slice(2, 8).toUpperCase()}`;
  const created = await request.post(`${API}/api/v1/projects`, {
    headers,
    data: { name: `Limits ${key}`, projectKey: key },
  });
  const { id } = (await created.json()) as { id: string };

  await signIn(page);
  await page.goto(`/projects/${id}`);
  await expect(page.getByText("demo-target", { exact: true })).toBeVisible();

  await page.getByRole("spinbutton", { name: "Most virtual users at once" }).fill("50");
  await page.getByRole("spinbutton", { name: "Longest test (s)" }).fill("600");
  await page.getByRole("checkbox", { name: /its own targets/ }).check();
  await page.getByRole("textbox", { name: "Targets, one on each line" }).fill("example.org");
  await page.getByRole("button", { name: "Save limits" }).click();
  await expect(page.getByText(/outside the targets this organisation permits/)).toBeVisible();
  await page.getByRole("textbox", { name: "Targets, one on each line" }).fill("demo-target");
  await page.getByRole("button", { name: "Save limits" }).click();
  await expect(page.getByText("0 of 50")).toBeVisible();
  await expect(page.getByText("600 seconds")).toBeVisible();

  await page.context().clearCookies();
  await signIn(page, VIEWER);
  await page.goto(`/projects/${id}`);
  await expect(page.getByText("0 of 50")).toBeVisible();
  await expect(page.getByRole("button", { name: "Save limits" })).toHaveCount(0);
});

test("an administrator limits the whole organisation", async ({ page }) => {
  await signIn(page);
  await page.goto("/settings/access");
  const longest = page.getByRole("spinbutton", { name: "Longest test (s)" });
  // Far above what the other journeys do, which run beside this one.
  await longest.fill("86400");
  await page.getByRole("button", { name: "Save limits" }).click();
  await page.reload();
  await expect(longest).toHaveValue("86400");
  await longest.fill("");
  await page.getByRole("button", { name: "Save limits" }).click();
  await page.reload();
  await expect(page.getByRole("button", { name: "Save limits" })).toBeVisible();
  await expect(longest).toHaveValue("");
});
