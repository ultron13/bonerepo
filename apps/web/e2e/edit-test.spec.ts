import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { own } from "./password";

/**
 * Changing what a test does and what it accepts.
 *
 * The limits are the gate, so what matters is that what the page shows is what
 * is stored, that a limit's name does not outlive its number, and that two
 * people editing at once do not undo each other.
 */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };
const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

interface Limit {
  name: string;
  [key: string]: unknown;
}
interface Test {
  id: string;
  name: string;
  version: number;
  configuration: Record<string, unknown>;
  slaRules: Limit[];
  plans: Record<string, unknown>[];
}

async function signIn(page: Page, { email, password } = ADMIN): Promise<void> {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(email);
  await page.getByRole("textbox", { name: "Password" }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
}

async function newTest(request: APIRequestContext) {
  const signedIn = await request.post(`${API}/api/v1/auth/login`, { data: ADMIN });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  const headers = { authorization: `Bearer ${accessToken}` };
  const suffix = Math.random().toString(36).slice(2, 8).toUpperCase();
  const post = async (path: string, data: unknown) => {
    const answer = await request.post(`${API}/api/v1/${path}`, { headers, data });
    expect(answer.ok(), await answer.text()).toBe(true);
    return (await answer.json()) as Test;
  };
  const project = await post("projects", { name: `Edit ${suffix}`, projectKey: `E${suffix}` });
  const repo = await post(`projects/${project.id}/script-repos`, {
    name: "plans",
    repoUrl: "http://script-fixture/public/plans.git",
    planPath: "perf/checkout.jmx",
    defaultRef: "main",
  });
  const pools = await request.get(`${API}/api/v1/generator-pools`, { headers });
  const pool = ((await pools.json()) as { items: Test[] }).items[0];
  const created = await post(`projects/${project.id}/tests`, {
    name: `edit-${suffix}`,
    configuration: {
      virtualUsers: 2,
      durationSeconds: 20,
      generatorPoolId: pool?.id,
      maxCapacityLossPercent: 25,
    },
    plans: [{ scriptRepoId: repo.id, virtualUsers: 2 }],
    slaRules: [
      { name: "p95 under 1000ms", metric: "p95", operator: "lt", threshold: 1000, unit: "ms" },
      { name: "promise to customers", metric: "p99", operator: "lt", threshold: 2, unit: "s" },
    ],
  });
  const read = async () =>
    (await (await request.get(`${API}/api/v1/tests/${created.id}`, { headers })).json()) as Test;
  return { created, headers, project, read };
}

test("a test's load and limits are changed from the browser", async ({ page, request }) => {
  const { created, project, read } = await newTest(request);
  await signIn(page);
  await page.goto(`/projects/${project.id}`);
  await page.getByRole("link", { name: created.name }).click();
  await expect(page.getByRole("heading", { name: created.name })).toBeVisible();

  await page.getByRole("spinbutton", { name: "Virtual users" }).fill("4");
  const limits = page.locator("li");
  await limits.nth(0).getByRole("spinbutton", { name: "Limit" }).fill("500");
  // A name nobody chose follows the number; a chosen one is left alone.
  await expect(limits.nth(0).getByRole("textbox", { name: "Name", exact: true })).toHaveValue(
    "p95 under 500ms",
  );
  await limits.nth(1).getByRole("spinbutton", { name: "Limit" }).fill("1.5");
  await expect(limits.nth(1).getByRole("textbox", { name: "Name", exact: true })).toHaveValue("promise to customers");

  await page.getByRole("button", { name: "Add a limit" }).click();
  await limits.nth(2).getByRole("combobox", { name: "Measure" }).selectOption("error_rate");
  await expect(limits.nth(2).getByRole("spinbutton", { name: "Limit" })).toHaveValue("1");
  await limits.nth(2).getByRole("spinbutton", { name: "Limit" }).fill("0.5");
  await limits.nth(2).getByRole("textbox", { name: "Transaction" }).fill("Login");
  await limits.nth(2).getByRole("combobox", { name: "When it is broken" }).selectOption("WARNING");
  // On unless somebody turns it off, and turning it off is said out loud.
  const stop = page.getByRole("spinbutton", { name: /^Stop when more than/ });
  await expect(stop).toHaveValue("50");
  await stop.fill("");
  await expect(page.getByText("even if the service goes down")).toBeVisible();
  // Off unless somebody turns it on, and what that allows is said out loud.
  const choose = page.getByRole("checkbox", { name: /^Let a pipeline choose the commit/ });
  await expect(choose).not.toBeChecked();
  await choose.check();
  await expect(page.getByText("can now run any commit")).toBeVisible();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved. The next run uses it")).toBeVisible();

  const stored = await read();
  expect(stored.configuration.allowRunRef).toBe(true);
  expect(stored.configuration.stopOnErrorsPercent).toBeNull();
  expect(stored.configuration.stopOnErrorsSeconds).toBe(30);
  // The plans must add up to the workload, or preflight refuses the run.
  expect(stored.configuration.virtualUsers).toBe(4);
  expect(stored.plans[0]?.virtualUsers).toBe(4);
  // Not on the page, so not to be lost by saving it.
  expect(stored.configuration.maxCapacityLossPercent).toBe(25);
  // In the order they are always read: by name.
  expect(stored.slaRules).toMatchObject([
    {
      name: "Login: Error rate under 0.5%",
      metric: "error_rate",
      entity: "Login",
      threshold: 0.5,
      unit: "%",
      severity: "WARNING",
    },
    { name: "p95 under 500ms", threshold: 500, unit: "ms", severity: "ERROR" },
    { name: "promise to customers", threshold: 1.5, unit: "s" },
  ]);

  // Saving twice in a row is one person editing, not a conflict.
  for (let left = 3; left > 0; left -= 1) {
    await limits.nth(0).getByRole("button", { name: /^Remove/ }).click();
  }
  await expect(page.getByText("No limit is checked")).toBeVisible();
  await expect(page.getByText("Saved.")).toHaveCount(0);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved. The next run uses it")).toBeVisible();
  expect((await read()).slaRules).toEqual([]);
});

test("a copy is a test of its own", async ({ page, request }) => {
  const { created, read } = await newTest(request);
  await signIn(page);
  await page.goto(`/tests/${created.id}`);
  await page.getByRole("button", { name: "Copy this test" }).click();
  await expect(page.getByRole("heading", { name: `${created.name} (copy)` })).toBeVisible();
  expect(page.url()).not.toContain(created.id);
  await page.getByRole("spinbutton", { name: "Virtual users" }).fill("9");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved. The next run uses it")).toBeVisible();
  expect((await read()).configuration.virtualUsers).toBe(2);
});

test("a refused edit says why, and does not overwrite somebody else's", async ({
  page,
  request,
}) => {
  const { created, headers, read } = await newTest(request);
  await signIn(page);
  await page.goto(`/tests/${created.id}`);

  const limit = page.locator("li").nth(0);
  await limit.getByRole("spinbutton", { name: "Limit" }).fill("-1");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("the threshold must be a positive number")).toBeVisible();

  await request.patch(`${API}/api/v1/tests/${created.id}`, {
    headers,
    data: { version: created.version, name: "Somebody else's name" },
  });
  await limit.getByRole("spinbutton", { name: "Limit" }).fill("700");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("modified by someone else")).toBeVisible();
  expect((await read()).name).toBe("Somebody else's name");
});

test("somebody who may only run tests sees the limits and cannot change them", async ({
  page,
  request,
}) => {
  const { created, headers } = await newTest(request);
  const email = `tester-${Math.random().toString(36).slice(2, 8)}@example.com`;
  const invited = await request.post(`${API}/api/v1/users`, {
    headers,
    data: { email, name: "Tester", orgRole: "TESTER" },
  });
  const { temporaryPassword } = (await invited.json()) as { temporaryPassword: string };

  await signIn(page, { email, password: await own(request, email, temporaryPassword) });
  await page.goto(`/tests/${created.id}`);
  await expect(page.getByText("You can see this test but not change it.")).toBeVisible();
  await expect(page.getByRole("spinbutton", { name: "Limit" }).first()).toHaveValue("1000");
  await expect(page.getByRole("spinbutton", { name: "Limit" }).first()).toBeDisabled();
  await expect(page.getByRole("button", { name: "Save" })).toBeDisabled();
});
