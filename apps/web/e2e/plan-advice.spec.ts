import { expect, test } from "@playwright/test";

/** Somebody asks what is wrong with a plan before any load, and reads it again beside the numbers. */

const ADMIN = { email: "admin@demo.plimsoll.dev", password: "plimsoll-demo-password" };
const API = process.env.PLIMSOLL_API_URL ?? "http://localhost:8000";

test("a plan that measures badly is told so before it runs", async ({ page, request }) => {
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
    name: `advice-${suffix}`,
    runtime: "docker",
    config: { image: "ghcr.io/ultron13/generator:dev", cpuLimit: 1 },
    maxGenerators: 5,
    maxVusPerGenerator: 5,
  });
  const project = await post("projects", { name: `Advice ${suffix}`, projectKey: `A${suffix}` });
  const repo = await post(`projects/${project.id}/script-repos`, {
    name: "plans",
    repoUrl: "http://script-fixture/public/plans.git",
    planPath: "perf/checkout.jmx",
    defaultRef: "careless",
  });
  const made = await post(`projects/${project.id}/tests`, {
    name: `advice-${suffix}`,
    configuration: { virtualUsers: 5, durationSeconds: 30, generatorPoolId: pool.id },
    plans: [{ scriptRepoId: repo.id, virtualUsers: 5 }],
  });

  await page.goto("/");
  await page.getByRole("textbox", { name: "Email" }).fill(ADMIN.email);
  await page.getByRole("textbox", { name: "Password" }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
  await page.goto(`/tests/${made.id}`);
  await page.getByRole("button", { name: "Look for problems" }).click();

  const before = page.getByRole("region", { name: "Before you run" });
  await expect(before.getByText("It can run.")).toBeVisible({ timeout: 30_000 });
  await expect(before.getByText(/"Every answer" writes every answer to a file/)).toBeVisible();
  await expect(before.getByText(/Users of "Shoppers" never pause/)).toBeVisible();
  if (process.env.SHOTS) {
    await page.screenshot({ path: `${process.env.SHOTS}/advice.png`, fullPage: true });
  }

  const run = await post(`tests/${made.id}/runs`, { check: true });
  await page.goto(`/runs/${run.id}`);
  await expect(page.getByRole("heading", { name: "What could spoil these numbers" })).toBeVisible();
  await expect(page.getByText(/Nothing looks at the answers/)).toBeVisible();
  await post(`runs/${run.id}/cancel`, {});
});
