import { expect, test } from "@playwright/test";

/** Somebody writes a plan, tries it with one user, and reads why it is wrong. */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };
const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

test("a check shows why a plan fails", async ({ page, request }) => {
  test.setTimeout(150_000);
  const signedIn = await request.post(`${API}/api/v1/auth/login`, { data: ADMIN });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  const headers = { authorization: `Bearer ${accessToken}` };
  const suffix = Math.random().toString(36).slice(2, 8).toUpperCase();
  const post = async (path: string, data: unknown) => {
    const answer = await request.post(`${API}/api/v1/${path}`, { headers, data });
    expect(answer.ok(), await answer.text()).toBe(true);
    return (await answer.json()) as { id: string };
  };
  const pool = await post("generator-pools", {
    name: `check-${suffix}`,
    runtime: "docker",
    config: { image: "ghcr.io/ultron13/generator:dev", cpuLimit: 1 },
    maxGenerators: 5,
    maxVusPerGenerator: 5,
  });
  const project = await post("projects", { name: `Check ${suffix}`, projectKey: `K${suffix}` });
  const repo = await post(`projects/${project.id}/script-repos`, {
    name: "plans",
    repoUrl: "http://script-fixture/public/plans.git",
    planPath: "perf/checkout.jmx",
    defaultRef: "asserting",
  });
  const made = await post(`projects/${project.id}/tests`, {
    name: `check-${suffix}`,
    configuration: { virtualUsers: 5, durationSeconds: 30, generatorPoolId: pool.id },
    plans: [{ scriptRepoId: repo.id, virtualUsers: 5 }],
  });

  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
  await page.goto(`/tests/${made.id}`);
  await page.getByRole("button", { name: "Check the plan" }).click();

  await expect(page.getByRole("heading", { name: /^Check #/ })).toBeVisible();
  await expect(page.getByText(/requests?, \d+ failed/)).toBeVisible({ timeout: 120_000 });
  // Open already, because it failed: what was expected, what was sent, what came back.
  await expect(page.getByText(/Sold out is said.*sold out/)).toBeVisible();
  await expect(page.getByText(/GET http:.*\/browse/)).toContainText("password=[hidden]");
  // The shop fails every hundredth request on purpose, and this can be the one.
  const answered = page.getByText(/"status":"ok"|Simulated downstream failure/);
  await expect(answered.first()).toBeVisible();
  // One user says nothing about speed, so nothing here looks as if it did.
  await expect(page.getByRole("button", { name: "Report, PDF" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Results" })).toHaveCount(0);
  if (process.env.SHOTS) {
    await page.screenshot({ path: `${process.env.SHOTS}/check.png`, fullPage: true });
  }
});
